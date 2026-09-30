# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""CSV-Import von Stunden.

Format je Zeile (Spaltenreihenfolge fest, Kopfzeile optional):
    Familienname ; Datum (TT.MM.JJJJ) ; Stunden ; Tätigkeitsbeschreibung

Trennzeichen (; , Tab) und Kodierung (UTF-8 oder Windows-1252, wie von Excel gespeichert)
werden automatisch erkannt.
"""
import csv
import io
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from .models import Family, WorkEntry, db, utcnow
from .utils import FormError, check_work_date, parse_hours

MAX_BYTES = 1024 * 1024
MAX_ROWS = 5000
DATE_FORMATS = ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d")


@dataclass
class ImportRow:
    line: int
    raw: list
    name: str = ""
    family: Family = None
    work_date: object = None
    hours: Decimal = None
    description: str = ""
    error: str = None
    duplicate: str = None  # Grund, warum die Zeile übersprungen wird

    @property
    def ok(self):
        return not self.error and not self.duplicate


@dataclass
class ImportResult:
    rows: list = field(default_factory=list)
    delimiter: str = ";"
    encoding: str = "utf-8"
    header_skipped: bool = False
    fatal: str = None

    @property
    def valid(self):
        return [r for r in self.rows if r.ok]

    @property
    def errors(self):
        return [r for r in self.rows if r.error]

    @property
    def duplicates(self):
        return [r for r in self.rows if r.duplicate and not r.error]

    @property
    def delimiter_label(self):
        return {";": "Semikolon", ",": "Komma", "\t": "Tabulator"}.get(self.delimiter, self.delimiter)


def decode(data):
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc), ("UTF-8" if enc == "utf-8-sig" else "Windows-1252")
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1"), "ISO-8859-1"


def sniff_delimiter(text):
    sample = "\n".join(text.splitlines()[:20])
    try:
        return csv.Sniffer().sniff(sample, delimiters=";,\t").delimiter
    except csv.Error:
        counts = {d: sample.count(d) for d in ";\t,"}
        return max(counts, key=counts.get) if any(counts.values()) else ";"


def parse_work_date(value):
    value = (value or "").strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            pass
    return None


def _split_fields(fields, delimiter):
    """Auf 4 Werte bringen. Bei Komma als Trennzeichen werden unquotierte Dezimalzahlen ("2,5")
    und Kommas in der Beschreibung wieder zusammengesetzt."""
    if len(fields) >= 5 and delimiter == "," and fields[2].strip().isdigit() and fields[3].strip().isdigit():
        fields = fields[:2] + [f"{fields[2].strip()},{fields[3].strip()}"] + fields[4:]
    if len(fields) > 4:
        # Originaltext der Beschreibung inkl. Leerzeichen nach dem Trennzeichen erhalten
        fields = fields[:3] + [delimiter.join(fields[3:])]
    return [f.strip() for f in fields]


def _family_index(kita_id):
    q = Family.query
    if kita_id:
        q = q.filter(Family.kita_id == kita_id)
    index = {}
    for f in q.all():
        index.setdefault(f.name.strip().lower(), []).append(f)
    return index


def parse_csv(data, kita_id=None):
    res = ImportResult()
    if len(data) > MAX_BYTES:
        res.fatal = "Die Datei ist zu groß (max. 1 MB)."
        return res
    text, res.encoding = decode(data)
    if not text.strip():
        res.fatal = "Die Datei ist leer."
        return res
    res.delimiter = sniff_delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=res.delimiter)
    families = _family_index(kita_id)

    for line, fields in enumerate(reader, start=1):
        if not any(f.strip() for f in fields):
            continue  # Leerzeile
        if len(res.rows) >= MAX_ROWS:
            res.fatal = f"Zu viele Zeilen – höchstens {MAX_ROWS} pro Import."
            break
        fields = _split_fields(fields, res.delimiter)
        # Kopfzeile: erste Zeile, deren Datumsspalte kein Datum ist
        if not res.rows and not res.header_skipped and (len(fields) < 2 or not parse_work_date(fields[1])):
            res.header_skipped = True
            continue
        row = ImportRow(line=line, raw=fields)
        res.rows.append(row)
        if len(fields) < 4:
            row.error = f"Zu wenige Spalten ({len(fields)} statt 4)."
            continue
        row.name, date_s, hours_s, row.description = fields[0], fields[1], fields[2], fields[3][:500]

        matches = families.get(row.name.lower(), [])
        active = [f for f in matches if f.active]
        if len(active) == 1 or (len(matches) == 1 and not active):
            row.family = active[0] if active else matches[0]
        elif not matches:
            row.error = f"Familie „{row.name}“ nicht gefunden."
        else:
            row.error = f"Familienname „{row.name}“ ist mehrdeutig ({len(matches)} Treffer) – bitte oben eine Kita wählen."

        row.work_date = parse_work_date(date_s)
        if not row.work_date:
            row.error = row.error or f"Ungültiges Datum „{date_s}“ (erwartet TT.MM.JJJJ)."
        else:
            try:
                check_work_date(row.work_date, allow_future_days=31)
            except FormError as e:
                row.error = row.error or f"{e} ({date_s})"
        try:
            row.hours = parse_hours(hours_s, max_value=24)
        except FormError as e:
            row.error = row.error or f"{e} („{hours_s}“)"
        if not row.description:
            row.error = row.error or "Tätigkeitsbeschreibung fehlt."

    _mark_duplicates(res)
    return res


def _key(family_id, work_date, hours, description):
    return family_id, work_date, Decimal(hours).quantize(Decimal("0.01")), " ".join(description.lower().split())


def _mark_duplicates(res):
    """Zeilen überspringen, die es bereits gibt (gleiche Familie, Datum, Stunden, Beschreibung)."""
    candidates = [r for r in res.rows if not r.error]
    if not candidates:
        return
    fids = {r.family.id for r in candidates}
    dates = {r.work_date for r in candidates}
    existing = {
        _key(e.family_id, e.work_date, e.hours, e.description)
        for e in WorkEntry.query.filter(WorkEntry.family_id.in_(fids), WorkEntry.work_date.in_(dates),
                                        WorkEntry.status != WorkEntry.REJECTED)
    }
    seen = {}
    for r in candidates:
        k = _key(r.family.id, r.work_date, r.hours, r.description)
        if k in existing:
            r.duplicate = "bereits vorhanden"
        elif k in seen:
            r.duplicate = f"doppelt in der Datei (wie Zeile {seen[k]})"
        else:
            seen[k] = r.line


def import_rows(res, admin_name, approve=True):
    """Speichert alle gültigen Zeilen. Rückgabe: Anzahl importierter Einträge."""
    now = utcnow()
    n = 0
    for r in res.valid:
        e = WorkEntry(family_id=r.family.id, work_date=r.work_date, hours=r.hours, description=r.description,
                      source="import", status=WorkEntry.APPROVED if approve else WorkEntry.PENDING)
        if approve:
            e.reviewed_at, e.reviewed_by = now, admin_name
        db.session.add(e)
        n += 1
    db.session.commit()
    return n

