# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Datensicherung: Export und Wiederherstellung aller Daten als JSON."""
import io
import json
from datetime import date

import pytest

from app.models import (AdminUser, Asset, Family, FixedAssignment, FixedTask, KitaYear, RateEvent, Setting, Tag, Task,
                        WorkEntry, db, utcnow)
from conftest import ADMIN_PW, flashes


def seed(app):
    with app.app_context():
        t = Tag(name="Garten", color="#43a047")
        f = db.session.get(Family, 1)
        f.tags.append(t)
        f.entry_date = date(2025, 9, 1)
        db.session.add(WorkEntry(family_id=1, work_date=date.today(), hours=2.5, description="Hecke", status="approved"))
        db.session.add(KitaYear(kita_id=1, start_year=2026, hourly_rate=12.5))
        ft = FixedTask(title="Hausmeister", hours_per_month=2, active=True)
        db.session.add(ft)
        db.session.flush()
        db.session.add(FixedAssignment(fixed_task_id=ft.id, family_id=1, start_month=date(2026, 9, 1)))
        db.session.add(Task(title="Sandkasten", tags=[t]))
        db.session.add(Asset(key="logo", mimetype="image/png", data=b"\x89PNG\r\n\x00\xff"))
        db.session.add(Asset(key="import-xyz", mimetype="text/csv", data=b"a;b"))  # unfertiger Import: nicht sichern
        db.session.add(RateEvent(key="x", ts=utcnow()))                              # kurzlebig: nicht sichern
        db.session.merge(Setting(key="THRESHOLD_GREEN", value="3"))
        db.session.commit()


def export(admin):
    r = admin.post("/admin/sicherung.json", data={"password": ADMIN_PW})
    assert r.status_code == 200 and "attachment" in r.headers["Content-Disposition"]
    return json.loads(r.data)


def upload(admin, data, confirm="WIEDERHERSTELLEN"):
    raw = data if isinstance(data, bytes) else json.dumps(data).encode()
    return admin.post("/admin/sicherung/import", data={"confirm": confirm, "password": ADMIN_PW,
                                                       "file": (io.BytesIO(raw), "s.json")},
                      content_type="multipart/form-data", follow_redirects=True)


def strip(d):
    return {k: v for k, v in d.items() if k != "created_at"}


def test_export_contains_all_data(app, admin):
    seed(app)
    d = export(admin)
    assert d["format"] == "elternstunden-backup" and d["version"] == 1
    t = d["tables"]
    assert {r["name"] for r in t["family"]} == {"Müller", "Schmidt"}
    assert t["work_entry"][0]["hours"] == "2.50" and t["work_entry"][0]["work_date"] == date.today().isoformat()
    assert t["family_tag"] == [{"family_id": 1, "tag_id": t["tag"][0]["id"]}]
    assert [a["key"] for a in t["asset"]] == ["logo"]               # unfertige CSV-Importe nicht gesichert
    assert "rate_event" not in t
    assert t["admin_user"][0]["password_hash"] and t["family"][0]["token"]


def test_roundtrip_restores_everything(app, admin):
    seed(app)
    before = export(admin)
    # Bestand verändern: Familie löschen, neue anlegen, Einstellung ändern
    with app.app_context():
        db.session.delete(db.session.get(Family, 2))
        db.session.add(Family(name="Neu", kita_id=1))
        db.session.merge(Setting(key="THRESHOLD_GREEN", value="9"))
        db.session.commit()
    r = upload(admin, before)
    assert any("Datensicherung eingespielt: 2 Familien, 1 Einträge" in f for f in flashes(r))
    after = export(admin)
    assert strip(after) == strip(before)
    with app.app_context():
        assert db.session.get(Asset, "logo").data == b"\x89PNG\r\n\x00\xff"
        assert Family.query.filter_by(name="Neu").count() == 0
        # neue Datensätze bekommen weiterhin freie IDs
        f = Family(name="Danach", kita_id=1)
        db.session.add(f)
        db.session.commit()
        assert f.id > max(r["id"] for r in before["tables"]["family"])


def test_confirm_word_required(app, admin):
    d = export(admin)
    r = upload(admin, d, confirm="ja")
    assert any("WIEDERHERSTELLEN" in f for f in flashes(r))


def test_invalid_files_change_nothing(app, admin):
    seed(app)
    before = export(admin)
    assert any("keine gültige Sicherung" in f for f in flashes(upload(admin, b"kein json")))
    assert any("keine Elternstunden-Datensicherung" in f for f in flashes(upload(admin, {"a": 1})))
    newer = dict(before, version=99)
    assert any("neueren Programmversion" in f for f in flashes(upload(admin, newer)))
    no_admin = json.loads(json.dumps(before))
    no_admin["tables"]["admin_user"] = []
    assert any("keinen Admin-Benutzer" in f for f in flashes(upload(admin, no_admin)))
    bad = json.loads(json.dumps(before))
    bad["tables"]["work_entry"][0]["work_date"] = "31.02.2026"
    assert any("Tabelle work_entry, Zeile 1, Spalte work_date" in f for f in flashes(upload(admin, bad)))
    assert strip(export(admin)) == strip(before)                     # alles unverändert


