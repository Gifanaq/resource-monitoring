set -eu
mkdir -p notes/results
run=$(date -u +%Y%m%dT%H%M%SZ)
log=notes/results/$run
mkdir "$log"
change() {
  curl -fsS -X POST "http://127.0.0.1:18012/scenario/$1"
  date -u "+%FT%TZ $1" | tee -a "$log/timeline"
}
phase() {
  date -u "+%FT%TZ $1" | tee -a "$log/timeline"
  RATE=$2 DURATION=$3 docker compose --env-file demo/.env -p tpumon-lab -f docker-compose.demo.yml run --rm -T load run --quiet /scripts/load.js > "$log/$1.txt"
  grep 'http_req_duration\|http_req_failed\|http_reqs ' "$log/$1.txt"
}
change resume
change large
phase baseline 5 320s
change small
phase pressure 20 330s
change large
phase recovery 20 390s
change pause
phase stale 5 450s
change resume
phase fresh 5 330s
