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
    """Pin dosyası değişince birkaç saniye bekleyip (art arda değişiklikler tek commit olsun) yalnız o dosyayı commit
    edip push eder. Diğer dosyalara dokunmaz."""

    DELAY = 4.0

    def __init__(self):
        self.lock = threading.Lock()
        self.timer: threading.Timer | None = None
        self.state, self.msg, self.time = "idle", "", None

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

    def _run(self) -> None:
        with self.lock:
            self.state, self.msg = "running", "GitHub'a gönderiliyor…"
        rel = PINS_FILE.relative_to(ROOT).as_posix()
        try:
            if not (ROOT / ".git").exists():
                raise RuntimeError("Klasör bir git deposu değil")
            self._git("add", "--", rel)
            if self._git("diff", "--cached", "--quiet", "--", rel).returncode != 0:
                r = self._git("commit", "-m", "Bildirim ayarları güncellendi", "--", rel)
                if r.returncode != 0:
                    raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1])
            r = self._git("push", "origin", "HEAD")
            if r.returncode != 0:
                raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1])
            state, msg = "ok", "GitHub'da güncel"
        except Exception as e:  # ağ yoksa vb.: bir sonraki değişiklikte yeniden denenir
            state, msg = "error", f"GitHub'a gönderilemedi: {e}"
        with self.lock:
            self.state, self.msg, self.time = state, msg, datetime.now().isoformat(timespec="seconds")


SYNC = GitSync()
