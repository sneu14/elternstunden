# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Info-Dashboard: Zugang per Link, gleiche Inhalte wie der Aushang, keine Familiendaten."""
import re
from datetime import date

from app.models import Tag, Task, WorkEntry, db
from app.settings import dashboard_config
from conftest import flashes


def activate(admin):
    admin.post("/admin/einstellungen", data={"action": "board_new"})
    h = admin.get("/admin/einstellungen").data.decode()
    return re.search(r'href="(/anzeige/[A-Za-z0-9_-]+)"', h).group(1)


def anon(app, ip="10.9.0.1"):
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = ip
    return c


def test_inactive_by_default(app, admin):
    with app.app_context():
        assert dashboard_config()["token"] is None
    assert "Nicht aktiv" in admin.get("/admin/einstellungen").data.decode()
    assert anon(app).get("/anzeige/" + "A" * 43).status_code == 404


def test_link_shows_same_content_as_poster(app, admin):
    with app.app_context():
        db.session.add_all([WorkEntry(family_id=1, work_date=date.today(), hours=3, description="x", status="approved"),
                            Task(title="Sandkasten auffüllen", estimated_hours=2, tags=[Tag(name="Garten", color="#43a047")])])
        db.session.commit()
    url = activate(admin)
    r = anon(app).get(url)
    h = r.data.decode()
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    assert 'data-region="kpis"' not in h  # keine Kennzahl-Kacheln im Info-Dashboard
    for s in ["Elternstunden · Sonnenschein", "Fortschritt zum Jahresziel",
              "Stand der Familien", "Es ist noch 1 Tätigkeit frei", "Sandkasten auffüllen", ">Garten</span>",
              "<svg", "keine Angaben zu einzelnen Familien", 'id="cum"']:
        assert s in h, s
    assert "Müller" not in h and "Schmidt" not in h and "m@x.de" not in h
    assert anon(app).head(url).status_code == 200  # für die zyklische Aktualisierung


def test_reset_and_deactivate(app, admin):
    old = activate(admin)
    r = admin.post("/admin/einstellungen", data={"action": "board_new"}, follow_redirects=True)
    assert any("bisherige Link ist ab sofort ungültig" in f for f in flashes(r))
    new = re.search(r'href="(/anzeige/[A-Za-z0-9_-]+)"', r.data.decode()).group(1)
    assert new != old
    assert anon(app).get(old).status_code == 404 and anon(app).get(new).status_code == 200
    admin.post("/admin/einstellungen", data={"action": "board_off"})
    assert anon(app).get(new).status_code == 404


def test_options_note_and_tasks_toggle(app, admin):
    with app.app_context():
        db.session.add(Task(title="Laternen basteln"))
        db.session.commit()
    url = activate(admin)
    admin.post("/admin/einstellungen", data={"action": "board_save", "board_note": "Gartenaktion Samstag",
                                             "board_tasks": ["0"]})  # Häkchen aus
    h = anon(app).get(url).data.decode()
    assert "Gartenaktion Samstag" in h and "Laternen basteln" not in h
    admin.post("/admin/einstellungen", data={"action": "board_save", "board_note": "", "board_tasks": ["0", "1"]})
    assert "Laternen basteln" in anon(app).get(url).data.decode()


def test_invalid_links_rate_limited(app, admin):
    url = activate(admin)
    c = anon(app, "10.9.9.9")
    for i in range(20):
        c.get(f"/anzeige/{'B' * 40}{i:03d}")
    assert c.get(url).status_code == 429  # auch der richtige Link, bis die Sperre abläuft
    assert anon(app, "10.9.9.8").get(url).status_code == 200


def test_task_worker_cannot_manage_board(app, admin):
    from app.models import AdminUser
    with app.app_context():
        u = AdminUser(username="helfer")
        u.set_password("helfer-passwort")
        u.role = "tasks"
        db.session.add(u)
        db.session.commit()
    w = anon(app, "10.1.1.1")
    w.post("/admin/login", data={"username": "helfer", "password": "helfer-passwort"})
    assert w.post("/admin/einstellungen", data={"action": "board_new"}).status_code == 403


def test_dashboard_link_in_overview(admin):
    assert "Info-Dashboard" in admin.get("/admin/").data.decode()


