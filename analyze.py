#!/usr/bin/env python3
"""把 data/raw/*.jsonl 整理成網頁用的 docs/data/*.json 與每日 CSV。
規則（網頁「怎麼算的」一節寫的就是這些）：
- 同一站連續兩筆「來源時間」不同的讀數，可借車數變少 → 借出；變多 → 還入。
- 一次讀數間隔內變動 ≥ DISPATCH 台 → 標成「疑似調度」（貨車補車或載走），不算進借出／還入統計。
- 讀數間隔超過 GAP 分鐘 → 視為資料缺口，該次變動標記「跨缺口」，也不算進統計。
- 空站＝可借車數 0；滿站＝可還空位 0。以每分鐘狀態計算時間比例（缺口內不計）。
"""
import json, glob, csv, datetime as dt, pathlib, collections

ROOT = pathlib.Path(__file__).resolve().parent
RAW = ROOT / "data" / "raw"
OUT = ROOT / "docs" / "data"
STATIONS = [("500608143", "崇德青島路口"), ("500608142", "崇德公園"), ("500608144", "崇德北平路口")]
DISPATCH = 4
GAP = 10          # 分鐘
HOLIDAYS = {"2027-01-01"}
WD = "一二三四五六日"
WIN = (7*60+20, 7*60+35)    # 早上 7:20 到 7:35（含頭尾，共 16 分鐘）
WIN_MIN_COVER = 12          # 那天這段至少要有 12 分鐘資料才算

def P(s): return dt.datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
def F(t): return t.strftime("%Y-%m-%d %H:%M")
def dtype(d): return "holiday" if (d.weekday() >= 5 or d.strftime("%Y-%m-%d") in HOLIDAYS) else "workday"

rows = collections.defaultdict(list)
for fn in sorted(glob.glob(str(RAW / "*.jsonl"))):
    for line in open(fn):
        try: r = json.loads(line)
        except Exception: continue
        rows[r["station_no"]].append(r)

OUT.mkdir(parents=True, exist_ok=True); (OUT / "records").mkdir(exist_ok=True)
summary = {"generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "dispatch_threshold": DISPATCH,
           "gap_minutes": GAP, "window": ["07:20", "07:35"], "window_min_cover": WIN_MIN_COVER, "stations": []}
all_events = []
daily_csv = collections.defaultdict(list)

