#!/usr/bin/env python3
"""매일 09:00/21:00 KST 실행용 데이터 갱신 스크립트 (김본부장의 증시 상황실).

자동 수집 (키 불필요): FRED 공개 CSV
  - 다우 DJIA, 나스닥종합 NASDAQCOM, S&P500 SP500, VIX VIXCLS,
    달러지수 DTWEXBGS(연준 광의 명목지수, ICE DXY와 다름), WTI DCOILWTICO, 미국 10년물 DGS10
인증키 필요: 한국은행 ECOS (ECOS_API_KEY), OpenDART (DART_API_KEY)
수동/반자동: KRX 외국인 수급 (로그인 필요) -> data/ledger.csv 에 확정치를 기록하면 5/20일 누적 자동 계산,
  SOX는 Nasdaq 공식 페이지 확인
경제 캘린더: 연준 FOMC·노동통계국(BLS) 공식 발표 일정(2027년)을 calendar.json으로 생성.
  일정은 공식 발표 기준이며 변경될 수 있어 '예정'으로 표기한다.
확인 못 한 항목은 값을 비우고 '확인 불가'로 남긴다. 추정 금지.
"""
import csv, io, json, os, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "site" / "data" / "latest.json"
CALENDAR = ROOT / "site" / "data" / "calendar.json"
LEDGER = ROOT / "site" / "data" / "ledger.csv"
KST = timezone(timedelta(hours=9))

# key -> (FRED 시리즈, 변화 표기 방식)
FRED_SERIES = {
    "dow": ("DJIA", "pct"),
    "nasdaq": ("NASDAQCOM", "pct"),
    "sp500": ("SP500", "pct"),
    "vix": ("VIXCLS", "pt"),
    "dollar_index": ("DTWEXBGS", "pt"),
    "wti": ("DCOILWTICO", "usd"),
    "us10y": ("DGS10", "pp"),
}

ITEM_SEED = [
    {"key": "dow", "label": "다우지수", "unit": "pt", "group": "종합 시장 상황판",
     "source": "FRED DJIA (S&P Dow Jones Indices)", "source_url": "https://fred.stlouisfed.org/series/DJIA"},
    {"key": "nasdaq", "label": "나스닥종합지수", "unit": "pt", "group": "종합 시장 상황판",
     "source": "FRED NASDAQCOM (Nasdaq)", "source_url": "https://fred.stlouisfed.org/series/NASDAQCOM"},
    {"key": "sp500", "label": "S&P500", "unit": "pt", "group": "종합 시장 상황판",
     "source": "FRED SP500 (S&P Dow Jones Indices)", "source_url": "https://fred.stlouisfed.org/series/SP500"},
    {"key": "vix", "label": "VIX 변동성지수", "unit": "pt", "group": "종합 시장 상황판",
     "source": "FRED VIXCLS (CBOE)", "source_url": "https://fred.stlouisfed.org/series/VIXCLS"},
    {"key": "dollar_index", "label": "달러지수 (연준 광의 명목지수)", "unit": "pt", "group": "종합 시장 상황판",
     "source": "FRED DTWEXBGS (연방준비제도, ICE DXY와 다른 지수)", "source_url": "https://fred.stlouisfed.org/series/DTWEXBGS"},
    {"key": "wti", "label": "국제유가 WTI", "unit": "달러/배럴", "group": "종합 시장 상황판",
     "source": "FRED DCOILWTICO (EIA)", "source_url": "https://fred.stlouisfed.org/series/DCOILWTICO"},
]