def test_open_tasks_endpoint(app, admin):
    with app.app_context():
        db.session.add_all([Task(title="Offen A", estimated_hours=2), Task(title="Offen B"),
                            Task(title="Vergeben", status="booked", family_id=1)])
        db.session.commit()
        ids = sorted(t.id for t in Task.query.filter_by(status="open"))
    url = activate(admin)
    r = anon(app).get(url + "/offen")
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    assert sorted(r.json["open"]) == ids and r.json["free_text"] == "Es sind noch 2 Tätigkeiten frei"
    assert "Müller" not in r.data.decode()
    assert 'data-id="' in anon(app).get(url).data.decode()
    # ungültiger Link -> 404 (Dashboard lädt dann neu und zeigt "Link ungültig")
    assert anon(app).get("/anzeige/" + "C" * 43 + "/offen").status_code == 404
    # Tätigkeiten ausgeblendet -> keine IDs
    admin.post("/admin/einstellungen", data={"action": "board_save", "board_note": "", "board_tasks": ["0"]})
    # die Liste bleibt (für die Tätigkeiten-Anzeige), das Info-Dashboard blendet die Tätigkeiten aber aus
    assert anon(app).get(url + "/offen").json["open"] == ids
    assert "data-disabled" in anon(app, "10.9.0.3").get(url).data.decode()


def test_task_cards_show_group_tags_without_stripe(app, admin):
    with app.app_context():
        db.session.add(Task(title="Zwei Gruppen", tags=[Tag(name="A", color="#43a047"), Tag(name="B", color="#1e88e5")]))
        db.session.add(Task(title="Ohne Gruppe"))
        db.session.commit()
    base = activate(admin)
    for url in (base, base + "/taetigkeiten"):
        h = anon(app, "10.9.0.4" if url == base else "10.9.0.5").get(url).data.decode()
        assert "board-stripe" not in h and "has-stripe" not in h      # kein senkrechter Farbbalken mehr
        assert 'style="background:#43a047;color:' in h and ">A</span>" in h and ">B</span>" in h  # Gruppen-Tags


def test_board_and_poster_explain_task_qr_codes(app, admin):
    import io
    import pypdf
    with app.app_context():
        db.session.add(Task(title="Sandkasten"))
        db.session.commit()
    h = anon(app).get(activate(admin)).data.decode()
    assert "funktionieren nur, wenn Sie auf Ihrem Handy vorher <b>einmal Ihren persönlichen" in h
    assert "Elternstunden-App unter „Tätigkeiten“" in h
    pdf = admin.get("/admin/aushang.pdf").data
    text = "\n".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(pdf)).pages)
    assert "vorher einmal Ihren persönlichen" in text and "direkt in der App unter „Tätigkeiten“" in text


def test_board_refreshes_in_place(app, admin):
    """Dashboard lädt nicht mehr komplett neu, sondern tauscht Inhalte aus; Verbindungsfehler werden angezeigt."""
    import json
    with app.app_context():
        db.session.add(Task(title="Sandkasten"))
        db.session.commit()
    h = anon(app).get(activate(admin)).data.decode()
    for region in ("stand", "status", "progress", "families"):
        assert f'data-region="{region}"' in h, region
    data = json.loads(re.search(r'<script type="application/json" id="board-data">(.*?)</script>', h, re.S).group(1))
    assert data["families"] is True and "soll_cum" in data["series"]
    assert 'id="offline"' in h and "Verbindung unterbrochen" in h
    assert 'http-equiv="refresh"' not in h and "method: 'HEAD'" not in h   # kein komplettes Neuladen mehr
    assert 'id="tasks"' in h


