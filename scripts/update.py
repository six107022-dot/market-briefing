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

# 확인 불가 사유와 해소·갱신 시간대 안내.
# 실제 사유만 적는다: 거래소 확정치 미기록, 장부 기록 부족, 인증키 발급 전, 자동 수집 실패.
# 정기 갱신은 매일 오전 9시·저녁 9시(KST). 발표 시각은 PLAN.md의 출처 검증 결과 기준.
KRX_REASON = "한국거래소 확정 수치를 아직 기록하지 않았습니다. 거래소 자료는 로그인 조회가 필요해 확인 후 기록합니다."
KRX_NEXT = "거래일 정규장 마감 후 15:45경 1차, 18:00경 최종 확정 → 저녁 9시 갱신에 반영 (다음 날 오전 9시에는 전 거래일 확정치 기준)"
US_NEXT = "미국 영업일 장 마감 후 → 다음 날 오전 9시 갱신에 반영 시도 (미국 휴장일에는 직전 종가 유지)"
UNAVAILABLE_INFO = {
    "kospi_foreign_today": (KRX_REASON, KRX_NEXT),
    "samsung_foreign": (KRX_REASON, KRX_NEXT),
    "hynix_foreign": (KRX_REASON, KRX_NEXT),
    "kospi_foreign_5d": (None, "일별 확정치가 5거래일 쌓인 뒤부터 표시 → 매일 저녁 9시 갱신에서 누적 계산"),
    "kospi_foreign_20d": (None, "일별 확정치가 20거래일 쌓인 뒤부터 표시 → 매일 저녁 9시 갱신에서 누적 계산"),
    "usdkrw": ("한국은행 ECOS 인증키 발급 전이라 자동 수집을 켜지 못했습니다.",
               "인증키 등록 후 영업일 15:30 종가 확정 → 저녁 9시 갱신에 반영 (오전 9시에는 전 영업일 종가)"),
    "sox": ("Nasdaq 공식 페이지에서 전일 종가를 아직 확인하지 못했습니다.", US_NEXT),
}
for _k in FRED_SERIES:
    UNAVAILABLE_INFO.setdefault(_k, ("자동 수집에 실패했거나 아직 수집 전입니다. 추정하지 않고 비워 둡니다.", US_NEXT))

def ledger_row_count():
    if not LEDGER.exists():
        return 0
    return sum(1 for r in csv.DictReader(LEDGER.open(encoding="utf-8")) if r.get("kospi_foreign"))

def apply_unavailable_info(data):
    """값이 없는 항목에 사유(unavailable_reason)와 다음 갱신 안내(next_update)를 붙인다."""
    rows = ledger_row_count()
    for item in data["items"]:
        if item.get("value") is not None:
            item.pop("unavailable_reason", None)
            item.pop("next_update", None)
            continue
        reason, nxt = UNAVAILABLE_INFO.get(item["key"], ("아직 확인하지 못했습니다.", "매일 오전 9시·저녁 9시 정기 갱신"))
        if item["key"] in ("kospi_foreign_5d", "kospi_foreign_20d"):
            need = 5 if item["key"].endswith("5d") else 20
            reason = f"일별 확정치 기록이 {rows}거래일분뿐이라 {need}거래일 누적을 계산할 수 없습니다. 추정하지 않습니다."
        item["unavailable_reason"] = reason
        item["next_update"] = nxt
    if not data.get("disclosures"):
        data["disclosures_reason"] = "최근 공시를 이번 갱신에서 확인하지 못했습니다. OpenDART 인증키는 연결돼 있으나 서버 접속이 막힐 수 있어 DART 공개 목록으로도 함께 확인합니다."
        data["disclosures_next_update"] = "매일 오전 9시·저녁 9시 갱신에서 최근 공시를 다시 수집합니다. 공시 자체는 장중 실시간으로 발표됩니다."
    else:
        data.pop("disclosures_reason", None)
        data.pop("disclosures_next_update", None)
    return data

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
    """최근 공시. 1차: OpenDART API(인증키는 Secure Vault 연결 custom.opendart 경유).
    OpenDART 서버가 수집 환경 접속을 차단하면 2차로 DART 최근공시 공개 목록을 쓴다."""
    import subprocess
    helper = "/home/hatch/workspace/custom-connectors/custom.opendart/bin/disclosures.py"
    try:
        out = subprocess.run(["python3", helper, "--days", "1", "--count", "10"],
                             capture_output=True, timeout=60)
        if out.returncode == 0:
            payload = json.loads(out.stdout.decode("utf-8", "replace"))
            if payload.get("status") == "000" and payload.get("disclosures"):
                return payload["disclosures"]
    except Exception:
        pass
    # 2차: DART(dart.fss.or.kr) 최근공시 공개 목록
    import html as html_mod, re, shutil
    if not shutil.which("curl"):
        return None
    out = subprocess.run(
        ["curl", "-fsSL", "--max-time", "30", "-A", "Mozilla/5.0",
         "-e", "https://dart.fss.or.kr/dsac001/mainAll.do",
         "-d", "currentPage=1&maxResults=15&maxLinks=10&sort=&series=&pageGrouping=&mdayCnt=0&selectDate=&textCrpCik=",
         "https://dart.fss.or.kr/dsac001/search.ax"],
        capture_output=True, timeout=60)
    if out.returncode != 0:
        return None
    page = out.stdout.decode("utf-8", "replace")
    results = []
    for row in re.findall(r"<tr.*?</tr>", page, re.S):
        cells = [re.sub(r"\s+", " ", html_mod.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
                 for c in re.findall(r"<td.*?</td>", row, re.S)]
        cells = [c for c in cells if c]
        # 셀 구성: 시각, 시장+회사명, 보고서명, 제출인, 접수일, ...
        if len(cells) >= 5 and re.match(r"\d{2}:\d{2}", cells[0]):
            corp = re.sub(r"^(유|코|넥|기)\s+", "", cells[1])
            results.append(f"{cells[4]} {cells[0]} {corp} — {cells[2]}")
        if len(results) >= 10:
            break
    return results or None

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
        data["disclosures_note"] = "금융감독원 DART 최근 공시 (확정 공시 기준, 전망 아님)"

    apply_unavailable_info(data)
    applied = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    data["updated_at_kst"] = applied
    data["applied_at_kst"] = applied  # 홈페이지 상단 「데이터 적용 시각」 표시용
    DATA.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    calendar = build_calendar()
    calendar["updated_at_kst"] = applied
    calendar["applied_at_kst"] = applied
    CALENDAR.write_text(json.dumps(calendar, ensure_ascii=False, indent=1), encoding="utf-8")
    print("updated:", sorted(updates) or "none (확인 불가 유지)",
          "| disclosures:", len(disclosures) if disclosures else "확인 불가 유지",
          "| calendar events:", len(build_calendar()["events"]))

if __name__ == "__main__":
    main()
