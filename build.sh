#!/usr/bin/env bash
# Render build command: ./build.sh
# Runs on every deploy. All steps are safe to repeat (seed_demo is idempotent).
set -o errexit

pip install -r requirements.txt
python manage.py collectstatic --noinput
python manage.py migrate --noinput
python manage.py seed_demo
