# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Datensicherung: alle Daten als JSON exportieren und wieder einspielen.

Export und Import lesen den Aufbau direkt aus dem Datenmodell (db.metadata) – neue Tabellen und Spalten
sind damit automatisch enthalten. Der Import ersetzt den gesamten Datenbestand in einer Transaktion:
schlägt etwas fehl, bleibt alles unverändert. Kurzlebige Daten (Rate-Limit-Zähler, unfertige CSV-Importe)
werden nicht gesichert.
"""
import base64
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import Boolean, Date, DateTime, Integer, LargeBinary, Numeric, select, text

from .models import db, utcnow

FORMAT = "elternstunden-backup"
VERSION = 1
SKIP_TABLES = {"rate_event"}
# Einstellungen, die nicht in die Sicherung gehören: das SMTP-Passwort steht im Klartext in der Datenbank.
# Beim Einspielen bleibt der auf diesem Server gespeicherte Wert erhalten.
SECRET_SETTINGS = {"CFG_SMTP_PASSWORD"}


def _skip_row(table, row):
    if table.name == "setting" and row.get("key") in SECRET_SETTINGS:
        return True
    return table.name == "asset" and str(row.get("key", "")).startswith("import-")


def _tables():
    return [t for t in db.metadata.sorted_tables if t.name not in SKIP_TABLES]


def _dump(value):
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return base64.b64encode(bytes(value)).decode("ascii")
    if isinstance(value, float):
        return value
    return str(value)


def export_data():
    """Alle Tabellen als JSON-taugliches dict."""
    tables = {}
    for t in _tables():
        rows = []
        for row in db.session.execute(select(t)).mappings():
            rec = {c.name: _dump(row[c.name]) for c in t.columns}
            if not _skip_row(t, rec):
                rows.append(rec)
        tables[t.name] = rows
    return {"format": FORMAT, "version": VERSION, "created_at": utcnow().isoformat(), "tables": tables}


def _load(column, value):
    """Wert aus der Sicherung in den Spaltentyp umwandeln."""
    if value is None:
        return None
    typ = column.type
    if isinstance(typ, DateTime):
        return datetime.fromisoformat(value)
    if isinstance(typ, Date):
        return date.fromisoformat(value)
    if isinstance(typ, Numeric):
        return Decimal(str(value))
    if isinstance(typ, LargeBinary):
        return base64.b64decode(value)
    if isinstance(typ, Boolean):
        if not isinstance(value, bool):
            raise ValueError("kein Wahrheitswert")
        return value
    if isinstance(typ, Integer):
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("keine ganze Zahl")
        return value
    return str(value)


def _missing(column):
    """Wert für eine Spalte, die in der Sicherung fehlt (ältere Sicherung): Standardwert oder NULL."""
    d = column.default
    if d is not None:
        return d.arg(None) if d.is_callable else d.arg
    if column.nullable:
        return None
    raise ValueError("fehlt in der Sicherung")


def _prepare(data):
    """Sicherung prüfen und alle Zeilen umwandeln, bevor etwas gelöscht wird."""
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError("Das ist keine Elternstunden-Datensicherung.")
    if not isinstance(data.get("version"), int) or data["version"] > VERSION:
        raise ValueError("Die Sicherung stammt aus einer neueren Programmversion und kann hier nicht eingespielt werden.")
    src = data.get("tables")
    if not isinstance(src, dict):
        raise ValueError("Die Sicherung enthält keine Tabellen.")
    prepared = []
    for t in _tables():
        rows = src.get(t.name, [])
        if not isinstance(rows, list):
            raise ValueError(f"Tabelle {t.name}: ungültiges Format.")
        out = []
        for i, rec in enumerate(rows, start=1):
            if not isinstance(rec, dict):
                raise ValueError(f"Tabelle {t.name}, Zeile {i}: ungültiges Format.")
            values = {}
            for c in t.columns:
                try:
                    values[c.name] = _load(c, rec[c.name]) if c.name in rec else _missing(c)
                except (ValueError, TypeError, InvalidOperation) as e:
                    raise ValueError(f"Tabelle {t.name}, Zeile {i}, Spalte {c.name}: {e}") from None
            out.append(values)
        prepared.append((t, out))
    counts = {t.name: len(rows) for t, rows in prepared}
    if not counts.get("kita"):
        raise ValueError("Die Sicherung enthält keine Kita.")
    if not counts.get("admin_user"):
        raise ValueError("Die Sicherung enthält keinen Admin-Benutzer – danach wäre keine Anmeldung mehr möglich.")
    return prepared, counts


def import_data(data):
    """Ersetzt alle Daten durch den Inhalt der Sicherung. Gibt die Anzahl der Zeilen je Tabelle zurück."""
    prepared, counts = _prepare(data)
    setting = db.metadata.tables["setting"]
    kept = {k: v for k, v in db.session.execute(select(setting.c.key, setting.c.value)
                                                .where(setting.c.key.in_(SECRET_SETTINGS)))}
    for t, rows in prepared:  # ältere Sicherungen enthalten das Passwort noch: nicht übernehmen
        if t.name == "setting":
            rows[:] = [r for r in rows if r["key"] not in SECRET_SETTINGS]
            rows.extend({"key": k, "value": v} for k, v in kept.items())
    try:
        for t in reversed(db.metadata.sorted_tables):  # erst abhängige Tabellen leeren
            db.session.execute(t.delete())
        for t, rows in prepared:
            if rows:
                db.session.execute(t.insert(), rows)
        if db.engine.dialect.name == "postgresql":
            _reset_sequences()
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    db.session.expire_all()
    return counts


def _reset_sequences():
    """PostgreSQL: Zähler der id-Spalten hinter die eingespielten Werte setzen."""
    for t in _tables():
        if "id" in t.c and isinstance(t.c.id.type, Integer) and t.c.id.primary_key:
            db.session.execute(text(
                f"SELECT setval(pg_get_serial_sequence('{t.name}', 'id'), "
                f"COALESCE((SELECT MAX(id) FROM {t.name}), 1), (SELECT MAX(id) FROM {t.name}) IS NOT NULL)"))


# ---------------------------------------------------------------- automatische Sicherung ins Dateisystem

FILE_PREFIX = "elternstunden-sicherung-"
FILE_SUFFIX = ".json.gz"
LAST_KEY = "BACKUP_LAST"


def backup_dir():
    from flask import current_app
    return current_app.config["BACKUP_DIR"]


def write_backup(directory=None, keep_days=None, now=None):
    """Sicherung als komprimierte JSON-Datei schreiben und alte Dateien löschen.

    Die Datei ist nur für den Eigentümer lesbar (0600) und wird erst nach vollständigem Schreiben unter ihrem
    endgültigen Namen sichtbar. Gibt (Pfad, Größe in Bytes, Anzahl gelöschter alter Dateien) zurück; OSError,
    falls das Verzeichnis fehlt oder nicht beschreibbar ist. Ergebnis bzw. Fehler wird für die Anzeige gespeichert.
    """
    import gzip
    import json
    import os

    from .settings import runtime
    from .utils import now_local
    directory = directory or backup_dir()
    keep_days = keep_days if keep_days is not None else runtime("BACKUP_KEEP_DAYS")
    now = now or now_local()
    try:
        if not os.path.isdir(directory):
            raise OSError(f"Sicherungsverzeichnis {directory} existiert nicht")
        name = f"{FILE_PREFIX}{now.strftime('%Y-%m-%d_%H%M%S')}{FILE_SUFFIX}"
        path = os.path.join(directory, name)
        tmp = os.path.join(directory, f".{name}.tmp")
        data = json.dumps(export_data(), ensure_ascii=False).encode("utf-8")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "wb") as fh, gzip.GzipFile(filename=name[:-3], mode="wb", fileobj=fh, mtime=0) as gz:
                gz.write(data)
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
        size = os.path.getsize(path)
        removed = prune_backups(directory, keep_days, now)
    except OSError as e:
        _remember({"ok": False, "at": utcnow().isoformat(), "error": str(e)})
        raise
    _remember({"ok": True, "at": utcnow().isoformat(), "file": name, "size": size, "removed": removed})
    return path, size, removed


def prune_backups(directory, keep_days, now=None):
    """Sicherungsdateien löschen, die älter als keep_days sind (nur Dateien mit dem eigenen Namensschema)."""
    import os
    import time
    cutoff = time.time() - keep_days * 86400
    removed = 0
    for entry in os.scandir(directory):
        if entry.is_file() and entry.name.startswith(FILE_PREFIX) and entry.name.endswith(FILE_SUFFIX) \
                and entry.stat().st_mtime < cutoff:
            os.remove(entry.path)
            removed += 1
    return removed


def list_backups(directory=None, limit=10):
    """Vorhandene Sicherungsdateien, neueste zuerst: (verfügbar?, [(name, größe, zeitpunkt)], anzahl gesamt)."""
    import os
    directory = directory or backup_dir()
    try:
        files = [e for e in os.scandir(directory)
                 if e.is_file() and e.name.startswith(FILE_PREFIX) and e.name.endswith(FILE_SUFFIX)]
    except OSError:
        return False, [], 0
    files.sort(key=lambda e: e.stat().st_mtime, reverse=True)
    rows = [(e.name, e.stat().st_size, datetime.fromtimestamp(e.stat().st_mtime)) for e in files[:limit]]
    return True, rows, len(files)


def last_backup():
    """Ergebnis der letzten automatischen bzw. manuell ausgelösten Sicherung (dict) oder None."""
    import json

    from .models import Setting
    row = db.session.get(Setting, LAST_KEY)
    try:
        return json.loads(row.value) if row and row.value else None
    except ValueError:
        return None


def _remember(info):
    import json

    from .models import Setting
    try:
        db.session.rollback()
        db.session.merge(Setting(key=LAST_KEY, value=json.dumps(info)))
        db.session.commit()
    except Exception:  # noqa: BLE001 – Protokoll ist nur Anzeige, die Sicherung selbst ist wichtiger
        db.session.rollback()


def read_backup_file(raw, max_bytes):
    """Hochgeladene Sicherung (.json oder .json.gz) lesen; entpackt höchstens max_bytes (Schutz vor gzip-Bomben)."""
    import gzip
    import io
    import json
    if raw[:2] == b"\x1f\x8b":
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz:
            raw = gz.read(max_bytes + 1)
        if len(raw) > max_bytes:
            raise ValueError("Die entpackte Sicherung ist zu groß.")
    return json.loads(raw.decode("utf-8-sig"))
