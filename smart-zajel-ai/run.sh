#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"
[ -f .env ] || cp .env.example .env
[ -x .venv/bin/python ] || "${ZAJEL_PYTHON:-python3}" -m venv .venv
.venv/bin/python -m pip --disable-pip-version-check install -r requirements.txt
exec .venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8000
