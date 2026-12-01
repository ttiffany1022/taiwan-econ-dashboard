"""Fetch Taiwan macro indicators from official APIs and write data/data.json.

Sources (all official / primary):
  * DGBAS National Statistics database API (nstatdb.dgbas.gov.tw)  - GDP, CPI,
    unemployment, industrial production, retail sales, merchandise trade.
  * Central Bank of the R.O.C. (Taiwan) statistical database API (cpx.cbc.gov.tw)
    - discount rate, 10-year government bond yield, NTD/USD exchange rate.

Only the Python standard library is used, so the GitHub Actions runner needs
no extra installs. If one source fails, the previous values of that series are
kept and the series is flagged "stale"; the "last successful refresh"
timestamp is only advanced when every series was retrieved successfully.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_PATH = os.path.join(ROOT, "data", "data.json")
LOG_PATH = os.path.join(ROOT, "data", "refresh_log.csv")

START_YEAR = 2014          # one extra year so year-on-year rates start in 2015
DISPLAY_START = "2015"     # first period shown on the charts
TAIPEI = timezone(timedelta(hours=8))

DGBAS_API = "https://nstatdb.dgbas.gov.tw/dgbasAll/webMain.aspx?sdmx/{table}/{key}&startTime={start}&endTime={end}"
DGBAS_PAGE = "https://nstatdb.dgbas.gov.tw/dgbasall/webMain.aspx?sys=210&funid={table}"
CBC_API = "https://cpx.cbc.gov.tw/API/DataAPI/Get?FileName={code}"
CBC_PAGE = "https://cpx.cbc.gov.tw/Tables/Index?Lang=en"
CBC_FX_PAGE = "https://www.cbc.gov.tw/en/lp-700-2-1-60.html"   # latest 60 daily closing rates

UA = "Mozilla/5.0 (taiwan-econ-dashboard; GitHub Actions; +https://github.com)"


# ----------------------------------------------------------------- HTTP ----
def http_get_text(url: str, tries: int = 4) -> str:
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json,text/html,*/*"})
            with urllib.request.urlopen(req, timeout=90) as r:
                return r.read().decode("utf-8-sig")
        except Exception as e:  # network or TLS error -> retry
            last = e
            time.sleep(5 * (i + 1))
    raise RuntimeError(f"GET failed after {tries} tries: {url} :: {last!r}")


def http_get_json(url: str, tries: int = 4) -> dict:
    return json.loads(http_get_text(url, tries))


# -------------------------------------------------------------- parsing ----
def norm_period(p: str) -> str:
    """'2026-M10'/'2026M10' -> '2026-10'; '2026-Q3' -> '2026-Q3'; '20261030' -> '2026-10-30'."""
    p = p.strip()
    m = re.fullmatch(r"(\d{4})-?M(\d{1,2})", p)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}"
    m = re.fullmatch(r"(\d{4})-?Q([1-4])", p)
    if m:
        return f"{m.group(1)}-Q{m.group(2)}"
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})", p)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return p


def to_float(v):
    if v is None:
        return None
    s = str(v).strip().replace(",", "")
    if s in ("", "-", "..", "...", "NA", "N/A"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def parse_dgbas(j: dict) -> list[list]:
    """DGBAS API-JSON (SDMX-JSON-like) with exactly one series -> [[period, value], ...].

    Unpublished future periods come back as 0; trailing zeros are dropped.
    """
    times = [v["id"] for v in j["data"]["structure"]["dimensions"]["observation"][0]["values"]]
    series = j["data"]["dataSets"][0]["series"]
    if len(series) != 1:
        raise ValueError(f"expected 1 series, got {len(series)}")
    obs = next(iter(series.values()))["observations"]
    pts = sorted(((int(i), to_float(v[0])) for i, v in obs.items()), key=lambda x: x[0])
    out = [[norm_period(times[i]), val] for i, val in pts if val is not None]
    while out and out[-1][1] == 0:
        out.pop()
    return out


def parse_cbc(j: dict, col_name: str) -> list[list]:
    """CBC DataAPI JSON -> [[period, value], ...] for the column whose label == col_name."""
    cols = [c["data"] for c in j["data"]["structure"]["Table1"]]
    if col_name not in cols:
        raise ValueError(f"column {col_name!r} not found in {cols}")
    idx = cols.index(col_name) + 1  # first element of each row is the period
    out = []
    for row in j["data"]["dataSets"]:
        val = to_float(row[idx])
        if val is not None:
            out.append([norm_period(row[0]), val])
    out.sort(key=lambda x: x[0])
    return out


def parse_cbc_fx_page(html: str) -> list[list]:
    """CBC website table 'NT$/US$ Closing Rate' -> [[YYYY-MM-DD, rate], ...] sorted by date."""
    rows = re.findall(r"(\d{4})/(\d{2})/(\d{2})</span></td>\s*<td[^>]*><span>([\d.]+)</span>", html)
    return sorted([[f"{y}-{m}-{d}", float(v)] for y, m, d, v in rows])


# --------------------------------------------------------- transforms ----
def yoy(points: list[list], lag: int) -> list[list]:
    """Percent change vs the same period one year earlier (lag = 12 monthly, 4 quarterly).

    Matches on period labels, not list positions, so a missing month cannot
    silently shift the comparison.
    """
    d = dict((p, v) for p, v in points)

    def prev_label(p):
        if re.fullmatch(r"\d{4}-\d{2}", p):
            return f"{int(p[:4]) - 1}{p[4:]}"
        if re.fullmatch(r"\d{4}-Q\d", p):
            return f"{int(p[:4]) - 1}{p[4:]}"
        raise ValueError(p)

    out = []
    for p, v in points:
        base = d.get(prev_label(p))
        if base:
            out.append([p, round((v / base - 1) * 100, 2)])
    return out


def clip(points, start=DISPLAY_START):
    return [x for x in points if x[0] >= start]


# ----------------------------------------------------------- series ----
def dgbas(table, key, freq):
    s = f"{START_YEAR}-{'M1' if freq == 'M' else 'Q1'}"
    e = f"{datetime.now(TAIPEI).year}-{'M12' if freq == 'M' else 'Q4'}"
    url = DGBAS_API.format(table=table, key=key, start=s, end=e)
    return parse_dgbas(http_get_json(url)), url


def cbc(code, col):
    url = CBC_API.format(code=code)
    return parse_cbc(http_get_json(url), col), url


def build_gdp():
    pts, url = dgbas("A018101010", "3...Q.", "Q")
    return dict(
        lines=[dict(name="Real GDP growth", points=clip(pts))],
        api_urls=[url],
    )


def build_exports():
    lvl, url = dgbas("A081201010", "2.1..M.", "M")
    return dict(
        lines=[dict(name="Merchandise exports", points=clip(yoy(lvl, 12)))],
        levels=dict(name="Exports, US$ million", points=lvl[-24:]),
        api_urls=[url],
    )


def build_ip():
    lines, urls, levels = [], [], {}
    for code, name in (("1", "Total industry"), ("6", "ICT & electronics"), ("8", "Consumer goods industries")):
        lvl, url = dgbas("A050104010", f"{code}...M.", "M")
        lines.append(dict(name=name, points=clip(yoy(lvl, 12))))
        urls.append(url)
        levels[name] = lvl[-3:]
    return dict(lines=lines, api_urls=urls, levels=levels)


def build_retail():
    lvl, url = dgbas("A050107020", "3...M.", "M")
    return dict(
        lines=[dict(name="Retail sales", points=clip(yoy(lvl, 12)))],
        levels=dict(name="Retail sales, NT$ million", points=lvl[-24:]),
        api_urls=[url],
    )


def build_unemp():
    pts, url = dgbas("A040107010", "12.1..M.", "M")
    return dict(lines=[dict(name="Unemployment rate", points=clip(pts))], api_urls=[url])


def build_cpi():
    lvl, url = dgbas("A030101015", "1...M.", "M")
    return dict(
        lines=[dict(name="CPI inflation", points=clip(yoy(lvl, 12)))],
        levels=dict(name="CPI index (2021=100)", points=lvl[-24:]),
        api_urls=[url],
    )


def month_end_rate(changes: list[list], months: list[str]) -> list[list]:
    """Rate in force at the end of each month, from a list of [YYYY-MM-DD, rate] change dates."""
    out = []
    for m in months:
        in_force = [r for dte, r in changes if dte <= f"{m}-31"]
        if in_force:
            out.append([m, in_force[-1]])
    return out


def build_rates():
    # EG28D01en lists each discount-rate change with its effective date and 3 decimals
    # (the monthly table EG2AM01en rounds 1.875 to 1.88, so it is not used).
    chg, u1 = cbc("EG28D01en", "Discount")
    b, u2 = cbc("EG43M01en", "Bond market-10-year gov't bond rates in secondary market")
    now = datetime.now(TAIPEI)
    months = [f"{y}-{mo:02d}" for y in range(START_YEAR, now.year + 1) for mo in range(1, 13)
              if (y, mo) <= (now.year, now.month)]
    months = [m for m in months if m <= max(b[-1][0], chg[-1][0][:7])]
    d = month_end_rate(chg, months)
    return dict(
        lines=[
            dict(name="CBC discount rate", points=clip(d)),
            dict(name="10-year government bond yield", points=clip(b)),
        ],
        api_urls=[u1, u2],
    )


def build_fx():
    col = "Spot exchange rates of the N.T. dollar against the U.S. dollar-Interbank closing rate"
    pts, url = cbc("EG51D01en", col)
    # The API table is updated once a month; the CBC website lists the latest
    # daily closing rates. Append only dates after the API's last date.
    urls = [url]
    try:
        recent = parse_cbc_fx_page(http_get_text(CBC_FX_PAGE, tries=2))
        last = pts[-1][0]
        pts = pts + [x for x in recent if x[0] > last]
        urls.append(CBC_FX_PAGE)
    except Exception as e:
        print("note: CBC website daily page not used:", e, flush=True)
    return dict(lines=[dict(name="NTD per USD", points=clip(pts))], api_urls=urls)


# Static metadata shown on the dashboard for every chart.
SERIES = [
    dict(id="gdp", build=build_gdp, chart="bar",
         title="Real GDP growth",
         unit="% change, year on year (real, chain-linked volume)",
         frequency="Quarterly",
         source="DGBAS (Directorate-General of Budget, Accounting and Statistics), National Accounts",
         source_page=DGBAS_PAGE.format(table="A018101010"),
         transform="None. DGBAS publishes the year-on-year real growth rate directly; latest quarter is the preliminary estimate and is revised later.",
         why="The headline: how fast the whole economy is growing."),
    dict(id="exports", build=build_exports, chart="line",
         title="Merchandise exports",
         unit="% change, year on year, in US dollars",
         frequency="Monthly",
         source="Ministry of Finance customs trade statistics (general trade system), via the DGBAS National Statistics database",
         source_page=DGBAS_PAGE.format(table="A081201010"),
         transform="Computed by the dashboard: (exports in month t / exports in same month a year earlier - 1) x 100, from US$ million levels. Not seasonally adjusted, so Lunar New Year timing moves January and February.",
         why="The engine of the boom: AI server and chip shipments."),
    dict(id="ip", build=build_ip, chart="line",
         title="Industrial production by sector",
         unit="% change, year on year, index 2021 = 100",
         frequency="Monthly",
         source="Ministry of Economic Affairs, Department of Statistics, via the DGBAS National Statistics database",
         source_page=DGBAS_PAGE.format(table="A050104010"),
         transform="Computed by the dashboard: year-on-year % change of each production index (2021 = 100).",
         why="Is growth broadening? Compare ICT & electronics with consumer goods industries."),
    dict(id="retail", build=build_retail, chart="line",
         title="Retail sales",
         unit="% change, year on year, nominal NT$",
         frequency="Monthly",
         source="Ministry of Economic Affairs, Department of Statistics (wholesale, retail and food services survey), via the DGBAS National Statistics database",
         source_page=DGBAS_PAGE.format(table="A050107020"),
         transform="Computed by the dashboard: year-on-year % change of retail trade turnover (NT$ million, current prices, not inflation-adjusted).",
         why="Is the boom reaching households' spending?"),
    dict(id="unemp", build=build_unemp, chart="line",
         title="Unemployment rate",
         unit="% of labour force, not seasonally adjusted",
         frequency="Monthly",
         source="DGBAS Manpower Survey",
         source_page=DGBAS_PAGE.format(table="A040107010"),
         transform="None (published rate, both sexes).",
         why="Is the boom creating jobs?"),
    dict(id="cpi", build=build_cpi, chart="line",
         title="Consumer price inflation",
         unit="% change, year on year (CPI, 2021 = 100)",
         frequency="Monthly",
         source="DGBAS Consumer Price Index",
         source_page=DGBAS_PAGE.format(table="A030101015"),
         transform="Computed by the dashboard: year-on-year % change of the all-items CPI index. The dashed line marks 2%, the level the CBC treats as its inflation reference point.",
         why="Is strong demand turning into inflation?"),
    dict(id="rates", build=build_rates, chart="line",
         title="Policy rate and 10-year bond yield",
         unit="% per annum",
         frequency="Monthly (discount rate in force at month end; 10-year government bond yield in the secondary market)",
         source="Central Bank of the Republic of China (Taiwan), statistical database tables EG28 (discount rate changes) and EG43 (capital market rates)",
         source_page=CBC_PAGE,
         transform="Discount rate: the dashboard converts CBC's list of rate-change dates into the rate in force at each month end. Bond yield: none.",
         why="How is the central bank responding?"),
    dict(id="fx", build=build_fx, chart="line",
         title="New Taiwan dollar exchange rate",
         unit="NT$ per 1 US$ (interbank closing rate). Higher = weaker NT dollar",
         frequency="Daily (business days)",
         source="Central Bank of the Republic of China (Taiwan): statistical database table EG51 (history), plus the CBC website daily closing-rate page for days after the table's monthly update",
         source_page=CBC_PAGE,
         transform="None. Quotation is NT$ per US$ (indirect for the US dollar, direct for Taiwan): a rise means the NT dollar depreciated.",
         why="Is the trade surplus pushing up the currency?"),
]


def latest_label(lines):
    return max((ln["points"][-1][0] for ln in lines if ln["points"]), default=None)


def main() -> int:
    prev = {}
    if os.path.exists(DATA_PATH):
        with open(DATA_PATH, encoding="utf-8") as f:
            prev = json.load(f)
    prev_series = {s["id"]: s for s in prev.get("series", [])}

    now = datetime.now(timezone.utc)
    out_series, failures, log_rows = [], [], []
    for spec in SERIES:
        meta = {k: v for k, v in spec.items() if k != "build"}
        try:
            built = spec["build"]()
            if not any(ln["points"] for ln in built["lines"]):
                raise ValueError("no observations returned")
            meta.update(built)
            meta["status"] = "ok"
            meta["retrieved_at_utc"] = now.isoformat(timespec="seconds")
        except Exception as e:
            failures.append(f"{spec['id']}: {e}")
            old = prev_series.get(spec["id"])
            if old:
                meta.update({k: old[k] for k in ("lines", "api_urls", "levels", "retrieved_at_utc") if k in old})
            else:
                meta.update(lines=[], api_urls=[])
            meta["status"] = "stale"
            meta["error"] = str(e)[:300]
        meta["latest_observation"] = latest_label(meta.get("lines", []))
        out_series.append(meta)
        log_rows.append(f"{spec['id']}={meta['status']}@{meta['latest_observation']}")
        print(f"{spec['id']:8s} {meta['status']:5s} latest={meta['latest_observation']}", flush=True)

    ok = not failures
    data = dict(
        country="Taiwan",
        question="Is Taiwan's AI-driven export boom spreading into the wider economy, and is it creating inflation or currency pressure for the central bank?",
        last_attempt_utc=now.isoformat(timespec="seconds"),
        last_successful_refresh_utc=now.isoformat(timespec="seconds") if ok else prev.get("last_successful_refresh_utc"),
        last_refresh_status="success" if ok else f"partial failure ({len(failures)} series kept from previous run)",
        failures=failures,
        series=out_series,
    )
    os.makedirs(os.path.dirname(DATA_PATH), exist_ok=True)
    with open(DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))

    new_log = not os.path.exists(LOG_PATH)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        if new_log:
            f.write("run_utc,status,run_id,series_status_and_latest_observation\n")
        f.write(f"{now.isoformat(timespec='seconds')},{'success' if ok else 'partial'},"
                f"{os.environ.get('GITHUB_RUN_ID', 'local')},{' '.join(log_rows)}\n")

    for msg in failures:
        print("FAILED:", msg, file=sys.stderr)
    # Exit 0 on partial failure so the page still deploys with the kept data,
    # but fail hard if nothing at all could be fetched.
    return 1 if len(failures) == len(SERIES) else 0


if __name__ == "__main__":
    sys.exit(main())
