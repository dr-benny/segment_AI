#!/usr/bin/env bash
# หาพอร์ตว่างให้ api/web อัตโนมัติ (ถ้า 8000/3000 ถูกใช้แล้วจะขยับหาพอร์ตถัดไปให้เอง)
# แล้วค่อยรัน docker compose up ด้วยพอร์ตที่ได้
set -euo pipefail
cd "$(dirname "$0")/.."

API_PORT=$(python3 scripts/find_free_port.py "${API_PORT:-8000}")
WEB_PORT=$(python3 scripts/find_free_port.py "${WEB_PORT:-3000}")

cat > .env.ports <<EOF
API_PORT=$API_PORT
WEB_PORT=$WEB_PORT
EOF

echo "==> Backend  will be at http://localhost:${API_PORT} (docs: /docs)"
echo "==> Frontend will be at http://localhost:${WEB_PORT}"
echo

docker compose --env-file .env.ports up --build "$@"
