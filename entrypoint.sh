#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
set -e
case "$1" in
  web)
    # DEMO_DATA=1: Beispieldaten laden, solange noch keine Familien vorhanden sind (zum Ausprobieren)
    if [ "${DEMO_DATA:-0}" = "1" ]; then
      flask --app wsgi init-db --demo
    else
      flask --app wsgi init-db
    fi
    exec gunicorn wsgi:app --config /srv/gunicorn.conf.py
    ;;
  scheduler)
    exec python -m app.scheduler
    ;;
  init-secrets)
    exec python -m app.bootstrap
    ;;
  *)
    exec "$@"
    ;;
esac
