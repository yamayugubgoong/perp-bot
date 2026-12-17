"""Rule sets ("ชุดเงื่อนไข"): what a rule looks like, validation, and the short syntax used by /set.

A rule (stored as JSON; percentages are written as percent, e.g. funding -0.5 means -0.5%):
{
  "name": "Squeeze",
  "enabled": true,
  "universe": {"sort": "gainers" | "losers" | "volume", "top_n": 10, "min_volume": 0},   # min 24h quote volume, USDT
  "funding":  {"on": true,  "op": "<=" | ">=", "value": -0.5, "intervals": [1, 4]},     # [] = any interval
  "rsi":      {"on": true,  "tf": "5m", "op": ">=" | "<=", "value": 90},
  "oi":       {"on": false, "window": "1h", "op": ">=" | "<=", "value": 5}               # % change of open interest
}
"""
import copy
import re

SORTS = {"gainers": "Top gainer", "losers": "Top loser", "volume": "Volume สูงสุด"}
RSI_TFS = ["1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h"]
OI_WINDOWS = {"15m": 15, "30m": 30, "1h": 60, "4h": 240}
OPS = ("<=", ">=")
FUNDING_INTERVALS = (1, 2, 4, 8)
MAX_RULES = 12

TEMPLATE = {
    "name": "ชุดใหม่",
    "enabled": True,
    "universe": {"sort": "gainers", "top_n": 10, "min_volume": 0},
    "funding": {"on": True, "op": "<=", "value": -0.5, "intervals": [1, 4]},
    "rsi": {"on": True, "tf": "5m", "op": ">=", "value": 90},
    "oi": {"on": False, "window": "1h", "op": ">=", "value": 5},
}


def default_rule(settings) -> dict:
    """The original single condition, taken from env, used to seed the first rule."""
    r = copy.deepcopy(TEMPLATE)
    r["name"] = "Gainer + funding ติดลบ + RSI สูง"
    r["universe"]["top_n"] = settings.top_n
    r["funding"]["value"] = round(settings.funding_max * 100, 4)
    r["funding"]["intervals"] = sorted(settings.allowed_intervals)
    r["rsi"]["value"] = settings.rsi_min
    return r


def _num(v, what: str, lo: float | None = None, hi: float | None = None) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{what} ต้องเป็นตัวเลข")
    if x != x or (lo is not None and x < lo) or (hi is not None and x > hi):
        raise ValueError(f"{what} ต้องอยู่ระหว่าง {lo:g} ถึง {hi:g}")
    return x


def _op(v, what: str) -> str:
    if v not in OPS:
        raise ValueError(f"{what}: ใช้ได้แค่ <= หรือ >=")
    return v


def normalize(raw: dict) -> dict:
    """Validate a rule coming from the web / Telegram; returns a clean copy or raises ValueError (Thai message)."""
    if not isinstance(raw, dict):
        raise ValueError("รูปแบบข้อมูลไม่ถูกต้อง")
    u, f, r, o = (raw.get(k) or {} for k in ("universe", "funding", "rsi", "oi"))
    name = str(raw.get("name") or "").strip()
    if not name:
        raise ValueError("ต้องตั้งชื่อชุด")
    if len(name) > 60:
        raise ValueError("ชื่อชุดยาวเกิน 60 ตัวอักษร")
    sort = u.get("sort", "gainers")
    if sort not in SORTS:
        raise ValueError("เรียงจาก: gainers / losers / volume")
    out = {
        "name": name,
        "enabled": bool(raw.get("enabled", True)),
        "universe": {
            "sort": sort,
            "top_n": int(_num(u.get("top_n", 10), "จำนวนอันดับ (top N)", 1, 50)),
            "min_volume": _num(u.get("min_volume", 0) or 0, "volume ขั้นต่ำ", 0, 1e12),
        },
        "funding": {"on": bool(f.get("on")), "op": "<=", "value": -0.5, "intervals": []},
        "rsi": {"on": bool(r.get("on")), "tf": "5m", "op": ">=", "value": 90.0},
        "oi": {"on": bool(o.get("on")), "window": "1h", "op": ">=", "value": 5.0},
    }
    if f.get("on") or "value" in f:
        out["funding"]["op"] = _op(f.get("op", "<="), "funding")
        out["funding"]["value"] = _num(f.get("value", -0.5), "funding (%)", -5, 5)
        ivs = f.get("intervals") or []
        if isinstance(ivs, str):
            ivs = [x for x in re.split(r"[,\s]+", ivs) if x]
        try:
            ivs = sorted({int(x) for x in ivs})
        except ValueError:
            raise ValueError("รอบ funding ต้องเป็นตัวเลขชั่วโมง เช่น 1,4")
        if any(i not in FUNDING_INTERVALS for i in ivs):
            raise ValueError("รอบ funding เลือกได้ 1, 2, 4, 8 ชม.")
        out["funding"]["intervals"] = ivs
    if r.get("on") or "value" in r:
        if r.get("tf", "5m") not in RSI_TFS:
            raise ValueError("timeframe RSI เลือกได้ " + ", ".join(RSI_TFS))
        out["rsi"]["tf"] = r.get("tf", "5m")
        out["rsi"]["op"] = _op(r.get("op", ">="), "RSI")
        out["rsi"]["value"] = _num(r.get("value", 90), "RSI", 0, 100)
    if o.get("on") or "value" in o:
        if o.get("window", "1h") not in OI_WINDOWS:
            raise ValueError("ช่วง OI เลือกได้ " + ", ".join(OI_WINDOWS))
        out["oi"]["window"] = o.get("window", "1h")
        out["oi"]["op"] = _op(o.get("op", ">="), "OI")
        out["oi"]["value"] = _num(o.get("value", 5), "OI เปลี่ยน (%)", -100, 10000)
    if not (out["funding"]["on"] or out["rsi"]["on"] or out["oi"]["on"]):
        raise ValueError("ต้องเปิดอย่างน้อย 1 เงื่อนไข (funding / RSI / OI)")
    return out


