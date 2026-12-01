"""
Chart Portal - upload an Excel/CSV of OHLC + indicator values and view it
as an interactive TradingView-style chart in the browser.

Run:  uvicorn server:app --host 0.0.0.0 --port 8000
"""
import io
import math
import os
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

BASE_DIR = Path(__file__).resolve().parent
MAX_ROWS = int(os.getenv("MAX_ROWS", "50000"))          # candle limit per upload
MAX_FILE_MB = int(os.getenv("MAX_FILE_MB", "25"))

app = FastAPI(title="Chart Portal")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

# ---------------------------------------------------------------------------
# Indicator knowledge: which columns go on the price chart (overlay) and
# which go in their own pane below (subplot). Columns sharing a "group"
# are drawn in the same pane. Anything not listed here is auto-classified.
# ---------------------------------------------------------------------------
KNOWN = {
    # overlays (drawn on top of candles)
    "EMA": ("overlay", "EMA", True),
    "SMA": ("overlay", "SMA", True),
    "MA": ("overlay", "MA", True),
    "BB_UPPER": ("overlay", "Bollinger", True),
    "BB_MIDDLE": ("overlay", "Bollinger", True),
    "BB_LOWER": ("overlay", "Bollinger", True),
    "VWAP": ("overlay", "VWAP", True),
    "ST_VALUE": ("overlay", "Supertrend", True),
    # sub-plots (own pane)
    "RSI": ("pane", "RSI", True),
    "ADX": ("pane", "ADX", True),
    "P_DI": ("pane", "ADX", True),
    "N_DI": ("pane", "ADX", True),
    "+DI": ("pane", "ADX", True),
    "-DI": ("pane", "ADX", True),
    "MACD": ("pane", "MACD", True),
    "MACD_SIGNAL": ("pane", "MACD", True),
    "MACD_HIST": ("pane", "MACD", True),
    "ATR": ("pane", "ATR", True),
}

# Columns that are not plotted as lines
NON_PLOT = {"TIMESTAMP", "TIME", "DATE", "DATETIME", "OPEN", "HIGH", "LOW",
            "CLOSE", "VOLUME", "DIRECTION", "BRICK_SIZE", "TYPE"}

# Supertrend helper columns are not shown anywhere (ST_Value itself IS plotted)
HIDDEN = {"ST_TREND", "ST_IND", "ST_BLB", "ST_BUB", "ST_FLB", "ST_FUB"}

# Buy / Sell arrows come only from the "Type" column:  B = Buy,  S = Sell
TYPE_NAMES = {"TYPE"}


def _clean(values):
    """Series -> list of floats with NaN/inf replaced by None (valid JSON)."""
    out = []
    for v in values:
        try:
            f = float(v)
        except (TypeError, ValueError):
            out.append(None)
            continue
        out.append(None if (math.isnan(f) or math.isinf(f)) else round(f, 6))
    return out


def _text(series):
    """Column -> list of strings, empty cells -> None (valid JSON)."""
    return [None if pd.isna(v) else str(v) for v in series]


def _type_rows(series, letter):
    """Rows of the Type column whose value is the given letter (B or S)."""
    return [i for i, v in enumerate(series)
            if not pd.isna(v) and str(v).strip().upper() == letter]


def _read_file(name: str, raw: bytes) -> pd.DataFrame:
    ext = name.lower().rsplit(".", 1)[-1]
    if ext in ("xlsx", "xlsm", "xls"):
        return pd.read_excel(io.BytesIO(raw))
    if ext in ("csv", "txt"):
        return pd.read_csv(io.BytesIO(raw))
    raise HTTPException(400, "Only .xlsx / .xls / .csv files are supported")


def _find(cols_upper: dict, names: set):
    for up, orig in cols_upper.items():
        if up.replace(" ", "_") in names:
            return orig
    return None


