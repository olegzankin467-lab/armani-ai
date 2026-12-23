#!/usr/bin/env bash
# Деплой ARMANI AI: сначала регрессионные тесты, потом railway up, потом логи.
# Старые баги не должны возвращаться — при красном тесте деплой запрещён.
set -euo pipefail
cd "$(dirname "$0")"

echo "=== 1/3 Регрессионные тесты ==="
python3 tests_regressions.py

echo "=== 2/3 Деплой (railway up) ==="
export PATH="$PATH:/home/user/.railway/bin"
export RAILWAY_API_TOKEN="${RAILWAY_API_TOKEN:?экспортируй RAILWAY_API_TOKEN}"
railway up --service armani-ai

echo "=== 3/3 Проверка логов ==="
sleep 45
railway logs --service armani-ai 2>&1 | grep -E "Run polling|Traceback" | tail -3 || true
echo "Готово. Не забудь закоммитить: git add -A && git commit -m '…' && git push origin main"
