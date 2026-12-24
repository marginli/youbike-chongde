# 台中 YouBike 崇德路三站借還紀錄

網頁：https://marginli.github.io/youbike-chongde/

- 崇德青島路口(東南側) 500608143、崇德公園 500608142、崇德北平路口(西南側) 500608144
- 期間：2026-12-24 09:00 – 2027-01-24 09:00
- `collect.py`：每 30 秒讀 YouBike 官方站點資料（https://apis.youbike.com.tw/json/station-yb2.json），存本機 `data/raw/`。
- `analyze.py`：推算借出、還入、調度、空站／滿站，輸出 `docs/data/`（含每日 CSV）。
- `push_loop.sh`：每 10 分鐘整理並推上 GitHub；網頁本身每分鐘由瀏覽器讀官方即時資料。
- 限制：官方只公開「每站現在有幾台車」，借出、還入是前後讀數相減推算的，同一分鐘一借一還會抵銷，所以是下限。
