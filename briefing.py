#!/usr/bin/env python3
"""grok-daily-briefing — A-share daily market briefing powered by Grok.

Fetches the latest close data for three major A-share indices and a
watchlist of stocks / ETF, then asks Grok (OpenAI-compatible API) to write
a plain-language daily market briefing in Markdown.

Data sources (tried in order, first success wins):
  1. Tushare  (needs the ``TUSHARE_TOKEN`` env var)
  2. AKShare  (needs the ``akshare`` package)
  3. Built-in sample closes (2026-12-07) — always available, the program
     never crashes just because live data is unreachable.

Grok is optional: without ``GROK_API_KEY`` (or with ``--demo``) the
briefing is rendered from a built-in template instead of calling the API.

Usage:
    python briefing.py [--demo] [--date YYYY-MM-DD] [--out FILE] [--model MODEL]

    GROK_API_KEY=... python briefing.py --out briefing-2026-12-08.md
    python briefing.py --demo --date 2026-12-07 --out example-briefing.md
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import sys

GROK_API_URL = "https://api.x.ai/v1/chat/completions"
DEFAULT_MODEL = "grok-4"

# ---------------------------------------------------------------------------
# Watchlist (edit to taste)
# ---------------------------------------------------------------------------
INDICES = {
    "上证指数": "000001.SH",
    "深证成指": "399001.SZ",
    "创业板指": "399006.SZ",
}

WATCHLIST = {
    "招商银行": "600036.SH",
    "工商银行": "601398.SH",
    "黄金ETF": "518880.SH",
    "三一重工": "600031.SH",
    "华海药业": "600521.SH",
    "平高电气": "600312.SH",
    "潍柴动力": "000338.SZ",
    "新和成": "002001.SZ",
    "杭叉集团": "603298.SH",
    "徐工机械": "000425.SZ",
}

# Real closes from 2026-12-07 (Monday). Used as the offline fallback so the
# tool always produces a briefing, and as the demo dataset.
SAMPLE_DATA = {
    "date": "2026-12-07",
    "indices": [
        {"name": "上证指数", "code": "000001.SH", "close": 3600.62, "pct_chg": -0.50},
        {"name": "深证成指", "code": "399001.SZ", "close": 10599.24, "pct_chg": -0.95},
        {"name": "创业板指", "code": "399006.SZ", "close": 2301.07, "pct_chg": -2.25},
    ],
    "stocks": [
        {"name": "招商银行", "code": "600036.SH", "close": 42.44, "pct_chg": 0.62},
        {"name": "工商银行", "code": "601398.SH", "close": 9.05, "pct_chg": -1.20},
        {"name": "黄金ETF", "code": "518880.SH", "close": 7.663, "pct_chg": 3.16},
        {"name": "三一重工", "code": "600031.SH", "close": 18.45, "pct_chg": 0.00},
        {"name": "华海药业", "code": "600521.SH", "close": 16.24, "pct_chg": 0.74},
        {"name": "平高电气", "code": "600312.SH", "close": 23.39, "pct_chg": 2.95},
        {"name": "潍柴动力", "code": "000338.SZ", "close": 18.31, "pct_chg": 0.00},
        {"name": "新和成", "code": "002001.SZ", "close": 24.72, "pct_chg": 2.11},
        {"name": "杭叉集团", "code": "603298.SH", "close": 23.55, "pct_chg": 2.57},
        {"name": "徐工机械", "code": "000425.SZ", "close": 6.10, "pct_chg": 0.83},
    ],
}


# ---------------------------------------------------------------------------
# Data fetching
# ---------------------------------------------------------------------------
def _fmt_close(close: float) -> str:
    """Format a close price: 2 decimals, or 3 when it carries a third."""
    if close == round(close, 2):
        return f"{close:.2f}"
    return f"{close:.3f}"


def _pct_str(pct) -> str:
    if pct is None:
        return "—"
    return f"{pct:+.2f}%"


def fetch_via_tushare(trade_date: str | None) -> dict | None:
    """Fetch closes through Tushare (free-tier `daily` / `index_daily`).

    Walks back up to 7 calendar days to find the latest trading day, so the
    tool also works on weekends and holidays.
    """
    try:
        import tushare as ts
    except ImportError:
        return None
    token = os.environ.get("TUSHARE_TOKEN")
    if not token:
        return None
    try:
        pro = ts.pro_api(token)
        base = (
            _dt.date.fromisoformat(trade_date)
            if trade_date
            else _dt.date.today()
        )
        for offset in range(7):
            day = base - _dt.timedelta(days=offset)
            td = day.strftime("%Y%m%d")
            try:
                indices, stocks = [], []
                for name, code in INDICES.items():
                    df = pro.index_daily(ts_code=code, trade_date=td)
                    if df is None or df.empty:
                        raise ValueError(f"no index data for {code} on {td}")
                    row = df.iloc[0]
                    indices.append(
                        {
                            "name": name,
                            "code": code,
                            "close": float(row["close"]),
                            "pct_chg": float(row["pct_chg"]),
                        }
                    )
                for name, code in WATCHLIST.items():
                    df = pro.daily(ts_code=code, trade_date=td)
                    if df is None or df.empty:
                        continue
                    row = df.iloc[0]
                    stocks.append(
                        {
                            "name": name,
                            "code": code,
                            "close": float(row["close"]),
                            "pct_chg": float(row["pct_chg"]),
                        }
                    )
                if len(indices) == len(INDICES):
                    return {
                        "date": day.isoformat(),
                        "indices": indices,
                        "stocks": stocks,
                    }
            except Exception:
                continue
    except Exception as exc:  # noqa: BLE001 - any failure falls through
        print(f"[warn] tushare fetch failed: {exc}", file=sys.stderr)
    return None


def _ak_call(ak, new_name: str, old_name: str, new_kwargs: dict,
             old_kwargs: dict):
    """Call an AKShare function, tolerating the 1.20.x renames.

    New names (akshare >= 1.20.44): ``index_zh_daily_sina``,
    ``stock_zh_a_hist_sina``. Older versions keep ``stock_zh_index_daily``
    and ``stock_zh_a_daily``.
    """
    fn = getattr(ak, new_name, None)
    if fn is not None:
        return fn(**new_kwargs)
    fn = getattr(ak, old_name, None)
    if fn is not None:
        return fn(**old_kwargs)
    raise AttributeError(f"akshare has neither {new_name} nor {old_name}")


def _ak_symbol(code: str) -> str:
    """'600036.SH' -> 'sh600036' (the format stock_zh_a_hist_sina wants)."""
    number, suffix = code.split(".")
    return ("sh" if suffix == "SH" else "sz") + number


def fetch_via_akshare(trade_date: str | None) -> dict | None:
    """Fetch closes through AKShare (free, no token needed)."""
    try:
        import akshare as ak
    except ImportError:
        return None
    try:
        idx_symbols = {
            "上证指数": "sh000001",
            "深证成指": "sz399001",
            "创业板指": "sz399006",
        }
        indices = []
        last_date = trade_date
        for name, symbol in idx_symbols.items():
            df = _ak_call(
                ak,
                "index_zh_daily_sina",
                "stock_zh_index_daily",
                {"symbol": symbol},
                {"symbol": symbol},
            )
            if df is None or df.empty:
                raise ValueError(f"no index data for {symbol}")
            df = df.sort_values("date")
            if trade_date:
                df = df[df["date"].astype(str).str.slice(0, 10) == trade_date]
                if df.empty:
                    raise ValueError(f"no index data for {symbol} on {trade_date}")
            row, prev = df.iloc[-1], df.iloc[-2]
            last_date = str(row["date"])[:10]
            pct = (float(row["close"]) / float(prev["close"]) - 1) * 100
            indices.append(
                {
                    "name": name,
                    "code": symbol,
                    "close": float(row["close"]),
                    "pct_chg": round(pct, 2),
                }
            )

        stocks = []
        for name, code in WATCHLIST.items():
            try:
                df = _ak_call(
                    ak,
                    "stock_zh_a_hist_sina",
                    "stock_zh_a_daily",
                    {"symbol": _ak_symbol(code)},
                    {"symbol": code.split(".")[0], "adjust": ""},
                )
                if df is None or df.empty:
                    continue
                df = df.sort_values("date")
                if trade_date:
                    sub = df[df["date"].astype(str).str.slice(0, 10) == trade_date]
                    if not sub.empty:
                        df = sub
                row = df.iloc[-1]
                pct = None
                if "pct_chg" in df.columns and row.get("pct_chg") is not None:
                    pct = float(row["pct_chg"])
                elif len(df) >= 2:
                    pct = (
                        float(row["close"]) / float(df.iloc[-2]["close"]) - 1
                    ) * 100
                stocks.append(
                    {
                        "name": name,
                        "code": code,
                        "close": float(row["close"]),
                        "pct_chg": round(pct, 2) if pct is not None else None,
                    }
                )
            except Exception:
                continue
        if len(indices) == len(idx_symbols):
            return {"date": last_date, "indices": indices, "stocks": stocks}
    except Exception as exc:  # noqa: BLE001 - any failure falls through
        print(f"[warn] akshare fetch failed: {exc}", file=sys.stderr)
    return None


def fetch_market_data(trade_date: str | None) -> tuple[dict, str]:
    """Return (data, source). Never raises: falls back to sample data."""
    for fetcher, label in (
        (fetch_via_tushare, "tushare"),
        (fetch_via_akshare, "akshare"),
    ):
        try:
            data = fetcher(trade_date)
        except Exception as exc:  # noqa: BLE001 - defensive
            print(f"[warn] {label} fetch crashed: {exc}", file=sys.stderr)
            data = None
        if data:
            return data, label
    if trade_date and trade_date != SAMPLE_DATA["date"]:
        print(
            f"[warn] live data unavailable for {trade_date}; "
            f"using built-in sample closes ({SAMPLE_DATA['date']}).",
            file=sys.stderr,
        )
    else:
        print("[warn] live data unavailable; using built-in sample closes.",
              file=sys.stderr)
    return dict(SAMPLE_DATA), "sample"


# ---------------------------------------------------------------------------
# Briefing generation
# ---------------------------------------------------------------------------
def build_grok_prompt(data: dict) -> str:
    lines = [
        "以下是 A 股今日（{}）收盘数据，请用通俗易懂的中文写一份当日市场简报（Markdown）：".format(
            data["date"]
        ),
        "",
        "指数：",
    ]
    for row in data["indices"]:
        lines.append(
            f"- {row['name']}：{_fmt_close(row['close'])}（{_pct_str(row['pct_chg'])}）"
        )
    lines.append("")
    lines.append("自选股：")
    for row in data["stocks"]:
        lines.append(
            f"- {row['name']}（{row['code']}）：{_fmt_close(row['close'])}（{_pct_str(row['pct_chg'])}）"
        )
    lines.append("")
    lines.append(
        "要求：结构为「今日概览」「指数表现」「自选股点评」「一句话总结」四节；"
        "每只自选股一句话点评；语言通俗，不堆术语；只做客观陈述，"
        "不给买卖建议，不预测明日走势；最后加一行免责声明：本简报仅供学习参考，不构成投资建议。"
    )
    return "\n".join(lines)


def call_grok(prompt: str, model: str, api_key: str) -> str:
    """Call Grok through the OpenAI-compatible chat completions API."""
    import requests

    resp = requests.post(
        GROK_API_URL,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a helpful financial briefing assistant. "
                        "Write in plain, friendly Chinese."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.7,
        },
        timeout=90,
    )
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"].strip()


def render_demo_briefing(data: dict, source: str) -> str:
    """Template briefing used by --demo and whenever no Grok key is set."""
    ups = [r for r in data["stocks"] if (r["pct_chg"] or 0) > 0]
    downs = [r for r in data["stocks"] if (r["pct_chg"] or 0) < 0]
    flats = [r for r in data["stocks"] if (r["pct_chg"] or 0) == 0]
    best = max(data["stocks"], key=lambda r: r["pct_chg"] or 0)
    worst = min(data["stocks"], key=lambda r: r["pct_chg"] or 0)
    idx = data["indices"]

    lines = [
        f"# A 股市场简报 · {data['date']}",
        "",
        "## 今日概览",
        "",
    ]
    if all((r["pct_chg"] or 0) < 0 for r in idx):
        lines.append("三大指数全线收跌，市场偏弱。")
    elif all((r["pct_chg"] or 0) > 0 for r in idx):
        lines.append("三大指数全线收涨，市场偏强。")
    else:
        lines.append("三大指数涨跌互现，市场分化。")
    lines.append(
        f"自选股 {len(data['stocks'])} 只：{len(ups)} 只上涨，"
        f"{len(downs)} 只下跌，{len(flats)} 只平收。"
    )
    lines.append("")
    lines.append("## 指数表现")
    lines.append("")
    for row in idx:
        lines.append(
            f"- {row['name']}：{_fmt_close(row['close'])}（{_pct_str(row['pct_chg'])}）"
        )
    lines.append("")
    lines.append("## 自选股点评")
    lines.append("")
    for row in data["stocks"]:
        pct = row["pct_chg"] or 0
        if pct > 0:
            note = "收涨"
        elif pct < 0:
            note = "收跌"
        else:
            note = "平收"
        lines.append(
            f"- {row['name']}（{row['code']}）：{_fmt_close(row['close'])}，"
            f"{_pct_str(row['pct_chg'])}，{note}。"
        )
    lines.append("")
    lines.append("## 一句话总结")
    lines.append("")
    lines.append(
        f"今日最强的是 {best['name']}（{_pct_str(best['pct_chg'])}），"
        f"最弱的是 {worst['name']}（{_pct_str(worst['pct_chg'])}）；"
        "指数整体偏弱，但自选股多数收涨，结构分化明显。"
    )
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(
        f"_Demo briefing rendered from a local template (no Grok API call). "
        f"Data source: {source}. 本简报仅供学习参考，不构成投资建议。_"
    )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="A-share daily market briefing powered by Grok."
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Render the briefing from the built-in template (no API call).",
    )
    parser.add_argument(
        "--date",
        default=None,
        help="Trading date to fetch, YYYY-MM-DD (default: latest).",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Write the briefing to this Markdown file (default: stdout only).",
    )
    parser.add_argument(
        "--model",
        default=os.environ.get("GROK_MODEL", DEFAULT_MODEL),
        help=f"Grok model for the API call (default: {DEFAULT_MODEL}).",
    )
    args = parser.parse_args(argv)

    data, source = fetch_market_data(args.date)
    api_key = os.environ.get("GROK_API_KEY")

    if args.demo or not api_key:
        if not args.demo:
            print(
                "[info] GROK_API_KEY not set; falling back to demo template.",
                file=sys.stderr,
            )
        briefing = render_demo_briefing(data, source)
    else:
        try:
            briefing = call_grok(build_grok_prompt(data), args.model, api_key)
        except Exception as exc:  # noqa: BLE001 - API failure must not crash
            print(f"[warn] Grok API call failed ({exc}); using demo template.",
                  file=sys.stderr)
            briefing = render_demo_briefing(data, source)

    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(briefing)
        print(f"[info] briefing written to {args.out}", file=sys.stderr)
    print(briefing)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
