# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Datensicherung im Admin: alle Daten als JSON herunterladen und wieder einspielen."""
import json
from datetime import date

from flask import Response, current_app, flash, g, redirect, request, url_for

from .admin import bp, login_required
from .backup import export_data, import_data, read_backup_file, write_backup

CONFIRM_WORD = "WIEDERHERSTELLEN"


@bp.get("/sicherung.json")
@login_required
def backup_export():
    data = export_data()
    n = sum(len(rows) for rows in data["tables"].values())
    current_app.logger.info("Datensicherung exportiert von %s (%s Zeilen)", g.admin.username, n)
    return Response(json.dumps(data, ensure_ascii=False, indent=1), mimetype="application/json",
                    headers={"Content-Disposition": f"attachment; filename=elternstunden-sicherung-{date.today()}.json",
                             "Cache-Control": "no-store"})


@bp.post("/sicherung/import")
@login_required
def backup_import():
    back = url_for("admin.settings") + "#sicherung"
    if (request.form.get("confirm") or "").strip() != CONFIRM_WORD:
        flash(f"Zum Einspielen bitte „{CONFIRM_WORD}“ eintippen – alle vorhandenen Daten werden ersetzt.", "error")
        return redirect(back)
    upload = request.files.get("file")
    if not upload or not upload.filename:
        flash("Bitte eine Sicherungsdatei (.json) auswählen.", "error")
        return redirect(back)
    try:
        data = read_backup_file(upload.read(), current_app.config["BACKUP_MAX_BYTES"])
    except (UnicodeDecodeError, json.JSONDecodeError, OSError, EOFError):
        flash("Die Datei ist keine gültige Sicherung (.json oder .json.gz).", "error")
        return redirect(back)
    except ValueError as e:
        flash(str(e), "error")
        return redirect(back)
    user = g.admin.username
    try:
        counts = import_data(data)
    except ValueError as e:
        flash(f"Nichts geändert: {e}", "error")
        return redirect(back)
    except Exception as e:  # noqa: BLE001 – Datenbankfehler: Transaktion ist zurückgerollt
        current_app.logger.exception("Datensicherung einspielen fehlgeschlagen")
        flash(f"Nichts geändert – die Sicherung konnte nicht eingespielt werden ({type(e).__name__}).", "error")
        return redirect(back)
    current_app.logger.info("Datensicherung eingespielt von %s: %s", user, counts)
    flash(f"Datensicherung eingespielt: {counts.get('family', 0)} Familien, {counts.get('work_entry', 0)} Einträge, "
          f"{counts.get('admin_user', 0)} Benutzer. Falls Sie abgemeldet werden: bitte mit den Zugangsdaten aus der "
          "Sicherung anmelden.", "ok")
    return redirect(back)


@bp.post("/sicherung/jetzt")
@login_required
def backup_now():
    """Automatische Sicherung sofort auslösen (z.B. zum Prüfen des Sicherungsverzeichnisses)."""
    back = url_for("admin.settings") + "#sicherung"
    try:
        path, size, removed = write_backup()
    except OSError as e:
        current_app.logger.error("Sicherung ins Dateisystem fehlgeschlagen: %s", e)
        flash(f"Sicherung fehlgeschlagen: {e}", "error")
        return redirect(back)
    current_app.logger.info("Sicherung %s geschrieben von %s (%s Bytes)", path, g.admin.username, size)
    flash(f"Sicherung geschrieben: {path} ({size / 1024:.0f} KB)" +
          (f", {removed} alte Datei{'en' if removed != 1 else ''} gelöscht." if removed else "."), "ok")
    return redirect(back)
