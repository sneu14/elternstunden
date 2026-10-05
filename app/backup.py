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


def _skip_row(table, row):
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
