#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
set -e
case "$1" in
  web)
    flask --app wsgi init-db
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