def test_board_and_poster_without_carry(app, admin):
    import io

    import pypdf

    from app.calc import close_year, families_for_year, period_for
    from app.models import Kita
    from app.poster import kita_summary
    with app.app_context():
        k = db.session.get(Kita, 1)
        y = period_for(k).year
        db.session.add(WorkEntry(family_id=1, work_date=date(y - 1, 10, 5), hours=30, description="Vorjahr", status="approved"))
        db.session.add(WorkEntry(family_id=1, work_date=date.today(), hours=2, description="heute", status="approved"))
        db.session.commit()
        close_year(k, y - 1, "test")  # 6 h Übertrag
        gross = sum(s.yearly_target for s in families_for_year(y))
        d = kita_summary(k)
        assert d["total"] == 2 and d["carry"] == 6              # geleistet ohne Übertrag
        assert abs(d["soll"] - (gross - 6)) < 0.05              # Jahresziel abzüglich Übertrag
        assert d["series"]["carry_total"] == 0 and max(v for v in d["series"]["ist_cum"] if v is not None) == 2
        assert abs(d["series"]["soll_cum"][-1] - (gross - 6)) < 0.05
    url = activate(admin)
    h = anon(app).get(url).data.decode()
    assert "inkl. Übertrag" not in h and "Übertrag aus dem Vorjahr" not in h  # keine Kacheln im Dashboard
    pdf = admin.get("/admin/aushang.pdf").data
    text = " ".join(" ".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(pdf)).pages).split())
    assert "Übertrag aus dem Vorjahr" in text and "Jahresziel (abzgl. Übertrag)" in text and "inkl. Übertrag" not in text


def test_board_reloads_after_update(app, admin):
    """Die Seite trägt eine Versionskennung; das Skript lädt neu, wenn sie sich ändert."""
    import json

    import app.board as board_mod
    url = activate(admin)
    h = anon(app).get(url).data.decode()
    data = json.loads(re.search(r'id="board-data">(.*?)</script>', h).group(1))
    assert data["v"] == board_mod.page_version() and len(data["v"]) == 12
    assert "nd.v !== DATA.v" in h
    board_mod._VERSION = "neue-version"
    try:
        h2 = anon(app, "10.9.0.2").get(url).data.decode()
        assert json.loads(re.search(r'id="board-data">(.*?)</script>', h2).group(1))["v"] == "neue-version"
    finally:
        board_mod._VERSION = None


def test_board_numbers_without_decimals(app, admin):
    from app.calc import compute_status
    from app.models import Family
    with app.app_context():
        soll = compute_status(db.session.get(Family, 1)).target_to_date
        db.session.add(WorkEntry(family_id=1, work_date=date.today(), hours=round(soll + 2.4, 2),
                                 description="x", status="approved"))
        db.session.commit()
    url = activate(admin)
    h = anon(app, "10.9.0.7").get(url).data.decode()
    status = h[h.index('data-region="status"'):h.index('data-region="progress"')]
    texts = re.sub(r"<[^>]+>", " ", status) + " " + re.search(r'class="board-ahead"[^>]*>([^<]*)<', h).group(1)
    assert not re.search(r"\d,\d", texts), texts               # keine Nachkommastellen
    assert "1 Familie hat schon zusammen 2 h mehr geleistet" in h


def test_whole_number_format():
    from app.poster import _headline, fmt_whole
    assert [fmt_whole(v) for v in (0.4, 0.5, 1.49, 2.5, 1234.6)] == ["0", "1", "1", "3", "1.235"]
    assert _headline({"soll_bisher": 10, "total": 10.4, "diff": 0.4}, fmt_whole) == "Wir sind genau im Soll!"
    assert _headline({"soll_bisher": 10, "total": 8.4, "diff": -1.6}, fmt_whole) == "Wir sind 2 h hinter unserem Soll."


def test_note_as_ticker_below_title(app, admin):
    url = activate(admin)
    h = anon(app, "10.9.0.6").get(url).data.decode()
    assert 'id="ticker"' in h and re.search(r'id="ticker"[^>]*hidden', h)          # ohne Text ausgeblendet
    admin.post("/admin/einstellungen", data={"action": "board_save", "board_note": "Gartenaktion\nSamstag 10 Uhr",
                                             "board_tasks": ["0", "1"]})
    for path, ip in ((url, "10.9.0.7"), (url + "/taetigkeiten", "10.9.0.8")):
        h = anon(app, ip).get(path).data.decode()
        ticker = h[h.index('id="ticker"'):h.index('id="offline"')]
        assert "hidden" not in ticker.split(">", 1)[0] and "Gartenaktion   ·   Samstag 10 Uhr" in ticker
        assert h.index('class="board-head"') < h.index('id="ticker"') < h.index('id="offline"')  # unter der Titelzeile
        assert "ticker.js" in h and "board-note" not in h
