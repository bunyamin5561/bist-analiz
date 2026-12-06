"""TCMB EVDS istemcisi (makro veri: kur, faiz, enflasyon).

API anahtarı EVDS_API_KEY ortam değişkeninden okunur ve HTTP başlığında gönderilir.
Seri kodlarını EVDS web arayüzünden doğrulayın; örnekler:
  TP.DK.USD.A.YTL  USD alış kuru (günlük)
  TP.FG.J0         TÜFE (2003=100)
"""
from __future__ import annotations

import os
from datetime import date

import pandas as pd
import requests

BASE_URL = "https://evds2.tcmb.gov.tr/service/evds/"


class EvdsClient:
    def __init__(self, api_key: str | None = None, timeout: float = 30):
        self.api_key = api_key or os.environ.get("EVDS_API_KEY")
        if not self.api_key:
            raise RuntimeError("EVDS_API_KEY tanımlı değil (.env.example dosyasına bakın)")
        self.timeout = timeout

    def series(self, codes: list[str], start: date, end: date, frequency: int | None = None) -> pd.DataFrame:
        """Seri(ler)i DataFrame olarak döner. frequency: 1=günlük, 5=aylık, 8=yıllık."""
        params = (
            f"series={'-'.join(codes)}"
            f"&startDate={start:%d-%m-%Y}&endDate={end:%d-%m-%Y}&type=json"
        )
        if frequency:
            params += f"&frequency={frequency}"
        resp = requests.get(BASE_URL + params, headers={"key": self.api_key}, timeout=self.timeout)
        resp.raise_for_status()
        items = resp.json().get("items", [])
        df = pd.DataFrame(items)
        if df.empty:
            return df
        df = df.drop(columns=[c for c in ("UNIXTIME",) if c in df.columns])
        value_cols = [c for c in df.columns if c != "Tarih"]
        df[value_cols] = df[value_cols].apply(pd.to_numeric, errors="coerce")
        return df.rename(columns={c: c.replace("_", ".") for c in value_cols})
