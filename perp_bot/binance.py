"""Binance USDT-M futures public market data (no API key) + the screener.

A symbol passes when, among the top N 24h gainers of USDT-margined PERPETUAL contracts (spot ignored):
  funding rate ≤ FUNDING_MAX on a contract whose funding interval is in FUNDING_INTERVALS, AND
  RSI(14) on 5-minute candles ≥ RSI_MIN (Wilder smoothing like TradingView, forming candle included).
"""
import time

import requests

from .config import settings

BASE = "https://fapi.binance.com"


class BinanceAPI:
    def __init__(self):
        self.s = requests.Session()

    def _get(self, path: str, params: dict | None = None):
        resp = self.s.get(f"{BASE}{path}", params=params or {}, timeout=15)
        if resp.status_code in (418, 429):
            raise RuntimeError(f"Binance rate limit ({resp.status_code}); backing off")
        if resp.status_code == 451:
            raise RuntimeError("Binance blocks this server's region (HTTP 451)")
        resp.raise_for_status()
        return resp.json()

    def exchange_info(self):
        return self._get("/fapi/v1/exchangeInfo")

    def tickers_24h(self):
        return self._get("/fapi/v1/ticker/24hr")

    def premium_index(self):
        return self._get("/fapi/v1/premiumIndex")

    def funding_info(self):
        return self._get("/fapi/v1/fundingInfo")

    def klines(self, symbol: str, interval: str = "5m", limit: int = 200):
        return self._get("/fapi/v1/klines", {"symbol": symbol, "interval": interval, "limit": limit})


def rsi_wilder(closes: list[float], period: int = 14) -> float | None:
    if len(closes) < period + 1:
        return None
    gains = losses = 0.0
    for i in range(1, period + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    avg_g, avg_l = gains / period, losses / period
    for i in range(period + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        avg_g = (avg_g * (period - 1) + max(d, 0)) / period
        avg_l = (avg_l * (period - 1) + max(-d, 0)) / period
    if avg_l == 0:
        return 100.0
    return 100 - 100 / (1 + avg_g / avg_l)


class Screener:
    def __init__(self, api=None):
        self.api = api or BinanceAPI()
        self._symbols: set[str] | None = None
        self._symbols_at = 0.0
        self._intervals: dict[str, int] | None = None
        self._intervals_at = 0.0

    def perpetual_usdt(self) -> set[str]:
        if not self._symbols or time.time() - self._symbols_at > 3600:
            info = self.api.exchange_info()
            self._symbols = {s["symbol"] for s in info.get("symbols", [])
                             if s.get("contractType") == "PERPETUAL" and s.get("status") == "TRADING"
                             and s.get("quoteAsset") == "USDT"}
            self._symbols_at = time.time()
        return self._symbols

    def intervals(self) -> dict[str, int]:
        """fundingInfo lists only symbols whose interval differs from the default 8h."""
        if self._intervals is None or time.time() - self._intervals_at > 1800:
            self._intervals = {r["symbol"]: int(r.get("fundingIntervalHours") or 8) for r in self.api.funding_info()}
            self._intervals_at = time.time()
        return self._intervals

    def scan(self) -> tuple[list[dict], dict[str, dict]]:
        """Returns (top-N rows with pass marks, {symbol: {price, change_pct}} for every perpetual)."""
        perps = self.perpetual_usdt()
        tickers = [t for t in self.api.tickers_24h() if t.get("symbol") in perps]
        everyone = {t["symbol"]: {"price": float(t.get("lastPrice") or 0),
                                  "change_pct": float(t.get("priceChangePercent") or 0)} for t in tickers}
        tickers.sort(key=lambda t: float(t.get("priceChangePercent") or 0), reverse=True)
        top = tickers[: settings.top_n]
        premium = {p["symbol"]: p for p in self.api.premium_index()}
        intervals = self.intervals()
        allowed = settings.allowed_intervals
        rows = []
        for rank, t in enumerate(top, 1):
            sym = t["symbol"]
            p = premium.get(sym, {})
            fr = float(p["lastFundingRate"]) if p.get("lastFundingRate") not in (None, "") else None
            interval = intervals.get(sym, 8)
            try:
                rsi = rsi_wilder([float(k[4]) for k in self.api.klines(sym, "5m", 200)])
            except Exception as exc:
                print(f"[scan] {sym} klines error: {exc}", flush=True)
                rsi = None
            pass_funding = fr is not None and fr <= settings.funding_max and interval in allowed
            pass_rsi = rsi is not None and rsi >= settings.rsi_min
            rows.append({
                "symbol": sym, "rank": rank, "change_pct": float(t["priceChangePercent"]),
                "price": float(t.get("lastPrice") or 0), "funding_rate": fr, "funding_interval_h": interval,
                "next_funding_ms": int(p.get("nextFundingTime") or 0),
                "rsi": round(rsi, 2) if rsi is not None else None,
                "pass_funding": pass_funding, "pass_rsi": pass_rsi, "all_pass": pass_funding and pass_rsi,
            })
        return rows, everyone