def fetch(url):
    # 일부 실행 환경에서는 urllib이 프록시 인증을 처리하지 못해 curl을 먼저 쓴다.
    import shutil, subprocess
    if shutil.which("curl"):
        out = subprocess.run(["curl", "-fsSL", "--max-time", "60", "--retry", "2",
                              "-A", "market-briefing/1.0", url],
                             capture_output=True, timeout=200)
        if out.returncode == 0:
            return out.stdout.decode("utf-8", "replace")
        raise RuntimeError(f"curl failed: {out.returncode}")
    req = urllib.request.Request(url, headers={"User-Agent": "market-briefing/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")

def fred_series(series, mode):
    start = (datetime.now(KST) - timedelta(days=45)).strftime("%Y-%m-%d")
    text = fetch(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}&cosd={start}")
    rows = [r for r in csv.DictReader(io.StringIO(text)) if r.get(series) not in (None, "", ".")]
    if len(rows) < 2:
        return None
    last, prev = rows[-1], rows[-2]
    date_key = [k for k in last if k != series][0]
    value, before = float(last[series]), float(prev[series])
    diff = value - before
    if mode == "pct":
        change = f"{diff:+,.2f} ({diff / before * 100:+.2f}%)"
    elif mode == "pp":
        change = f"{diff:+.2f}%p"
    elif mode == "usd":
        change = f"{diff:+.2f}달러"
    else:
        change = f"{diff:+.2f}pt"
    return {"value": value, "as_of": f"{last[date_key]} 미국 종가",
            "change": change, "status": "확인"}

def ecos_usdkrw():
    key = os.environ.get("ECOS_API_KEY")
    if not key:
        return None
    end = datetime.now(KST); start = end - timedelta(days=14)
    url = (f"https://ecos.bok.or.kr/api/StatisticSearch/{key}/json/kr/1/20/731Y003/D/"
           f"{start:%Y%m%d}/{end:%Y%m%d}/0000003")
    rows = json.loads(fetch(url)).get("StatisticSearch", {}).get("row", [])
    if len(rows) < 2:
        return None
    last, prev = rows[-1], rows[-2]
    return {"value": float(last["DATA_VALUE"]), "as_of": f"{last['TIME']} 종가 15:30",
            "change": f"{float(last['DATA_VALUE']) - float(prev['DATA_VALUE']):+.1f}원", "status": "확인"}

def dart_disclosures():
    """OpenDART 최근 공시. 인증키 없으면 None (확인 불가 유지)."""
    key = os.environ.get("DART_API_KEY")
    if not key:
        return None
    end = datetime.now(KST); start = end - timedelta(days=1)
    url = (f"https://opendart.fss.or.kr/api/list.json?crtfc_key={key}"
           f"&bgn_de={start:%Y%m%d}&end_de={end:%Y%m%d}&page_count=20&sort=date&sort_mth=desc")
    payload = json.loads(fetch(url))
    if payload.get("status") != "000":
        return None
    out = []
    for row in payload.get("list", [])[:10]:
        out.append(f"{row.get('rcept_dt','')} {row.get('corp_name','')} — {row.get('report_nm','')}")
    return out or None

def ledger_cumulatives():
    if not LEDGER.exists():
        return {}
    rows = list(csv.DictReader(LEDGER.open(encoding="utf-8")))
    rows = [r for r in rows if r.get("kospi_foreign")]
    out = {}
    if rows:
        out["kospi_foreign_today"] = {"value": float(rows[-1]["kospi_foreign"]),
            "as_of": rows[-1]["date"] + " 확정", "change": None, "status": "확인"}
    for key, n in (("kospi_foreign_5d", 5), ("kospi_foreign_20d", 20)):
        if len(rows) >= n:
            out[key] = {"value": sum(float(r["kospi_foreign"]) for r in rows[-n:]),
                "as_of": f"{rows[-n]['date']}~{rows[-1]['date']}", "change": None, "status": "확인"}
    return out

# --- 경제 캘린더: 공식 발표 일정 (2027년, 2026-12-28 확인) ---
FOMC_URL = "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261112a.htm"
BLS_URL = "https://www.bls.gov/schedule/2027/home.htm"
# (결정일, 비고) 2026-11-12 연준 수정 일정. 10월 회의는 전략 회의로 금리 결정 없음, 12월 회의 없음.
FOMC_2027 = [("2027-01-27", ""), ("2027-03-17", "경제전망 발표"), ("2027-04-28", ""),
             ("2027-06-09", "경제전망 발표"), ("2027-07-28", ""), ("2027-09-15", "경제전망 발표"),
             ("2027-11-17", "경제전망 발표")]
CPI_2027 = ["2027-01-13", "2027-02-11", "2027-03-10", "2027-04-13", "2027-05-12", "2027-06-10",
            "2027-07-14", "2027-08-11", "2027-09-14", "2027-10-14", "2027-11-10", "2027-12-10"]
JOBS_2027 = ["2027-01-08", "2027-02-05", "2027-03-05", "2027-04-02", "2027-05-07", "2027-06-04",
             "2027-07-02", "2027-08-06", "2027-09-03", "2027-10-08", "2027-11-05", "2027-12-03"]

def kst_label(date_str, hour_et, minute_et=0):
    et = datetime.strptime(date_str, "%Y-%m-%d").replace(
        hour=hour_et, minute=minute_et, tzinfo=ZoneInfo("America/New_York"))
    kst = et.astimezone(KST)
    return kst.strftime("%Y-%m-%d %H:%M") + " KST"

def build_calendar():
    events = []
    for date, note in FOMC_2027:
        events.append({"date": date, "title": "미국 FOMC 금리 결정" + (f" ({note})" if note else ""),
                       "time_kst": kst_label(date, 14), "status": "예정",
                       "source": "미국 연방준비제도 공식 일정 (2026-11-12 수정)", "source_url": FOMC_URL})
    events.append({"date": "2027-10-26", "title": "미국 FOMC 전략 회의 (금리 결정 없음)",
                   "time_kst": "2027-10-26~27", "status": "예정",
                   "source": "미국 연방준비제도 공식 일정 (2026-11-12 수정)", "source_url": FOMC_URL})
    for date in CPI_2027:
        events.append({"date": date, "title": "미국 소비자물가지수(CPI) 발표",
                       "time_kst": kst_label(date, 8, 30), "status": "예정",
                       "source": "미국 노동통계국(BLS) 공식 일정", "source_url": BLS_URL})
    for date in JOBS_2027:
        events.append({"date": date, "title": "미국 고용보고서 발표",
                       "time_kst": kst_label(date, 8, 30), "status": "예정",
                       "source": "미국 노동통계국(BLS) 공식 일정", "source_url": BLS_URL})
    events.sort(key=lambda e: e["date"])
    return {"note": "공식 발표 일정 기준 '예정'입니다. 일정은 변경될 수 있으니 출처에서 다시 확인하세요.",
            "events": events}

def main():
    data = json.loads(DATA.read_text(encoding="utf-8"))
    existing = {item["key"] for item in data["items"]}
    for seed in ITEM_SEED:
        if seed["key"] not in existing:
            data["items"].append({**seed, "value": None, "as_of": None,
                                  "change": None, "status": "확인 불가"})
    for item in data["items"]:
        global_keys = {s["key"] for s in ITEM_SEED} | {"usdkrw", "us10y", "sox"}
        item.setdefault("group", "종합 시장 상황판" if item["key"] in global_keys else "외국인 수급")

    updates = {}
    from concurrent.futures import ThreadPoolExecutor
    def _fred(item):
        key, (series, mode) = item
        try:
            return key, fred_series(series, mode)
        except Exception:
            return key, None
    with ThreadPoolExecutor(max_workers=7) as pool:
        for key, got in pool.map(_fred, FRED_SERIES.items()):
            if got:
                updates[key] = got
    try:
        got = ecos_usdkrw()
    except Exception:
        got = None
    if got:
        updates["usdkrw"] = got
    updates.update(ledger_cumulatives())
    for item in data["items"]:
        if item["key"] in updates:
            item.update(updates[item["key"]])

    try:
        disclosures = dart_disclosures()
    except Exception:
        disclosures = None
    if disclosures:
        data["disclosures"] = disclosures
        data["disclosures_note"] = "OpenDART 최근 공시 (확정 공시 기준, 전망 아님)"

    data["updated_at_kst"] = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    DATA.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    CALENDAR.write_text(json.dumps(build_calendar(), ensure_ascii=False, indent=1), encoding="utf-8")
    print("updated:", sorted(updates) or "none (확인 불가 유지)",
          "| disclosures:", len(disclosures) if disclosures else "확인 불가 유지",
          "| calendar events:", len(build_calendar()["events"]))

if __name__ == "__main__":
    main()