def build_payload(df: pd.DataFrame, filename: str) -> dict:
    df = df.dropna(how="all")
    if df.empty:
        raise HTTPException(400, "The file has no data rows.")
    df.columns = [str(c).strip() for c in df.columns]
    upper = {c.upper(): c for c in df.columns}

    missing = [c for c in ("OPEN", "HIGH", "LOW", "CLOSE") if c not in upper]
    if missing:
        raise HTTPException(400, f"Missing required column(s): {', '.join(missing).lower()}")

    if len(df) > MAX_ROWS:
        raise HTTPException(400, f"File has {len(df)} rows; limit is {MAX_ROWS} candles.")

    # timestamps (shown in tooltip only; x-axis is bar number)
    ts_col = _find(upper, {"TIMESTAMP", "TIME", "DATE", "DATETIME"})
    if ts_col is not None:
        raw_ts = df[ts_col]
        iso = raw_ts.astype(str).str.match(r"^\d{4}-\d{2}-\d{2}").all()
        if iso or pd.api.types.is_datetime64_any_dtype(raw_ts):
            parsed = pd.to_datetime(raw_ts, errors="coerce", format="mixed")
        else:
            # 03-09-2026 could be 3 Sep (Indian) or Mar 9 (US). Renko rows are in
            # time order, so pick the reading in which time never goes backwards.
            day_first = pd.to_datetime(raw_ts, dayfirst=True, errors="coerce", format="mixed")
            month_first = pd.to_datetime(raw_ts, dayfirst=False, errors="coerce", format="mixed")
            back = lambda t: int((t.diff().dt.total_seconds() < 0).sum()) + int(t.isna().sum()) * 10
            parsed = month_first if back(month_first) < back(day_first) else day_first
        if parsed.notna().all():
            timestamps = parsed.dt.strftime("%d-%m-%Y %H:%M:%S").str.replace(r":00$", "", regex=True).tolist()
        else:
            timestamps = _text(df[ts_col])
    else:
        parsed = None
        timestamps = [str(i) for i in range(len(df))]

    # For the From/To date filter: each candle's time as a number (ms, wall-clock
    # time treated as UTC so the browser compares it 1:1 with the picked dates).
    times, date_min, date_max = None, None, None
    if parsed is not None and parsed.notna().any():
        if getattr(parsed.dt, "tz", None) is not None:
            parsed = parsed.dt.tz_localize(None)
        ms = (parsed - pd.Timestamp("1970-01-01")) // pd.Timedelta(milliseconds=1)
        times = [None if pd.isna(v) else int(v) for v in ms]
        date_min = parsed.min().strftime("%Y-%m-%d")
        date_max = parsed.max().strftime("%Y-%m-%d")

    ohlc = {k.lower(): _clean(df[upper[k]]) for k in ("OPEN", "HIGH", "LOW", "CLOSE")}
    empty = [k for k, v in ohlc.items() if all(x is None for x in v)]
    if empty:
        raise HTTPException(400, f"Column(s) {', '.join(empty)} have no numbers.")
    price_lo = np.nanmin(pd.to_numeric(df[upper["LOW"]], errors="coerce"))
    price_hi = np.nanmax(pd.to_numeric(df[upper["HIGH"]], errors="coerce"))
    span = max(price_hi - price_lo, 1e-9)

    # indicators
    indicators = []
    for col in df.columns:
        up = col.upper()
        if up in NON_PLOT or up.replace(" ", "_") in HIDDEN:
            continue
        num = pd.to_numeric(df[col], errors="coerce")
        if num.notna().sum() == 0:
            continue
        if up in KNOWN:
            kind, group, visible = KNOWN[up]
        else:
            # unknown column: overlay if its values live in the price range
            med = num.median()
            in_price = (price_lo - span) <= med <= (price_hi + span)
            kind, group, visible = ("overlay" if in_price else "pane"), col, False
        indicators.append({"name": col, "kind": kind, "group": group,
                           "visible": visible, "values": _clean(num)})

    # Buy / Sell signals from the "Type" column (B / S)
    signals = {"buy": [], "sell": [], "source": None}
    type_c = _find(upper, TYPE_NAMES)
    if type_c:
        signals["buy"] = _type_rows(df[type_c], "B")
        signals["sell"] = _type_rows(df[type_c], "S")
        signals["source"] = "type"

    vol_c = _find(upper, {"VOLUME", "VOL"})
    volume = _clean(pd.to_numeric(df[vol_c], errors="coerce")) if vol_c else None

    # every other column, shown as-is in the Data Window
    plotted = {i["name"] for i in indicators}
    skip = {upper[k] for k in ("OPEN", "HIGH", "LOW", "CLOSE")} | {ts_col, vol_c, type_c}
    extras = []
    for col in df.columns:
        if col in plotted or col in skip or col.upper().replace(" ", "_") in HIDDEN:
            continue
        num = pd.to_numeric(df[col], errors="coerce")
        vals = _clean(num) if num.notna().any() else _text(df[col])
        extras.append({"name": col, "values": vals})

    return {
        "filename": filename,
        "rows": len(df),
        "timestamps": timestamps,
        "times": times,              # ms per candle, None if the date could not be read
        "date_min": date_min,        # first / last date in the file (YYYY-MM-DD)
        "date_max": date_max,
        "ohlc": ohlc,
        "volume": volume,
        "indicators": indicators,
        "extras": extras,
        "signals": signals,
    }


@app.get("/")
def index():
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.post("/api/upload")
async def upload(file: UploadFile = File(...)):
    raw = await file.read()
    if len(raw) > MAX_FILE_MB * 1024 * 1024:
        raise HTTPException(400, f"File too large (limit {MAX_FILE_MB} MB)")
    try:
        df = _read_file(file.filename or "", raw)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Could not read file: {e}")
    try:
        return build_payload(df, file.filename)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001  - never crash on an odd file
        raise HTTPException(400, f"Could not plot this file: {e}")


@app.get("/api/health")
def health():
    return {"status": "ok", "max_rows": MAX_ROWS}
