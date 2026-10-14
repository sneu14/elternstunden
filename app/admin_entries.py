# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Übersicht aller eingetragenen Stunden mit Filtern und CSV-Export."""
import csv
import io
from datetime import date

from flask import Response, g, render_template, request
from sqlalchemy import func, or_

from .admin import (_csv_text, _current_year, _tag_filter, _year_filter, bp, login_required, reviewer_required,
                    scope_entries)
from .calc import period_for
from .models import Family, Tag, WorkEntry, db, the_kita
from .utils import family_key, to_local

PER_PAGE = 100
SOURCES = {"family": "Eltern-App", "admin": "Kita", "auto": "feste Tätigkeit", "import": "Import"}


def scope_families(q):
    ids = g.admin.review_tag_ids
    return q if ids is None else q.filter(Family.tags.any(Tag.id.in_(ids or [-1])))


def _filtered():
    """Abfrage mit den Filtern aus der URL: (query, Zeitraum, Filterwerte für das Template)."""
    k = the_kita()
    year, years = _year_filter()
    period = period_for(k, start_year=year) if year else period_for(k)
    tag_id, tag, tags = _tag_filter()
    status = request.args.get("status")
    status = status if status in WorkEntry.STATUS_LABELS else None
    source = request.args.get("herkunft")
    source = source if source in SOURCES else None
    fid = request.args.get("familie", type=int)
    text = (request.args.get("q") or "").strip()[:100]

    q = scope_entries(WorkEntry.query.join(Family)
                      .filter(WorkEntry.work_date >= period.start, WorkEntry.work_date < period.end))
    if tag_id:
        q = q.filter(Family.tags.any(Tag.id == tag_id))
    if status:
        q = q.filter(WorkEntry.status == status)
    if source:
        q = q.filter(WorkEntry.source == source)
    if fid:
        q = q.filter(WorkEntry.family_id == fid)
    if text:
        q = q.filter(or_(WorkEntry.description.contains(text, autoescape=True),
                         WorkEntry.person.contains(text, autoescape=True)))
    filters = {"year": year, "years": years, "tag": tag, "tags": tags, "status": status, "source": source,
               "fid": fid, "q": text}
    return q, period, filters


def _sums(q):
    """Anzahl und Stunden je Status für die gefilterten Einträge."""
    rows = (q.with_entities(WorkEntry.status, func.count(WorkEntry.id), func.coalesce(func.sum(WorkEntry.hours), 0))
            .group_by(WorkEntry.status).all())
    out = {s: {"n": 0, "h": 0.0} for s in WorkEntry.STATUS_LABELS}
    for s, n, h in rows:
        out[s] = {"n": n, "h": float(h)}
    return out


@bp.get("/stunden")
@reviewer_required
def entries():
    q, period, f = _filtered()
    sums = _sums(q)
    total = sum(v["n"] for v in sums.values())
    pages = max(1, -(-total // PER_PAGE))
    page = min(max(1, request.args.get("seite", 1, type=int)), pages)
    items = (q.order_by(WorkEntry.work_date.desc(), WorkEntry.id.desc())
             .offset((page - 1) * PER_PAGE).limit(PER_PAGE).all())
    families = sorted(scope_families(Family.query).all(), key=family_key)
    return render_template("admin/entries.html", items=items, sums=sums, total=total, page=page, pages=pages,
                           period=period, families=families, sources=SOURCES, cur_year=_current_year(),
                           status_labels=WorkEntry.STATUS_LABELS,
                           export_args={k: v for k, v in request.args.items() if k != "seite"}, **f)


@bp.get("/stunden/export.csv")
@login_required  # nur volle Administration
def entries_csv():
    q, period, f = _filtered()
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Datum", "Familie", "Gruppen", "Stunden", "Tätigkeit", "Wer", "Status", "Herkunft",
                "Eingetragen am", "Geprüft am", "Geprüft von", "Grund der Ablehnung"])
    stamp = lambda v: to_local(v).strftime("%d.%m.%Y %H:%M") if v else ""  # noqa: E731
    for e in q.order_by(WorkEntry.work_date, WorkEntry.id).all():
        w.writerow([e.work_date.strftime("%d.%m.%Y"), _csv_text(e.family.name),
                    _csv_text(", ".join(t.name for t in e.family.tags)), f"{float(e.hours):.2f}".replace(".", ","),
                    _csv_text(e.description), _csv_text(e.person), e.status_label, SOURCES.get(e.source, e.source),
                    stamp(e.created_at), stamp(e.reviewed_at), _csv_text(e.reviewed_by), _csv_text(e.review_note)])
    name = f"elternstunden_stunden_{period.year}-{(period.year + 1) % 100:02d}_{date.today()}.csv"
    return Response("﻿" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={name}"})
