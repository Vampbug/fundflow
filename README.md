# FundFlow

Morning dashboard showing which assets money is flowing into, ranked by 1-week return and volume pressure, with draft trade plans per asset.

- `scripts/fetch.py` pulls Yahoo Finance, FRED and DefiLlama data and writes `docs/data.json`.
- `.github/workflows/update.yml` runs it daily at 05:30 Bangkok so the page is ready by 06:00.
- `docs/index.html` is the dashboard, served by GitHub Pages from the `docs/` folder.

Trade plans are generated from SMA20/50, last week's range and ATR14. They are a starting point for analysis, not financial advice.
