# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Europe/Berlin
WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
# Chart.js lokal ausliefern (kein CDN -> keine Datenweitergabe an Dritte). Geladen wird die unveränderte Datei
# aus dem npm-Paket; die Prüfsumme bricht den Build ab, falls der Download manipuliert oder beschädigt ist.
ARG CHARTJS_VERSION=4.4.7
ARG CHARTJS_SHA256=2812cb8825fdc57469eb2f7bb055e9429244e599920511ee477e828499b632cb
RUN python -c "import hashlib, sys, urllib.request; \
url = 'https://cdn.jsdelivr.net/npm/chart.js@${CHARTJS_VERSION}/dist/chart.umd.js'; \
data = urllib.request.urlopen(url, timeout=60).read(); \
digest = hashlib.sha256(data).hexdigest(); \
digest == '${CHARTJS_SHA256}' or sys.exit('Chart.js: Pruefsumme stimmt nicht (' + digest + ')'); \
open('app/static/chart.umd.min.js', 'wb').write(data)"

# /secrets und /backups gehören "app" -> ein neues Docker-Volume übernimmt diese Rechte (init-Container bzw.
# nächtliche Sicherung können schreiben)
RUN useradd --system --home /srv app && chmod 644 app/static/chart.umd.min.js && chown -R app /srv \
    && mkdir -p /secrets && chown app /secrets && chmod 755 /secrets \
    && mkdir -p /backups && chown app /backups && chmod 700 /backups
USER app

EXPOSE 8000
ENTRYPOINT ["/srv/entrypoint.sh"]
CMD ["web"]
