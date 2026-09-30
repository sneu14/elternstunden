# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Europe/Berlin
WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
# Chart.js lokal ausliefern (kein CDN -> keine Datenweitergabe an Dritte)
ADD https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js app/static/chart.umd.min.js

# /secrets gehört "app" -> ein neues Docker-Volume übernimmt diese Rechte, der init-Container kann schreiben
RUN useradd --system --home /srv app && chmod 644 app/static/chart.umd.min.js && chown -R app /srv \
    && mkdir -p /secrets && chown app /secrets && chmod 755 /secrets
USER app

EXPOSE 8000
ENTRYPOINT ["/srv/entrypoint.sh"]
CMD ["web"]
