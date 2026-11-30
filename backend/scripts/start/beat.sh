#!/bin/bash
set -e

scripts/start/install_extensions.sh

rm -f './celerybeat.pid'
exec uv run celery -A app.main:celery_app beat -l info