def _fmt_num(x: float) -> str:
    return f"{x:g}"


def describe(rule: dict) -> list[str]:
    """Short human lines for a rule (Telegram / web)."""
    u = rule["universe"]
    head = f"{SORTS[u['sort']]} {u['top_n']} อันดับ"
    if u["min_volume"]:
        head += f" · vol ≥ {fmt_volume(u['min_volume'])}"
    lines = [head]
    f, r, o = rule["funding"], rule["rsi"], rule["oi"]
    if f["on"]:
        ivs = "/".join(f"{i}h" for i in f["intervals"]) or "ทุกรอบ"
        lines.append(f"Funding {f['op']} {_fmt_num(f['value'])}% ({ivs})")
    if r["on"]:
        lines.append(f"RSI14 {r['tf']} {r['op']} {_fmt_num(r['value'])}")
    if o["on"]:
        lines.append(f"OI {o['window']} {o['op']} {_fmt_num(o['value'])}%")
    return lines


def fmt_volume(v: float) -> str:
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if v >= div:
            return f"{v / div:g}{suf}"
    return f"{v:g}"


def parse_amount(s: str) -> float:
    m = re.fullmatch(r"\s*([0-9]*\.?[0-9]+)\s*([kKmMbB]?)\s*", s)
    if not m:
        raise ValueError("ตัวเลขไม่ถูกต้อง เช่น 5m, 500k, 1000000")
    return float(m.group(1)) * {"": 1, "k": 1e3, "m": 1e6, "b": 1e9}[m.group(2).lower()]


_COND = re.compile(r"^\s*(?:(?P<tf>[0-9]+[mh])\s*)?(?P<op><=|>=)\s*(?P<val>[-+]?[0-9]*\.?[0-9]+)\s*%?\s*$")

SET_HELP = "\n".join([
    "<b>/set &lt;เลขชุด&gt; &lt;ค่า&gt; &lt;ใหม่&gt;</b>",
    "name ชื่อใหม่",
    "sort gainers | losers | volume",
    "top 10",
    "minvol 5m   (volume 24h ขั้นต่ำ, 0 = ไม่กรอง)",
    "funding &lt;=-0.5 | &gt;=0.1 | off",
    "fundint 1,4 | any",
    "rsi 5m&gt;=90 | 15m&lt;=20 | off",
    "oi 1h&gt;=5 | 4h&lt;=-10 | off",
])


def apply_set(rule: dict, key: str, value: str) -> dict:
    """Apply one '/set' change and return the validated rule."""
    r = copy.deepcopy(rule)
    key, value = key.lower(), value.strip()
    off = value.lower() in ("off", "ปิด", "none", "-")
    if key == "name":
        r["name"] = value
    elif key == "sort":
        r["universe"]["sort"] = value.lower()
    elif key == "top":
        r["universe"]["top_n"] = value
    elif key in ("minvol", "vol"):
        r["universe"]["min_volume"] = 0 if off else parse_amount(value)
    elif key == "fundint":
        r["funding"]["intervals"] = [] if value.lower() in ("any", "all", "ทุกรอบ") else value
    elif key in ("funding", "rsi", "oi"):
        if off:
            r[key]["on"] = False
        else:
            m = _COND.match(value)
            if not m:
                raise ValueError(f"รูปแบบ {key} ไม่ถูก ดูตัวอย่างใน /set")
            r[key].update({"on": True, "op": m.group("op"), "value": float(m.group("val"))})
            if m.group("tf"):
                if key == "rsi":
                    r[key]["tf"] = m.group("tf")
                elif key == "oi":
                    r[key]["window"] = m.group("tf")
                else:
                    raise ValueError("funding ไม่ต้องใส่ timeframe ใช้ fundint แทน")
    else:
        raise ValueError(f"ไม่รู้จัก '{key}'")
    return normalize(r)
