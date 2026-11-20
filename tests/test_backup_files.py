# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Automatische Sicherung ins Dateisystem (nächtlich per Scheduler, manuell per Knopf)."""
import gzip
import io
import json
import os
import stat
import time

import pytest

from app.backup import FILE_PREFIX, last_backup, list_backups, write_backup
from app.models import Family, Setting, db
from conftest import ADMIN_PW, flashes
from test_schedule import FakeSched, scheduler_mod  # noqa: F401 – Fixture


@pytest.fixture
def bdir(app, tmp_path):
    app.config["BACKUP_DIR"] = str(tmp_path)
    return tmp_path


def test_write_backup_file(app, bdir):
    with app.app_context():
        path, size, removed = write_backup()
    assert os.path.dirname(path) == str(bdir) and os.path.basename(path).startswith(FILE_PREFIX)
    assert path.endswith(".json.gz") and size == os.path.getsize(path) and removed == 0
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600              # enthält Passwort-Hashes und Zugangscodes
    data = json.loads(gzip.decompress(open(path, "rb").read()))
    assert data["format"] == "elternstunden-backup" and len(data["tables"]["family"]) == 2
    assert not [f for f in os.listdir(bdir) if f.endswith(".tmp")]
    with app.app_context():
        info = last_backup()
        assert info["ok"] and info["file"] == os.path.basename(path)
        ok, files, n = list_backups()
        assert ok and n == 1 and files[0][0] == os.path.basename(path)


def test_old_backups_are_pruned(app, bdir):
    old = bdir / f"{FILE_PREFIX}2020-01-01_023000.json.gz"
    old.write_bytes(b"x")
    os.utime(old, (time.time() - 20 * 86400,) * 2)
    other = bdir / "eigene-datei.json.gz"                              # fremde Dateien bleiben unangetastet
    other.write_bytes(b"x")
    os.utime(other, (time.time() - 20 * 86400,) * 2)
    with app.app_context():
        _p, _s, removed = write_backup(keep_days=14)
    assert removed == 1 and not old.exists() and other.exists()


def test_missing_directory_is_reported(app, tmp_path):
    app.config["BACKUP_DIR"] = str(tmp_path / "fehlt")
    with app.app_context():
        with pytest.raises(OSError):
            write_backup()
        info = last_backup()
        assert not info["ok"] and "existiert nicht" in info["error"]


def test_backup_now_button_and_status(app, admin, bdir):
    r = admin.post("/admin/sicherung/jetzt", follow_redirects=True)
    assert any("Sicherung geschrieben" in f for f in flashes(r))
    h = admin.get("/admin/einstellungen").data.decode()
    assert "Automatische Sicherung" in h and "Letzte Sicherung" in h and "1 Datei" in h and "30 2 * * *" in h
    app.config["BACKUP_DIR"] = str(bdir / "fehlt")
    r = admin.post("/admin/sicherung/jetzt", follow_redirects=True)
    assert any("Sicherung fehlgeschlagen" in f for f in flashes(r))
    assert "nicht vorhanden oder nicht lesbar" in admin.get("/admin/einstellungen").data.decode()


def test_written_backup_can_be_restored(app, admin, bdir):
    with app.app_context():
        path, _s, _r = write_backup()
        Family.query.filter_by(name="Schmidt").delete()
        db.session.commit()
    r = admin.post("/admin/sicherung/import", data={"confirm": "WIEDERHERSTELLEN", "password": ADMIN_PW,
                                                    "file": (io.BytesIO(open(path, "rb").read()), "s.json.gz")},
                   content_type="multipart/form-data", follow_redirects=True)
    assert any("Datensicherung eingespielt: 2 Familien" in f for f in flashes(r))


def test_gzip_bomb_rejected(app, admin):
    bomb = gzip.compress(b"{" + b" " * (app.config["BACKUP_MAX_BYTES"] + 10))
    r = admin.post("/admin/sicherung/import", data={"confirm": "WIEDERHERSTELLEN", "password": ADMIN_PW, "file": (io.BytesIO(bomb), "b.json.gz")},
                   content_type="multipart/form-data", follow_redirects=True)
    assert any("zu groß" in f for f in flashes(r))


def test_schedule_backup_on_off(app, admin):
    base = {"action": "schedule", "mail_cron": "0 7 1 * *", "fixed_cron": "5 0 * * *"}
    admin.post("/admin/einstellungen", data={**base, "backup_cron": "aus"})
    with app.app_context():
        assert db.session.get(Setting, "SCHEDULE_BACKUP_CRON").value == "aus"
    assert "abgeschaltet" in admin.get("/admin/einstellungen").data.decode()
    admin.post("/admin/einstellungen", data={**base, "backup_cron": "0 3 * * *"})
    with app.app_context():
        assert db.session.get(Setting, "SCHEDULE_BACKUP_CRON").value == "0 3 * * *"
    r = admin.post("/admin/einstellungen", data={**base, "backup_cron": "kaputt"}, follow_redirects=True)
    assert any("Automatische Sicherung: ungültiger Cron-Ausdruck" in f for f in flashes(r))


def test_scheduler_removes_backup_job_when_off(app, scheduler_mod):  # noqa: F811
    sm = scheduler_mod
    sched = FakeSched()
    cur = sm.apply_schedule(sched, {})
    assert "backup" in sched.jobs
    with app.app_context():
        db.session.merge(Setting(key="SCHEDULE_BACKUP_CRON", value="aus"))
        db.session.commit()
    cur = sm.apply_schedule(sched, cur)
    assert cur["backup"] == "aus" and "backup" not in sched.jobs


def test_backup_now_is_rate_limited(app, admin, bdir):
    for _ in range(10):
        admin.post("/admin/sicherung/jetzt")
    r = admin.post("/admin/sicherung/jetzt", follow_redirects=True)
    assert any("höchstens 10 Sicherungen pro Stunde" in f for f in flashes(r))
