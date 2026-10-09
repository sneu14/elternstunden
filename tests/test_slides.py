# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Tätigkeiten-Anzeige mit Diashow und Fotos hochladen."""
import io
import json
import re

from PIL import Image

from app.models import Slide, Task, db
from conftest import flashes


def jpeg_with_metadata(w=3000, h=2000, orientation=6):
    """Handyfoto: quer gespeichert, EXIF-Ausrichtung "90° drehen", mit GPS-Koordinaten und Kameramodell."""
    img = Image.new("RGB", (w, h), (200, 30, 30))
    exif = Image.Exif()
    exif[0x0112] = orientation               # Orientation
    exif[0x0110] = "Testkamera"              # Model
    exif[0x8825] = {1: "N", 2: (52.0, 31.0, 12.0), 3: "E", 4: (13.0, 24.0, 18.0)}  # GPSInfo
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif, quality=90)
    return buf.getvalue()


def activate(admin):
    admin.post("/admin/einstellungen", data={"action": "board_new"})
    h = admin.get("/admin/einstellungen").data.decode()
    return re.search(r'href="(/anzeige/[A-Za-z0-9_-]+)"', h).group(1)


def anon(app, ip="10.9.1.1"):
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = ip
    return c


def upload(admin, *files):
    return admin.post("/admin/fotos", data={"photos": [(io.BytesIO(d), n) for d, n in files]},
                      content_type="multipart/form-data", follow_redirects=True)


def test_upload_resizes_rotates_and_strips_metadata(app, admin):
    raw = jpeg_with_metadata()
    assert b"Testkamera" in raw
    r = upload(admin, (raw, "handy.jpg"))
    assert any("1 Foto hochgeladen" in f for f in flashes(r))
    with app.app_context():
        s = Slide.query.one()
        img = Image.open(io.BytesIO(s.data))
        assert img.format == "JPEG" and max(img.size) == 1920
        assert img.size == (1280, 1920)                    # gedreht: Hochformat
        assert (s.width, s.height) == img.size
        assert not img.getexif() and b"Testkamera" not in s.data and b"GPS" not in s.data


def test_invalid_and_too_many(app, admin, monkeypatch):
    r = upload(admin, (b"kein bild", "text.jpg"), (jpeg_with_metadata(400, 300), "ok.jpg"))
    msgs = flashes(r)
    assert any("1 Foto hochgeladen" in f for f in msgs) and any("text.jpg: kein unterstütztes Bild" in f for f in msgs)
    import app.slides as slides
    monkeypatch.setattr(slides, "MAX_SLIDES", 1)
    r = upload(admin, (jpeg_with_metadata(400, 300), "zu-viel.jpg"))
    assert any("höchstens 1 Fotos" in f for f in flashes(r))


def test_admin_list_move_delete(app, admin):
    upload(admin, (jpeg_with_metadata(400, 300), "a.jpg"), (jpeg_with_metadata(300, 400, 1), "b.jpg"))
    with app.app_context():
        a, b = [s.id for s in Slide.query.order_by(Slide.position)]
    h = admin.get("/admin/einstellungen").data.decode()
    assert 'id="fotos"' in h and f"/admin/fotos/{a}.jpg" in h and "Einwilligung" in h
    assert admin.get(f"/admin/fotos/{a}.jpg").mimetype == "image/jpeg"
    admin.post(f"/admin/fotos/{b}/verschieben", data={"dir": "hoch"})
    with app.app_context():
        assert [s.id for s in Slide.query.order_by(Slide.position)] == [b, a]
    admin.post(f"/admin/fotos/{a}/loeschen")
    with app.app_context():
        assert [s.id for s in Slide.query.all()] == [b]


def test_tasks_page_with_slides(app, admin):
    with app.app_context():
        db.session.add(Task(title="Laternen basteln", estimated_hours=2))
        db.session.commit()
    upload(admin, (jpeg_with_metadata(400, 300), "a.jpg"))
    base = activate(admin)
    h = admin.get("/admin/einstellungen").data.decode()
    assert f"{base}/taetigkeiten" in h                         # zweiter Link im Admin
    r = anon(app).get(base + "/taetigkeiten")
    assert r.status_code == 200
    page = r.data.decode()
    assert "Laternen basteln" in page and "<svg" in page and "Es ist noch 1 Tätigkeit frei" in page
    data = json.loads(re.search(r'id="board-data">(.*?)</script>', page).group(1))
    assert len(data["slides"]) == 1 and data["slides"][0].startswith(base + "/foto/")
    img = anon(app).get(data["slides"][0])
    assert img.status_code == 200 and img.mimetype == "image/jpeg"
    # Diashow-Intervall einstellbar
    admin.post("/admin/einstellungen", data={"action": "board_save", "board_note": "", "board_tasks": ["0", "1"],
                                             "slide_seconds": "7"})
    assert "const SLIDE_MS = 7 * 1000" in anon(app, "10.9.1.2").get(base + "/taetigkeiten").data.decode()


def test_tasks_page_and_photos_need_valid_link(app, admin):
    upload(admin, (jpeg_with_metadata(400, 300), "a.jpg"))
    with app.app_context():
        sid = Slide.query.one().id
    c = anon(app, "10.9.1.3")
    assert c.get("/anzeige/" + "x" * 30 + "/taetigkeiten").status_code == 404
    assert c.get("/anzeige/" + "x" * 30 + f"/foto/{sid}.jpg").status_code == 404
    base = activate(admin)
    admin.post("/admin/einstellungen", data={"action": "board_off"})       # deaktiviert -> beide Seiten gesperrt
    assert c.get(base + "/taetigkeiten").status_code == 404
    assert anon(app, "10.9.1.4").get("/admin/fotos/1.jpg").status_code in (302, 401, 403)
