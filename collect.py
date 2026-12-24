#!/usr/bin/env python3
"""每 30 秒向 YouBike 官方站點資料要一次，記下崇德路三站的狀態（一個月）。
輸出：data/raw/YYYY-MM-DD.jsonl，每行一筆（抓取時間＋該站欄位）。
用 ETag 條件請求：資料沒變時伺服器只回 304，不重抓整份。"""
import json, time, gzip, urllib.request, datetime as dt, pathlib, sys

URL = "https://apis.youbike.com.tw/json/station-yb2.json"
STATIONS = {"500608143": "崇德青島路口", "500608142": "崇德公園", "500608144": "崇德北平路口"}
KEEP = ["station_no", "name_tw", "status", "parking_spaces", "available_spaces",
        "available_spaces_detail", "empty_spaces", "forbidden_spaces", "updated_at", "time"]
PERIOD = 30
END = dt.datetime(2027, 1, 24, 9, 0)          # 一個月：2026-12-24 09:00 起
OUT = pathlib.Path(__file__).resolve().parent / "data" / "raw"
TOTAL = int((END - dt.datetime(2026, 12, 24, 9, 0)).total_seconds() // PERIOD)

etag, k, fails = None, 0, 0
while dt.datetime.now() < END:
    t0 = time.time()
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        req = urllib.request.Request(URL, headers={"Accept-Encoding": "gzip", "User-Agent": "station-logger/1.0"})
        if etag: req.add_header("If-None-Match", etag)
        try:
            with urllib.request.urlopen(req, timeout=25) as r:
                body = r.read()
                if r.headers.get("Content-Encoding") == "gzip": body = gzip.decompress(body)
                etag = r.headers.get("ETag")
                data = json.loads(body)
            rows = [{"fetch": now, **{x: s.get(x) for x in KEEP}} for s in data if s.get("station_no") in STATIONS]
            if len(rows) != len(STATIONS):
                print(f"{now} 警告：只找到 {len(rows)} 站", flush=True)
            with open(OUT / f"{now[:10]}.jsonl", "a") as f:
                for row in rows: f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except urllib.error.HTTPError as e:
            if e.code != 304: raise
        fails = 0
    except Exception as e:
        fails += 1
        print(f"{now} 抓取失敗（連續 {fails} 次）：{e!r}", flush=True)
        with open(OUT / "errors.log", "a") as f: f.write(f"{now}\t{e!r}\n")
    k += 1
    if k % 20 == 1:
        done = int((dt.datetime.now() - dt.datetime(2026, 12, 24, 9, 0)).total_seconds() // PERIOD)
        print(f"第 {max(done,1)}/{TOTAL} 批  {now}", flush=True)
    time.sleep(max(1, PERIOD - (time.time() - t0)))
print("一個月紀錄結束", flush=True)
