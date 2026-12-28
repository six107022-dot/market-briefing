#!/usr/bin/env python3
"""날짜별 브리핑용 과거 5일(오늘 제외) 기초 자료 생성.

확인 가능한 수치만 채운다:
- 미국 지표: FRED 공개 CSV (다우·나스닥·S&P500·VIX·달러지수·WTI·미국 10년물)
- SOX: latest.json에 확인된 날짜의 값만 재사용 (Nasdaq 공식 페이지 확인분)
확인 못 한 항목은 사유와 함께 '확인 불가'로 남긴다. 추정 금지.
- 외국인 수급·종목 수급: KRX 로그인 조회 필요, 일별 기록 없음
- 원·달러 환율: ECOS 인증키 발급 전
주말은 국내·미국 시장 휴장, 2026-12-25는 성탄절 휴장(국내·미국).
"""
import csv, io, json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import update  # 같은 폴더의 fetch 재사용

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "site" / "data"
KST = timezone(timedelta(hours=9))
WEEKDAY = ["월", "화", "수", "목", "금", "토", "일"]
HOLIDAYS = {"2026-12-25": "성탄절 휴장 (국내·미국 시장)"}

LABELS = {
    "dow": ("다우지수", "pt"), "nasdaq": ("나스닥종합지수", "pt"),
    "sp500": ("S&P500", "pt"), "vix": ("VIX 변동성지수", "pt"),
    "dollar_index": ("달러지수 (연준 광의 명목지수)", "pt"),
    "wti": ("국제유가 WTI", "달러/배럴"), "us10y": ("미국 10년물 국채금리", "%"),
}
SOURCES = {
    "dow": "FRED DJIA", "nasdaq": "FRED NASDAQCOM", "sp500": "FRED SP500",
    "vix": "FRED VIXCLS", "dollar_index": "FRED DTWEXBGS",
    "wti": "FRED DCOILWTICO", "us10y": "FRED DGS10",
}

def fred_history(series, start, end):
    import subprocess
    out = subprocess.run(["curl", "-fsSL", "--max-time", "25",
        f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}&cosd={start}&coed={end}"],
        capture_output=True, timeout=40)
    if out.returncode != 0:
        raise RuntimeError("curl failed")
    text = out.stdout.decode("utf-8", "replace")
    out = {}
    for row in csv.DictReader(io.StringIO(text)):
        date = row.get("observation_date") or row.get("DATE")
        val = row.get(series)
        if date and val not in (None, "", "."):
            out[date] = float(val)
    return out

def main():
    today = datetime.now(KST).date()
    month_start = today.replace(day=1)
    days = [today - timedelta(days=i) for i in range(1, (today - month_start).days + 1)]  # 이번 달 1일~어제
    start = (month_start - timedelta(days=20)).isoformat()  # 이동평균 계산용 이전 자료 포함
    end = days[0].isoformat()
    series_data = {}
    from concurrent.futures import ThreadPoolExecutor
    def _one(item):
        key, (series, _mode) = item
        try:
            return key, fred_history(series, start, end)
        except Exception:
            return key, {}
    with ThreadPoolExecutor(max_workers=7) as pool:
        for key, got in pool.map(_one, update.FRED_SERIES.items()):
            series_data[key] = got
    latest = json.loads((DATA / "latest.json").read_text(encoding="utf-8"))
    sox_known = {}
    for it in latest["items"]:
        if it["key"] == "sox" and it.get("value") is not None and it.get("as_of"):
            sox_known[it["as_of"][:10]] = it["value"]

    out_days = []
    for day in days:
        ds = day.isoformat()
        weekend = day.weekday() >= 5
        holiday = HOLIDAYS.get(ds)
        closed = weekend or bool(holiday)
        items = []
        def add(label, value, unit, source, reason=None):
            items.append({"label": label, "value": value, "unit": unit,
                          "source": source, "status": "확인" if value is not None else "확인 불가",
                          "reason": reason})
        if closed:
            note = holiday or "주말 휴장 (국내·미국 시장)"
            add("시장 개장 여부", None, "", "거래일 기준", note + "이라 당일 수치가 없습니다.")
        else:
            add("코스피 외국인 순매수", None, "억 원", "한국거래소 KRX",
                "거래소 확정치를 아직 기록하지 않았습니다. 로그인 조회 후 기록하면 채워집니다.")
            add("삼성전자·SK하이닉스 외국인 수급", None, "억 원", "한국거래소 KRX",
                "거래소 확정치를 아직 기록하지 않았습니다. 로그인 조회 후 기록하면 채워집니다.")
            add("원·달러 환율 (종가)", None, "원", "한국은행 ECOS 731Y003",
                "ECOS 인증키 발급 전이라 자동 수집을 켜지 못했습니다.")
            for key, (label, unit) in LABELS.items():
                val = series_data.get(key, {}).get(ds)
                add(label, val, unit, SOURCES[key],
                    None if val is not None else "FRED에 해당 날짜 값이 아직 반영되지 않았습니다.")
            sox = sox_known.get(ds)
            add("필라델피아 반도체지수 (SOX)", sox, "pt", "Nasdaq Index 공식 페이지",
                None if sox is not None else "Nasdaq 공식 페이지에서 해당 날짜 종가를 아직 확인하지 못했습니다.")
        out_days.append({"date": ds, "weekday": WEEKDAY[day.weekday()],
                         "closed": closed, "items": items})
    moving = []
    for key, (label, unit) in LABELS.items():
        vals = [series_data[key][d] for d in sorted(series_data.get(key, {}))]
        entry = {"label": label, "unit": unit, "source": SOURCES[key]}
        for n in (5, 10, 20):
            entry[f"ma{n}"] = round(sum(vals[-n:]) / n, 2) if len(vals) >= n else None
        entry["last_date"] = sorted(series_data.get(key, {}))[-1] if series_data.get(key) else None
        moving.append(entry)
    payload = {"moving_averages": moving,
               "flow_cumulative_note": "외국인 수급 5일·10일·20일 누적은 일별 확정치 기록이 부족해 확인 불가입니다. 거래소 확정치를 기록한 뒤부터 매일 저녁 9시 갱신에서 자동 계산합니다.",
               "generated_at_kst": datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
               "note": "이번 달 1일부터 어제까지의 기초 자료입니다. 확인 가능한 수치만 채우고, 확인 못 한 항목은 사유와 함께 확인 불가로 표시합니다.",
               "days": out_days}
    (DATA / "history.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    for d in out_days:
        got = sum(1 for i in d["items"] if i["value"] is not None)
        print(d["date"], d["weekday"], "휴장" if d["closed"] else f"확인 {got}개")

if __name__ == "__main__":
    main()
