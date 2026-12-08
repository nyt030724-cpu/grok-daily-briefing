# grok-daily-briefing

A small Python tool that fetches the latest close data for three major
A-share indices and a watchlist of stocks / ETF, then asks
[Grok](https://x.ai/grok) to write a plain-language daily market briefing
in Markdown.

Built as a demo project for the
[Grok for Builders](https://grok.com/builders) program: it talks to Grok
through the OpenAI-compatible API at `https://api.x.ai/v1`.

## What it does

1. **Fetch market data** — tries, in order:
   - [Tushare](https://tushare.pro) (`TUSHARE_TOKEN` env var),
   - [AKShare](https://github.com/akfamily/akshare) (free, no token),
   - built-in sample closes (2026-12-07) as an offline fallback, so the
     tool never crashes just because live data is unreachable.
2. **Generate the briefing** — with `GROK_API_KEY` set, Grok writes the
   briefing via `POST /v1/chat/completions` (default model `grok-4`,
   override with `GROK_MODEL` or `--model`). Without a key (or with
   `--demo`), a built-in template renders the briefing instead.
3. **Output Markdown** — printed to stdout, and optionally written to a
   file with `--out`.

The briefing is observation only: it describes the market, it never gives
buy / sell advice.

## Quick start

```bash
pip install -r requirements.txt   # only `requests` is required for demo mode
python briefing.py --demo         # no key needed, uses sample data
```

Sample output: [`example-briefing.md`](example-briefing.md).

## Live mode

```bash
export GROK_API_KEY="xai-..."          # get one at https://console.x.ai
export TUSHARE_TOKEN="..."             # optional, for live data via Tushare
python briefing.py --out briefing-2026-12-08.md
```

Options:

| Flag | Description |
| --- | --- |
| `--demo` | Render from the built-in template (no API call) |
| `--date YYYY-MM-DD` | Trading date to fetch (default: latest) |
| `--out FILE` | Write the briefing to a Markdown file |
| `--model MODEL` | Grok model (default: `grok-4`, or `GROK_MODEL`) |

Without `GROK_API_KEY` the tool automatically falls back to the demo
template and prints a note to stderr.

## Configuration

Edit `INDICES` and `WATCHLIST` at the top of `briefing.py` to track your
own stocks. The default watchlist is a personal A-share watchlist
(招商银行， 工商银行， 黄金ETF, 三一重工， 华海药业， 平高电气， 潍柴动力，
新和成， 杭叉集团， 徐工机械）.

## Example output

```markdown
# A 股市场简报 · 2026-12-07

## 今日概览

三大指数全线收跌，市场偏弱。
自选股 10 只：7 只上涨，1 只下跌，2 只平收。

## 指数表现

- 上证指数：3600.62（-0.50%）
- 深证成指：10599.24（-0.95%）
- 创业板指：2301.07（-2.25%）
...
```

See the full file: [`example-briefing.md`](example-briefing.md).

## Disclaimer

This tool is for learning and personal use only. The briefing is generated
from public market data and does not constitute investment advice.

## License

MIT — see [LICENSE](LICENSE).
