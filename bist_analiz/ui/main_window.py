"""PySide6 ana pencere: şirket seç, rasyolar ve DCF değerlemesi."""
from __future__ import annotations

import sys

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QMainWindow, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
    QTabWidget, QVBoxLayout, QWidget,
)

from ..core.forecast import Assumptions, forecast
from ..core.ratios import compute_ratios
from ..core.statements import ttm
from ..core.valuation.dcf import dcf
from ..core.valuation.multiples import market_multiples
from ..data.csv_import import load_csv
from ..data.db import DEFAULT_DB, Database
from ..data.sync import sync


class SyncWorker(QThread):
    """Veri güncellemesini arka planda çalıştırır; kendi veritabanı bağlantısını açar."""
    progress = Signal(int, int, str, str)
    finished_with = Signal(str)

    def __init__(self, db_path, parent=None):
        super().__init__(parent)
        self.db_path = db_path
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        try:
            stats = sync(Database(self.db_path), progress=self.progress.emit, should_stop=lambda: self._stop)
            msg = f"Güncelleme bitti. Başarılı: {stats['ok']}, atlanan: {stats['skipped']}, hatalı: {stats['failed']}"
        except Exception as e:
            msg = f"Güncelleme hatası: {e}"
        self.finished_with.emit(msg)


PERCENT_KEYS = {"brut_marj", "favok_marji", "net_marj", "roe", "roa", "roic",
                "net_marj_parasal_haric", "fcf_marji", "kaldirac"}


def _fmt(key: str, v: float | None) -> str:
    if v is None:
        return "-"
    return f"{v:.1%}" if key in PERCENT_KEYS else f"{v:,.2f}"


def _spin(value: float, lo: float, hi: float, step: float, suffix: str = "") -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setSingleStep(step)
    s.setDecimals(2)
    s.setValue(value)
    s.setSuffix(suffix)
    return s


