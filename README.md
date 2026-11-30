# Taiwan Economy Monitor

**Question:** Is Taiwan's AI-driven export boom spreading into the wider economy, and is it creating inflation or currency pressure for the central bank?

A static dashboard (`index.html`) that reads `data/data.json`. A GitHub Actions workflow (`.github/workflows/refresh.yml`) runs every day at 09:23 UTC (17:23 Taipei). It pulls fresh data from official Taiwan APIs, commits the updated data and refresh log, and redeploys the page to GitHub Pages.

| # | Indicator | Units | Freq. | Source (API) |
|---|---|---|---|---|
| 1 | Real GDP growth | % y/y | Q | DGBAS national accounts (`A018101010`) |
| 2 | Merchandise exports | % y/y, US$ basis | M | MOF customs, via DGBAS (`A081201010`) |
| 3 | Industrial production: total, ICT & electronics, consumer goods | % y/y, index 2021=100 | M | MOEA, via DGBAS (`A050104010`) |
| 4 | Retail sales | % y/y, nominal NT$ | M | MOEA, via DGBAS (`A050107020`) |
| 5 | Unemployment rate | % of labour force, NSA | M | DGBAS Manpower Survey (`A040107010`) |
| 6 | CPI inflation | % y/y, CPI 2021=100 | M | DGBAS (`A030101015`) |
| 7 | CBC discount rate and 10-year government bond yield | % p.a. | M | Central Bank (`EG2AM01en`, `EG43M01en`) |
| 8 | NTD/USD interbank closing rate | NT$ per US$ (higher = weaker NT$) | D | Central Bank (`EG51D01en`) |

APIs:
- DGBAS: `https://nstatdb.dgbas.gov.tw/dgbasAll/webMain.aspx?sdmx/<table>/<key>&startTime=..&endTime=..`
- CBC: `https://cpx.cbc.gov.tw/API/DataAPI/Get?FileName=<code>`

## Files
- `scripts/fetch_data.py`: fetcher. Standard library only. If a source fails it keeps the previous values for that series and flags them "stale". The "last successful refresh" time only moves forward when every series succeeds.
- `tests/test_parse.py`: parser and transformation tests. These run before every refresh.
- `data/data.json`: the data the dashboard reads.
- `data/refresh_log.csv`: one line per run, with the latest observation of each series.
- `VERIFICATION.md`: the data spot-checks and refresh evidence.

## Run locally
```
python3 scripts/fetch_data.py
python3 -m http.server 8000   # then open http://localhost:8000
```