for sno, short in STATIONS:
    rs = sorted(rows.get(sno, []), key=lambda r: r["fetch"])
    obs, seen = [], set()
    for r in rs:
        t = r.get("time") or r["fetch"]
        key = (t, r["available_spaces"], r["empty_spaces"], r["status"], r["forbidden_spaces"])
        if key in seen: continue
        seen.add(key)
        obs.append({"t": P(t), "bikes": r["available_spaces"], "free": r["empty_spaces"],
                    "cap": r["parking_spaces"], "forbid": r["forbidden_spaces"], "status": r["status"],
                    "eyb": (r.get("available_spaces_detail") or {}).get("eyb", 0), "name": r["name_tw"]})
    obs.sort(key=lambda o: o["t"])
    # 同一來源時間只留最後一筆
    ded = []
    for o in obs:
        if ded and ded[-1]["t"] == o["t"]: ded[-1] = o
        else: ded.append(o)
    obs = ded
    st = {"no": sno, "short": short, "name": obs[-1]["name"] if obs else short,
          "cap": obs[-1]["cap"] if obs else None, "n_obs": len(obs)}
    for o in obs:
        daily_csv[o["t"].strftime("%Y-%m-%d")].append([F(o["t"]) + o["t"].strftime(":%S"), sno, o["name"], o["cap"], o["bikes"], o["eyb"], o["free"], o["forbid"], o["status"]])
    if not obs:
        summary["stations"].append(st); continue

    # 事件
    events, gaps = [], []
    for a, b in zip(obs, obs[1:]):
        gapmin = (b["t"] - a["t"]).total_seconds() / 60
        if gapmin > GAP: gaps.append([F(a["t"]), F(b["t"]), round(gapmin)])
        d = b["bikes"] - a["bikes"]
        if d == 0: continue
        kind = "gap" if gapmin > GAP else ("dispatch" if abs(d) >= DISPATCH else ("return" if d > 0 else "borrow"))
        events.append({"t": F(b["t"]), "prev": F(a["t"]), "s": sno, "from": a["bikes"], "to": b["bikes"], "d": d, "k": kind})
    all_events += events

    # 每分鐘狀態（缺口內不計）
    minute = {}
    for a, b in zip(obs, obs[1:] + [None]):
        end = b["t"] if b else a["t"] + dt.timedelta(minutes=1)
        end = min(end, a["t"] + dt.timedelta(minutes=GAP))
        m = a["t"].replace(second=0)
        while m < end:
            minute[m] = (a["bikes"], a["free"]); m += dt.timedelta(minutes=1)

    # 每天每小時覆蓋分鐘、借出、還入
    cover = collections.Counter(); bor = collections.Counter(); ret = collections.Counter(); disp = collections.Counter()
    for m in minute: cover[(m.date(), m.hour)] += 1
    daily = collections.defaultdict(lambda: {"borrow": 0, "return": 0, "dispatch_in": 0, "dispatch_out": 0, "n_dispatch": 0})
    for e in events:
        t = P(e["t"] + ":00"); day = t.strftime("%Y-%m-%d")
        if e["k"] == "borrow": bor[(t.date(), t.hour)] += -e["d"]; daily[day]["borrow"] += -e["d"]
        elif e["k"] == "return": ret[(t.date(), t.hour)] += e["d"]; daily[day]["return"] += e["d"]
        elif e["k"] == "dispatch":
            daily[day]["n_dispatch"] += 1
            daily[day]["dispatch_in" if e["d"] > 0 else "dispatch_out"] += abs(e["d"])
            disp[t.hour] += 1
    # 時段平均（每天每小時）：只用覆蓋 ≥ 30 分鐘的小時
    hourly = {k: {"borrow": [0]*24, "return": [0]*24, "days": [0]*24} for k in ("workday", "holiday")}
    heat = {"sum": [[0]*24 for _ in range(7)], "n": [[0]*24 for _ in range(7)]}
    for (d, h), c in cover.items():
        if c < 30: continue
        k = dtype(d); hb, hr = bor[(d, h)], ret[(d, h)]
        hourly[k]["borrow"][h] += hb; hourly[k]["return"][h] += hr; hourly[k]["days"][h] += 1
        heat["sum"][d.weekday()][h] += hb + hr; heat["n"][d.weekday()][h] += 1
    for k in hourly:
        hb = hourly[k]
        hb["borrow_avg"] = [round(b/n, 2) if n else None for b, n in zip(hb["borrow"], hb["days"])]
        hb["return_avg"] = [round(r/n, 2) if n else None for r, n in zip(hb["return"], hb["days"])]
    st["hourly"] = hourly
    st["heat"] = [[round(s/n, 2) if n else None for s, n in zip(rs_, ns)] for rs_, ns in zip(heat["sum"], heat["n"])]
    st["heat_n"] = heat["n"]

    # 空站／滿站
    emp_h = [0]*24; full_h = [0]*24; cov_h = [0]*24
    for m, (bk, fr) in minute.items():
        cov_h[m.hour] += 1; emp_h[m.hour] += bk == 0; full_h[m.hour] += fr == 0
    tot = sum(cov_h)
    st["covered_minutes"] = tot
    st["empty_pct"] = round(100*sum(emp_h)/tot, 1) if tot else None
    st["full_pct"] = round(100*sum(full_h)/tot, 1) if tot else None
    st["empty_pct_by_hour"] = [round(100*e/c, 1) if c else None for e, c in zip(emp_h, cov_h)]
    st["full_pct_by_hour"] = [round(100*f/c, 1) if c else None for f, c in zip(full_h, cov_h)]
    # 最長空站
    longest, cur, start = 0, 0, None; prev = None; lstart = None
    for m in sorted(minute):
        if minute[m][0] == 0 and prev is not None and m - prev == dt.timedelta(minutes=1) and cur:
            cur += 1
        elif minute[m][0] == 0: cur, start = 1, m
        else: cur = 0
        if cur > longest: longest, lstart = cur, start
        prev = m
    st["longest_empty_min"] = longest; st["longest_empty_start"] = F(lstart) if lstart else None

    # 早上固定時段（含頭尾，每分鐘一個讀數）
    win_days = collections.defaultdict(list)
    for m, (bk, fr) in minute.items():
        mm = m.hour*60 + m.minute
        if WIN[0] <= mm <= WIN[1]: win_days[m.date()].append((mm, bk, fr))
    wev = collections.defaultdict(lambda: [0, 0])
    for e in events:
        t = P(e["t"] + ":00"); mm = t.hour*60 + t.minute
        if WIN[0] < mm <= WIN[1]:
            if e["k"] == "borrow": wev[t.date()][0] += -e["d"]
            elif e["k"] == "return": wev[t.date()][1] += e["d"]
    wdet = []
    for d, xs in sorted(win_days.items()):
        if len(xs) < WIN_MIN_COVER: continue
        xs.sort(); bks = [x[1] for x in xs]
        at = {x[0]: x[1] for x in xs}
        wdet.append({"day": d.strftime("%Y-%m-%d"), "wd": d.weekday(), "holiday": d.strftime("%Y-%m-%d") in HOLIDAYS,
                     "n_min": len(xs), "mean": round(sum(bks)/len(bks), 2), "min": min(bks), "max": max(bks),
                     "start": at.get(WIN[0]), "end": at.get(WIN[1]),
                     "empty_min": sum(b == 0 for b in bks), "full_min": sum(x[2] == 0 for x in xs),
                     "borrow": wev[d][0], "return": wev[d][1]})
    wstat = []
    for wd in range(7):
        ds = [x for x in wdet if x["wd"] == wd]
        if not ds: wstat.append({"wd": wd, "n_days": 0}); continue
        means = sorted(x["mean"] for x in ds); nmin = sum(x["n_min"] for x in ds)
        starts = [x["start"] for x in ds if x["start"] is not None]
        ends = [x["end"] for x in ds if x["end"] is not None]
        nets = [x["end"] - x["start"] for x in ds if x["start"] is not None and x["end"] is not None]
        k = len(means)
        wstat.append({"wd": wd, "n_days": k,
            "mean": round(sum(x["mean"]*x["n_min"] for x in ds)/nmin, 2),
            "median": means[k//2] if k % 2 else round((means[k//2-1]+means[k//2])/2, 2),
            "min": min(x["min"] for x in ds), "max": max(x["max"] for x in ds),
            "start_mean": round(sum(starts)/len(starts), 2) if starts else None,
            "end_mean": round(sum(ends)/len(ends), 2) if ends else None,
            "net_mean": round(sum(nets)/len(nets), 2) if nets else None,
            "empty_pct": round(100*sum(x["empty_min"] for x in ds)/nmin, 1),
            "days_any_empty": sum(x["empty_min"] > 0 for x in ds),
            "days_full_ok": sum(x["min"] >= 1 for x in ds),
            "full_pct": round(100*sum(x["full_min"] for x in ds)/nmin, 1),
            "borrow_mean": round(sum(x["borrow"] for x in ds)/k, 2),
            "return_mean": round(sum(x["return"] for x in ds)/k, 2)})
    # 每分鐘平均曲線（依星期）
    curve = [[None]*(WIN[1]-WIN[0]+1) for _ in range(7)]
    for wd in range(7):
        for i, mm in enumerate(range(WIN[0], WIN[1]+1)):
            v = [b for d, xs in win_days.items() if d.weekday() == wd and len(xs) >= WIN_MIN_COVER for (m2, b, f) in xs if m2 == mm]
            if v: curve[wd][i] = round(sum(v)/len(v), 2)
    st["window"] = {"by_weekday": wstat, "days": wdet, "curve": curve}

    st["daily"] = [{"day": d, "wd": WD[P(d+" 00:00:00").weekday()], **v} for d, v in sorted(daily.items())]
    st["totals"] = {"borrow": sum(v["borrow"] for v in daily.values()), "return": sum(v["return"] for v in daily.values()),
                    "n_dispatch": sum(v["n_dispatch"] for v in daily.values())}
    st["dispatch_by_hour"] = [disp[h] for h in range(24)]
    st["gaps"] = gaps
    st["first"] = F(obs[0]["t"]); st["last"] = F(obs[-1]["t"])
    st["latest"] = {k: obs[-1][k] for k in ("bikes", "free", "cap", "eyb", "status")} | {"t": F(obs[-1]["t"])}
    # 走勢：每 5 分鐘最後值
    series = {}
    for o in obs:
        b = o["t"].replace(minute=o["t"].minute//5*5, second=0)
        series[b] = o["bikes"]
    st["series"] = [[F(k), v] for k, v in sorted(series.items())]
    summary["stations"].append(st)

all_events.sort(key=lambda e: e["t"])
json.dump(summary, open(OUT / "summary.json", "w"), ensure_ascii=False, separators=(",", ":"))
json.dump(all_events, open(OUT / "events.json", "w"), ensure_ascii=False, separators=(",", ":"))
hdr = ["來源時間", "站號", "站名", "總車位", "可借車數", "其中電輔車", "可還空位", "停用車位", "營運狀態"]
for day, rr in daily_csv.items():
    with open(OUT / "records" / f"{day}.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f); w.writerow(hdr); w.writerows(sorted(rr))
json.dump(sorted(daily_csv), open(OUT / "records" / "index.json", "w"))
print("完成", summary["generated"], "事件", len(all_events))