class MainWindow(QMainWindow):
    def __init__(self, db: Database, db_path=DEFAULT_DB):
        super().__init__()
        self.db = db
        self.db_path = db_path
        self.worker: SyncWorker | None = None
        self.setWindowTitle("BIST Analiz")
        self.resize(1000, 650)

        top = QHBoxLayout()
        self.ticker_box = QComboBox()
        self.ticker_box.setEditable(True)  # yazarak arama
        self.ticker_box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.ticker_box.currentIndexChanged.connect(self.on_ticker_changed)
        self.sector_label = QLabel()
        import_btn = QPushButton("CSV içe aktar…")
        import_btn.clicked.connect(self.import_csv)
        self.sync_btn = QPushButton("Verileri güncelle")
        self.sync_btn.clicked.connect(self.toggle_sync)
        self.price = _spin(0, 0, 1_000_000, 0.1, " TL")
        self.price.valueChanged.connect(self.refresh)
        top.addWidget(QLabel("Şirket:"))
        top.addWidget(self.ticker_box, 1)
        top.addWidget(self.sector_label)
        top.addWidget(QLabel("Fiyat:"))
        top.addWidget(self.price)
        top.addWidget(self.sync_btn)
        top.addWidget(import_btn)

        self.ratio_table = QTableWidget(0, 2)
        self.ratio_table.setHorizontalHeaderLabels(["Gösterge", "Değer"])
        self.ratio_table.horizontalHeader().setStretchLastSection(True)

        tabs = QTabWidget()
        tabs.addTab(self.ratio_table, "Rasyolar ve çarpanlar")
        tabs.addTab(self._build_dcf_tab(), "DCF")

        root = QVBoxLayout()
        root.addLayout(top)
        root.addWidget(tabs)
        container = QWidget()
        container.setLayout(root)
        self.setCentralWidget(container)
        self.statusBar().showMessage("Analiz aracıdır; yatırım tavsiyesi değildir.")
        self.reload_tickers()

    def _build_dcf_tab(self) -> QWidget:
        self.growth = _spin(30, -50, 200, 1, " %")
        self.margin = _spin(12, -50, 80, 0.5, " %")
        self.tax = _spin(25, 0, 50, 1, " %")
        self.rate = _spin(35, 1, 100, 0.5, " %")
        self.tg = _spin(20, -10, 90, 0.5, " %")
        self.years = _spin(5, 1, 15, 1)
        self.years.setDecimals(0)
        self.dcf_out = QLabel()
        self.dcf_out.setWordWrap(True)
        for w in (self.growth, self.margin, self.tax, self.rate, self.tg, self.years):
            w.valueChanged.connect(self.refresh)

        form = QFormLayout()
        form.addRow("Yıllık satış büyümesi (nominal)", self.growth)
        form.addRow("FVÖK marjı", self.margin)
        form.addRow("Vergi oranı", self.tax)
        form.addRow("İskonto oranı (WACC, TL)", self.rate)
        form.addRow("Terminal büyüme (nominal)", self.tg)
        form.addRow("Tahmin yılı", self.years)
        form.addRow(self.dcf_out)
        w = QWidget()
        w.setLayout(form)
        return w

    def current_ticker(self) -> str | None:
        return self.ticker_box.currentData()

    def reload_tickers(self) -> None:
        current = self.current_ticker()
        self.ticker_box.blockSignals(True)
        self.ticker_box.clear()
        for t in self.db.tickers():
            info = self.db.company(t)
            label = f"{t} – {info['name']}" if info else t
            self.ticker_box.addItem(label, t)
        self.ticker_box.blockSignals(False)
        if current:
            idx = self.ticker_box.findData(current)
            if idx >= 0:
                self.ticker_box.setCurrentIndex(idx)
        self.on_ticker_changed()

    def on_ticker_changed(self) -> None:
        ticker = self.current_ticker()
        if not ticker:
            return
        info = self.db.company(ticker)
        self.sector_label.setText(info["sector"] if info else "")
        price = self.db.latest_price(ticker)
        self.price.blockSignals(True)
        self.price.setValue(price or 0)
        self.price.blockSignals(False)
        self.refresh()

    def toggle_sync(self) -> None:
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.sync_btn.setEnabled(False)
            self.statusBar().showMessage("Durduruluyor…")
            return
        answer = QMessageBox.question(
            self, "Verileri güncelle",
            "Tüm şirketlerin mali tabloları İş Yatırım'dan çekilecek. "
            "Yaklaşık 600 şirket için 20-30 dakika sürebilir. Program bu sırada kullanılabilir.\n\nBaşlatılsın mı?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.worker = SyncWorker(self.db_path, self)
        # Metoda bağlanır (lambda değil): sinyal ana iş parçacığında, kuyruklu çalışsın
        self.worker.progress.connect(self.on_sync_progress)
        self.worker.finished_with.connect(self.on_sync_finished)
        self.sync_btn.setText("Güncellemeyi durdur")
        self.worker.start()

    def on_sync_progress(self, i: int, n: int, ticker: str, status: str) -> None:
        self.statusBar().showMessage(f"Güncelleniyor [{i}/{n}] {ticker}: {status}")

    def on_sync_finished(self, msg: str) -> None:
        self.sync_btn.setText("Verileri güncelle")
        self.sync_btn.setEnabled(True)
        self.statusBar().showMessage(msg)
        self.reload_tickers()

    def closeEvent(self, event) -> None:
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait(15000)
        super().closeEvent(event)

    def import_csv(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "CSV seç", "", "CSV (*.csv)")
        if not path:
            return
        try:
            for p in load_csv(path):
                self.db.upsert_period(p)
        except Exception as e:  # kullanıcıya göster
            QMessageBox.critical(self, "İçe aktarma hatası", str(e))
            return
        self.reload_tickers()

    def refresh(self) -> None:
        ticker = self.current_ticker()
        if not ticker:
            return
        periods = self.db.periods(ticker)
        try:
            t = ttm(periods)
        except ValueError as e:
            self.statusBar().showMessage(str(e))
            return

        rows = list(compute_ratios(t).items())
        if self.price.value() > 0:
            rows += list(market_multiples(t, self.price.value()).items())
        self.ratio_table.setRowCount(len(rows))
        for i, (k, v) in enumerate(rows):
            self.ratio_table.setItem(i, 0, QTableWidgetItem(k))
            self.ratio_table.setItem(i, 1, QTableWidgetItem(_fmt(k, v)))

        a = Assumptions(
            revenue_growth=[self.growth.value() / 100] * int(self.years.value()),
            ebit_margin=self.margin.value() / 100,
            tax_rate=self.tax.value() / 100,
        )
        try:
            fc = forecast(t.revenue, t.year, a)
            res = dcf([y.fcff for y in fc], self.rate.value() / 100, self.tg.value() / 100,
                      t.net_debt, t.shares_outstanding)
        except ValueError as e:
            self.dcf_out.setText(f"Hata: {e}")
            return
        text = (
            f"Firma değeri: {res.enterprise_value:,.0f}\n"
            f"Özkaynak değeri: {res.equity_value:,.0f}\n"
            f"Hisse başı değer: {res.per_share:,.4f}\n"
            f"Terminal değer payı: {res.terminal_share:.0%}"
        )
        if res.terminal_share > 0.75:
            text += "  (yüksek: sonuç varsayımlara çok duyarlı)"
        self.dcf_out.setText(text)


def main() -> None:
    app = QApplication(sys.argv)
    win = MainWindow(Database(DEFAULT_DB), DEFAULT_DB)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