def test_older_backup_without_new_column(app, admin):
    """Ältere Sicherung ohne eine später hinzugekommene Spalte: Standardwert bzw. leer."""
    before = export(admin)
    old = json.loads(json.dumps(before))
    for row in old["tables"]["kita"]:
        row.pop("entry_days_back")
    for row in old["tables"].get("task", []):
        row.pop("visible_from", None)
    old["tables"].pop("fixed_task", None)                            # Tabelle gab es damals noch nicht
    r = upload(admin, old)
    assert any("Datensicherung eingespielt" in f for f in flashes(r))


def test_large_backup_above_general_upload_limit(app, admin):
    d = export(admin)
    d["padding"] = "x" * (3 * 1024 * 1024)                          # > 2 MB (allgemeines Upload-Limit)
    r = upload(admin, d)
    assert r.status_code == 200 and any("Datensicherung eingespielt" in f for f in flashes(r))


def test_backup_requires_full_admin(app):
    c = app.test_client()
    assert c.post("/admin/sicherung.json").status_code in (302, 401, 403)
    assert c.post("/admin/sicherung/import").status_code in (302, 400, 401, 403)
    assert c.post("/admin/sicherung/jetzt").status_code in (302, 401, 403)


@pytest.mark.parametrize("role, tags", [("tasks", False), ("tasks", True)])
def test_backup_forbidden_for_restricted_roles(app, role, tags, tmp_path):
    """Benutzer der Rolle "Tätigkeiten" (auch mit Gruppen) kommen an keine Sicherung – auch mit richtigem Passwort."""
    app.config["BACKUP_DIR"] = str(tmp_path)
    with app.app_context():
        u = AdminUser(username="helfer")
        u.set_password("helfer-passwort")
        u.role = role
        if tags:
            u.tags = [Tag(name="Igel", color="#336699")]
        db.session.add(u)
        db.session.commit()
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = "10.6.6.6"
    c.post("/admin/login", data={"username": "helfer", "password": "helfer-passwort"})
    assert c.post("/admin/sicherung.json", data={"password": "helfer-passwort"}).status_code == 403
    assert c.post("/admin/sicherung/jetzt").status_code == 403
    assert c.post("/admin/sicherung/import", data={"confirm": "WIEDERHERSTELLEN", "password": "helfer-passwort"}
                  ).status_code == 403
    assert c.get("/admin/einstellungen").status_code == 403
    assert list(tmp_path.iterdir()) == []


def test_backup_needs_own_password(app, admin):
    assert admin.get("/admin/sicherung.json").status_code == 405           # kein Download per Link
    r = admin.post("/admin/sicherung.json", data={"password": "falsch"}, follow_redirects=True)
    assert r.mimetype == "text/html" and any("Passwort falsch" in f for f in flashes(r))
    upload_pw = admin.post("/admin/sicherung/import", data={"confirm": "WIEDERHERSTELLEN", "password": "falsch",
                                                                "file": (io.BytesIO(b"{}"), "s.json")},
                               content_type="multipart/form-data", follow_redirects=True)
    assert any("Passwort falsch" in f for f in flashes(upload_pw))
    # nach 5 Fehlversuchen gesperrt – auch mit richtigem Passwort
    for _ in range(4):
        admin.post("/admin/sicherung.json", data={"password": "falsch"})
    r = admin.post("/admin/sicherung.json", data={"password": ADMIN_PW}, follow_redirects=True)
    assert r.mimetype == "text/html" and any("Zu viele falsche Passwörter" in f for f in flashes(r))


def test_logo_with_foreign_type_is_not_served(app):
    """Ein über die Sicherung eingeschleustes "Logo" mit HTML-Inhalt darf nicht als Seite ausgeliefert werden."""
    with app.app_context():
        db.session.merge(Asset(key="logo", data=b"<script>alert(1)</script>", mimetype="text/html"))
        db.session.commit()
    assert app.test_client().get("/logo").status_code == 404
    with app.app_context():
        a = db.session.get(Asset, "logo")
        a.data, a.mimetype = b"\x89PNG\r\n\x1a\n", "image/png"
        db.session.commit()
    r = app.test_client().get("/logo")
    assert r.status_code == 200 and "sandbox" in r.headers["Content-Security-Policy"]


def test_smtp_password_not_in_backup_and_kept_on_restore(app, admin):
    with app.app_context():
        db.session.merge(Setting(key="CFG_SMTP_PASSWORD", value="geheim-smtp"))
        db.session.merge(Setting(key="CFG_SMTP_USER", value="kita"))
        db.session.commit()
    d = export(admin)
    keys = {r["key"] for r in d["tables"]["setting"]}
    assert "CFG_SMTP_USER" in keys and "CFG_SMTP_PASSWORD" not in keys
    assert "geheim-smtp" not in json.dumps(d)
    # ältere Sicherung mit Passwort: wird nicht übernommen, das Passwort dieses Servers bleibt
    d["tables"]["setting"].append({"key": "CFG_SMTP_PASSWORD", "value": "aus-der-sicherung"})
    r = upload(admin, d)
    assert any("Datensicherung eingespielt" in f for f in flashes(r))
    with app.app_context():
        assert db.session.get(Setting, "CFG_SMTP_PASSWORD").value == "geheim-smtp"
        assert db.session.get(Setting, "CFG_SMTP_USER").value == "kita"
