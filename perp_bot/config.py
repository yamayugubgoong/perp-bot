"""Settings from environment variables (.env via docker compose)."""
import os
import re
from dataclasses import dataclass


def _int(name: str, default: int) -> int:
    v = os.getenv(name, "").strip()
    return int(v) if v else default


def _float(name: str, default: float) -> float:
    v = os.getenv(name, "").strip()
    return float(v) if v else default


@dataclass(frozen=True)
class Settings:
    telegram_bot_token: str = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    # chats the bot sends alerts to and takes button presses / commands from — one id, or several
    # separated by commas (private chats and/or groups), e.g. TELEGRAM_CHAT_ID=6750096759,8801811503
    telegram_chat_id: str = os.getenv("TELEGRAM_CHAT_ID", "").strip()

    scan_seconds: int = _int("SCAN_SECONDS", 60)
    # FUNDING_MAX / FUNDING_INTERVALS / RSI_MIN / TOP_N only seed rule set #1 on the very first start;
    # after that, rule sets are edited from Telegram (/rules, /set) or the harness web
    top_n: int = _int("TOP_N", 10)
    funding_max: float = _float("FUNDING_MAX", -0.005)          # -0.5% per funding period
    funding_intervals: str = os.getenv("FUNDING_INTERVALS", "1,4")  # hours
    rsi_min: float = _float("RSI_MIN", 90)
    # an exit is reported after this many scans in a row without passing (stops flapping)
    exit_confirm_scans: int = _int("EXIT_CONFIRM_SCANS", 2)
    # a coin that passes again within this many minutes of its last alert is not re-alerted
    realert_cooldown_min: int = _int("REALERT_COOLDOWN_MIN", 30)
    mute_hours: str = os.getenv("MUTE_HOURS", "1,4,24")

    # internal API for the harness web (off when empty); reachable only on the private Docker network
    api_token: str = os.getenv("API_TOKEN", "").strip()
    api_port: int = _int("API_PORT", 8080)

    # optional CoinGecko demo key (free) for market cap; works without one at a lower rate limit
    coingecko_api_key: str = os.getenv("COINGECKO_API_KEY", "").strip()
    show_market_cap: bool = os.getenv("SHOW_MARKET_CAP", "1").strip() != "0"

    tz: str = os.getenv("TZ", "Asia/Bangkok")
    db_path: str = os.getenv("DB_PATH", "/data/perp-bot.db")

    @property
    def chat_ids(self) -> list[str]:
        out = []
        for x in re.split(r"[,\s]+", self.telegram_chat_id):
            if x and x not in out:
                out.append(x)
        return out

    @property
    def allowed_intervals(self) -> set[int]:
        return {int(x) for x in self.funding_intervals.split(",") if x.strip()}

    @property
    def mute_options(self) -> list[int]:
        return [int(x) for x in self.mute_hours.split(",") if x.strip()]


settings = Settings()
