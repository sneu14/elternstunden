# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Fotos für die Diashow der Tätigkeiten-Anzeige verwalten (hochladen, ansehen, sortieren, löschen)."""
from flask import Response, current_app, flash, g, redirect, request, url_for

from .admin import bp, login_required
from .models import Slide, db
from .slides import add_slides, slide_list

BACK = "admin.settings"


def _back():
    return redirect(url_for(BACK) + "#fotos")


@bp.post("/fotos")
@login_required
def slides_upload():
    files = request.files.getlist("photos")
    if not any(f.filename for f in files):
        flash("Bitte mindestens ein Foto auswählen.", "error")
        return _back()
    added, errors = add_slides(files)
    if added:
        flash(f"{added} Foto{'s' if added != 1 else ''} hochgeladen (verkleinert, ohne Metadaten).", "ok")
        current_app.logger.info("Diashow: %s Fotos hochgeladen von %s", added, g.admin.username)
    for e in errors[:10]:
        flash(f"Nicht übernommen – {e}", "error")
    return _back()


@bp.get("/fotos/<int:sid>.jpg")
@login_required
def slide_image(sid):
    s = db.get_or_404(Slide, sid)
    return Response(s.data, mimetype="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@bp.post("/fotos/<int:sid>/loeschen")
@login_required
def slide_delete(sid):
    db.session.delete(db.get_or_404(Slide, sid))
    db.session.commit()
    flash("Foto gelöscht.", "ok")
    return _back()


@bp.post("/fotos/<int:sid>/verschieben")
@login_required
def slide_move(sid):
    """Reihenfolge ändern: ein Platz nach vorn ("hoch") oder hinten."""
    items = slide_list()
    idx = next((i for i, s in enumerate(items) if s.id == sid), None)
    if idx is None:
        return _back()
    j = idx - 1 if request.form.get("dir") == "hoch" else idx + 1
    if 0 <= j < len(items):
        items[idx], items[j] = items[j], items[idx]
        for pos, s in enumerate(items, start=1):
            s.position = pos
        db.session.commit()
    return _back()
