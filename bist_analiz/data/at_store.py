"""AlphaTrend sabit ayarları (📌 pin) ve hesaplanmış en iyi ayarlar.

- Pinler repoda alerts/at_pins.json: {"THYAO": {"m": 0.75, "n": 14, "nv": false, "iv": "4h", "notify": true}, ...}
  Bildirimleri GitHub Actions bu dosyadan okur; değişince dosya kendiliğinden commit edilip GitHub'a gönderilir.
- En iyi ayarlar ~/.bist_analiz/at_best.json, 30 gün geçerli.
"""
from __future__ import annotations

import json
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from .db import DEFAULT_DB

ROOT = Path(__file__).resolve().parents[2]
PINS_FILE = ROOT / "alerts" / "at_pins.json"
DRAW_ALERTS_FILE = ROOT / "alerts" / "draw_alerts.json"  # grafikte 🔔 alarm kurulan çizimler: {istemci: [alarm, ...]}
BEST_FILE = Path(DEFAULT_DB).parent / "at_best.json"
BEST_TTL = 30 * 86_400

_LOCK = threading.RLock()


def _read(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write(p: Path, d: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(p)


# ---------------- pinler ----------------

def load_pins() -> dict:
    with _LOCK:
        return _read(PINS_FILE)


def save_pins(pins: dict) -> None:
    with _LOCK:
        _write(PINS_FILE, pins)
    SYNC.schedule()


def clean_pin(p: dict) -> dict:
    iv = p.get("iv", "d")
    if iv not in ("1h", "2h", "4h", "d"):
        raise ValueError(f"geçersiz periyot: {iv}")
    m, n = float(p["m"]), int(p["n"])
    if not (0 < m <= 20 and 1 <= n <= 200):
        raise ValueError("geçersiz çarpan / periyot")
    return {"m": m, "n": n, "nv": bool(p.get("nv", False)), "iv": iv, "notify": bool(p.get("notify", False))}


# ---------------- çizim alarmları ----------------

def save_draw_alerts(client: str, alerts: list[dict]) -> bool:
    """Bir istemcinin (tarayıcının) çizim alarmlarını yazar; diğer istemcilerinkine dokunmaz. Değiştiyse GitHub'a gönderilir."""
    with _LOCK:
        if (_read(DRAW_ALERTS_FILE).get(client) or []) == alerts:  # alarmı olmayan çizim değişikliğinde git'e hiç dokunma
            return False
    SYNC.pull()  # başka yerden gelen alarmlar ezilmesin
    with _LOCK:
        d = _read(DRAW_ALERTS_FILE)
        if (d.get(client) or []) == alerts:
            return False
        if alerts:
            d[client] = alerts
        else:
            d.pop(client, None)
        _write(DRAW_ALERTS_FILE, d)
    SYNC.schedule()
    return True


def remote_draw_alerts() -> dict:
    """GitHub'daki (son çekilen/gönderilen origin dalındaki) çizim alarmları; okunamazsa {}."""
    if not (ROOT / ".git").exists():
        return {}
    rel = DRAW_ALERTS_FILE.relative_to(ROOT).as_posix()
    try:
        r = SYNC._git("show", f"@{{u}}:{rel}", timeout=10)
        return json.loads(r.stdout) if r.returncode == 0 else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


# ---------------- en iyi ayarlar ----------------

def load_best() -> dict:
    with _LOCK:
        return _read(BEST_FILE)


def fresh_best(sym: str, pen: float | None = None) -> dict | None:
    b = load_best().get(sym)
    if not b or time.time() - b.get("ts", 0) > BEST_TTL or b.get("tr", 0) <= 0:
        return None
    if pen is not None and abs(b.get("pen", 0.5) - pen) > 1e-9:
        return None
    return b


def save_best(sym: str, b: dict) -> None:
    with _LOCK:
        d = _read(BEST_FILE)
        d[sym] = b
        _write(BEST_FILE, d)


def best_info() -> dict:
    d = load_best()
    ts = [v.get("ts", 0) for v in d.values() if time.time() - v.get("ts", 0) <= BEST_TTL]
    return {"count": len(ts), "oldest": min(ts) if ts else None, "newest": max(ts) if ts else None}


# ---------------- GitHub'a gönderim ----------------

class GitSync:
    """Pin ve çizim alarmı dosyaları değişince birkaç saniye bekleyip (art arda değişiklikler tek commit olsun) yalnız bu dosyaları commit
    edip push eder. Diğer dosyalara dokunmaz.

    Program birden çok yerde (bu bilgisayar, başka bilgisayar, GitHub Codespaces) çalışabildiği için pinler önce
    GitHub'dan çekilir (pull): açılışta, pin değiştirmeden önce ve göndermeden önce."""

    DELAY = 4.0
    PULL_EVERY = 20.0

    def __init__(self):
        self.lock = threading.Lock()
        self.git_lock = threading.Lock()  # aynı anda tek git komutu
        self.timer: threading.Timer | None = None
        self.state, self.msg, self.time = "idle", "", None
        self.last_pull = 0.0

    def snapshot(self) -> dict:
        with self.lock:
            return {"state": self.state, "msg": self.msg, "time": self.time}

    def schedule(self) -> None:
        with self.lock:
            if self.timer:
                self.timer.cancel()
            self.state, self.msg = "pending", "GitHub'a gönderilecek…"
            self.timer = threading.Timer(self.DELAY, self._run)
            self.timer.daemon = True
            self.timer.start()

    def _git(self, *args: str, timeout: int = 120) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def _pull_locked(self) -> None:
        r = self._git("pull", "--rebase", "--autostash", "-q", "origin", "HEAD", timeout=60)
        if r.returncode != 0:
            self._git("rebase", "--abort")
            raise RuntimeError("GitHub'dan çekilemedi: " + ((r.stderr or r.stdout).strip().splitlines() or ["?"])[-1])
        self.last_pull = time.time()

    def pull(self, force: bool = False) -> bool:
        """GitHub'daki son pinleri çeker (en fazla 20 sn'de bir). Ağ yoksa sessizce geçer."""
        if not (ROOT / ".git").exists() or (not force and time.time() - self.last_pull < self.PULL_EVERY):
            return False
        with self.git_lock:
            try:
                self._pull_locked()
                return True
            except Exception:
                self.last_pull = time.time()
                return False

    def pull_async(self) -> None:
        if time.time() - self.last_pull >= self.PULL_EVERY:
            threading.Thread(target=self.pull, daemon=True).start()

    def _run(self) -> None:
        with self.lock:
            self.state, self.msg = "running", "GitHub'a gönderiliyor…"
        rels = [f.relative_to(ROOT).as_posix() for f in (PINS_FILE, DRAW_ALERTS_FILE) if f.exists()]
        try:
            if not (ROOT / ".git").exists():
                raise RuntimeError("Klasör bir git deposu değil")
            with self.git_lock:
                self._git("add", "--", *rels)
                if self._git("diff", "--cached", "--quiet", "--", *rels).returncode != 0:
                    r = self._git("commit", "-m", "Bildirim ayarları güncellendi", "--", *rels)
                    if r.returncode != 0:
                        raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1])
                self._pull_locked()  # başka yerden gelen değişikliklerin üstüne
                r = self._git("push", "origin", "HEAD")
                if r.returncode != 0:
                    raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1])
            state, msg = "ok", "GitHub'da güncel"
        except Exception as e:  # ağ yoksa vb.: bir sonraki değişiklikte yeniden denenir
            state, msg = "error", f"GitHub'a gönderilemedi: {e}"
        with self.lock:
            self.state, self.msg, self.time = state, msg, datetime.now().isoformat(timespec="seconds")


SYNC = GitSync()
