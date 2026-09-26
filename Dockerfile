# SPDX-License-Identifier: GPL-2.0-only
# Copyright (C) 2026 Sebastian Neu
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Europe/Berlin
WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
# Chart.js lokal ausliefern (kein CDN -> keine Datenweitergabe an Dritte)
ADD https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js app/static/chart.umd.min.js

RUN useradd --system --home /srv app && chmod 644 app/static/chart.umd.min.js && chown -R app /srv
USER app

EXPOSE 8000
ENTRYPOINT ["/srv/entrypoint.sh"]
CMD ["web"]
