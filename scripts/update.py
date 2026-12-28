#!/usr/bin/env python3
"""매일 09:00/21:00 KST 실행용 데이터 갱신 스크립트.

자동 수집 가능: FRED DGS10 (키 불필요 CSV)
인증키 필요: 한국은행 ECOS (ECOS_API_KEY), OpenDART (DART_API_KEY)
수동/반자동: KRX 외국인 수급 (로그인 필요) -> data/ledger.csv 에 확정치를 기록하면 5/20일 누적 자동 계산
확인 못 한 항목은 값을 비우고 '확인 불가'로 남긴다. 추정 금지.
"""
import csv, io, json, os, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "site" / "data" / "latest.json"
LEDGER = ROOT / "site" / "data" / "ledger.csv"
KST = timezone(timedelta(hours=9))

def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "market-briefing/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")

def fred_dgs10():
    start = (datetime.now(KST) - timedelta(days=30)).strftime("%Y-%m-%d")
    text = fetch(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10&cosd={start}")
    rows = [r for r in csv.DictReader(io.StringIO(text)) if r.get("DGS10") not in (None, "", ".")]
    if len(rows) < 2:
        return None
    last, prev = rows[-1], rows[-2]
    date_key = [k for k in last if k != "DGS10"][0]
    return {"value": float(last["DGS10"]), "as_of": f"{last[date_key]} 미국 종가",
            "change": f"{float(last['DGS10']) - float(prev['DGS10']):+.2f}%p", "status": "확인"}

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

def main():
    data = json.loads(DATA.read_text(encoding="utf-8"))
    updates = {}
    for key, fn in (("us10y", fred_dgs10), ("usdkrw", ecos_usdkrw)):
        try:
            got = fn()
        except Exception:
            got = None
        if got:
            updates[key] = got
    updates.update(ledger_cumulatives())
    for item in data["items"]:
        if item["key"] in updates:
            item.update(updates[item["key"]])
    data["updated_at_kst"] = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    DATA.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print("updated:", sorted(updates) or "none (확인 불가 유지)")

if __name__ == "__main__":
    main()
