#!/bin/bash
# 每 10 分鐘：整理資料 → commit → push，直到紀錄結束後 20 分鐘。
cd "$(dirname "$0")"
END=$(date -d "2027-01-24 09:20" +%s); START=$(date -d "2026-12-24 09:00" +%s)
N=$(( (END-START)/600 ))
while [ "$(date +%s)" -lt "$END" ]; do
  K=$(( ($(date +%s)-START)/600 ))
  python3 analyze.py || echo "analyze 失敗"
  git add docs
  if ! git diff --cached --quiet; then
    git commit -q -m "資料更新 $(date '+%m-%d %H:%M')"
    git pull -q --rebase && git push -q || echo "$(date) push 失敗，下輪再試"
  fi
  echo "第 $K/$N 批  $(date '+%F %T')"
  sleep 600
done
python3 analyze.py; git add docs; git commit -q -m "最終資料" && git push -q
echo "推送結束"
