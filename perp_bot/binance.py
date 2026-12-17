"""Binance USDT-M futures public market data (no API key) + the screener.

Each rule picks its universe (top N gainers / losers / by 24h volume among USDT-margined PERPETUAL contracts,
optionally with a minimum 24h volume) and then requires every condition it has switched on:
funding rate vs a threshold (optionally only on given funding intervals), RSI(14) on a chosen timeframe
(Wilder smoothing like TradingView, forming candle included), and % change of open interest over a window.
"""
import time

import requests

from .rules import OI_WINDOWS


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

    def open_interest_hist(self, symbol: str, period: str = "5m", limit: int = 13):
        return self._get("/futures/data/openInterestHist", {"symbol": symbol, "period": period, "limit": limit})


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


OI_PERIOD = "5m"


def _cmp(x: float | None, op: str, v: float) -> bool:
    if x is None:
        return False
    return x <= v if op == "<=" else x >= v


class Screener:
    """Runs every enabled rule against one shared snapshot of the market (one fetch per scan)."""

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

    def scan(self, rules: list[dict]) -> tuple[dict[int, list[dict]], dict[str, dict]]:
        """rules = [{"id", ...rule}] (enabled ones). Returns ({rule_id: rows}, {symbol: {price, change_pct}})."""
        perps = self.perpetual_usdt()
        tickers = [t for t in self.api.tickers_24h() if t.get("symbol") in perps]
        everyone = {t["symbol"]: {"price": float(t.get("lastPrice") or 0),
                                  "change_pct": float(t.get("priceChangePercent") or 0),
                                  "quote_volume": float(t.get("quoteVolume") or 0)} for t in tickers}
        if not rules:
            return {}, everyone
        premium = {p["symbol"]: p for p in self.api.premium_index()}
        intervals = self.intervals()
        rsi_cache: dict[tuple, float | None] = {}
        oi_cache: dict[tuple, float | None] = {}

        def rsi(sym, tf):
            if (sym, tf) not in rsi_cache:
                try:
                    rsi_cache[(sym, tf)] = rsi_wilder([float(k[4]) for k in self.api.klines(sym, tf, 200)])
                except Exception as exc:
                    print(f"[scan] {sym} klines {tf} error: {exc}", flush=True)
                    rsi_cache[(sym, tf)] = None
            return rsi_cache[(sym, tf)]

        def oi_change(sym, window):
            if (sym, window) not in oi_cache:
                steps = OI_WINDOWS[window] // 5
                try:
                    hist = self.api.open_interest_hist(sym, OI_PERIOD, steps + 1)
                    vals = [float(h["sumOpenInterest"]) for h in hist]
                    oi_cache[(sym, window)] = ((vals[-1] / vals[0] - 1) * 100
                                               if len(vals) >= steps + 1 and vals[0] > 0 else None)
                except Exception as exc:
                    print(f"[scan] {sym} OI error: {exc}", flush=True)
                    oi_cache[(sym, window)] = None
            return oi_cache[(sym, window)]

        out: dict[int, list[dict]] = {}
        for rule in rules:
            u, f, r, o = rule["universe"], rule["funding"], rule["rsi"], rule["oi"]
            pool = [t for t in tickers if float(t.get("quoteVolume") or 0) >= (u.get("min_volume") or 0)]
            if u["sort"] == "volume":
                pool.sort(key=lambda t: float(t.get("quoteVolume") or 0), reverse=True)
            else:
                pool.sort(key=lambda t: float(t.get("priceChangePercent") or 0), reverse=(u["sort"] == "gainers"))
            rows = []
            for rank, t in enumerate(pool[: u["top_n"]], 1):
                sym = t["symbol"]
                p = premium.get(sym, {})
                fr = float(p["lastFundingRate"]) if p.get("lastFundingRate") not in (None, "") else None
                interval = intervals.get(sym, 8)
                checks = {}
                row = {
                    "symbol": sym, "rank": rank, "change_pct": float(t.get("priceChangePercent") or 0),
                    "price": float(t.get("lastPrice") or 0), "quote_volume": float(t.get("quoteVolume") or 0),
                    "funding_rate": fr, "funding_interval_h": interval,
                    "next_funding_ms": int(p.get("nextFundingTime") or 0),
                    "rsi": None, "rsi_tf": r["tf"] if r["on"] else None,
                    "oi_change": None, "oi_window": o["window"] if o["on"] else None,
                }
                if f["on"]:
                    checks["funding"] = (fr is not None and _cmp(fr * 100, f["op"], f["value"])
                                         and (not f["intervals"] or interval in f["intervals"]))
                if r["on"]:
                    v = rsi(sym, r["tf"])
                    row["rsi"] = round(v, 2) if v is not None else None
                    checks["rsi"] = _cmp(v, r["op"], r["value"])
                if o["on"]:
                    v = oi_change(sym, o["window"])
                    row["oi_change"] = round(v, 2) if v is not None else None
                    checks["oi"] = _cmp(v, o["op"], o["value"])
                row["checks"] = checks
                row["all_pass"] = bool(checks) and all(checks.values())
                rows.append(row)
            out[rule["id"]] = rows
        return out, everyone
