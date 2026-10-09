# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Fotos für die Diashow der Tätigkeiten-Anzeige.

Jedes Foto wird beim Hochladen richtig gedreht (EXIF-Ausrichtung), auf höchstens 1920 px verkleinert und
als JPEG neu gespeichert – dabei entfallen alle Metadaten (Aufnahmeort/GPS, Kamera, Datum).
"""
import io

from PIL import Image, ImageOps, UnidentifiedImageError

from .models import Slide, db

MAX_SIDE = 1920
MAX_UPLOAD_BYTES = 15 * 1024 * 1024   # je Datei (Handyfotos)
MAX_SLIDES = 60
MAX_PIXELS = 60_000_000               # Schutz vor "Dekompressionsbomben"


class SlideError(ValueError):
    pass


def process_image(raw):
    """Bilddaten prüfen, drehen, verkleinern, Metadaten entfernen. Gibt (jpeg_bytes, breite, höhe) zurück."""
    if len(raw) > MAX_UPLOAD_BYTES:
        raise SlideError(f"größer als {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")
    try:
        img = Image.open(io.BytesIO(raw))
        if img.width * img.height > MAX_PIXELS:
            raise SlideError("zu viele Bildpunkte")
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise SlideError("kein unterstütztes Bild (JPEG, PNG, WebP oder GIF)") from None
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        bg = Image.new("RGB", img.size, (255, 255, 255))
        bg.paste(img, mask=img.split()[-1])
        img = bg
    elif img.mode != "RGB":
        img = img.convert("RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=85, optimize=True, progressive=True)  # ohne exif=…: keine Metadaten
    return out.getvalue(), img.width, img.height


def add_slides(files):
    """Hochgeladene Dateien als Fotos speichern. Gibt (Anzahl gespeichert, [Fehlermeldungen]) zurück."""
    errors, added = [], 0
    count = Slide.query.count()
    pos = (db.session.query(db.func.max(Slide.position)).scalar() or 0)
    for f in files:
        if not f or not f.filename:
            continue
        if count + added >= MAX_SLIDES:
            errors.append(f"{f.filename}: höchstens {MAX_SLIDES} Fotos möglich")
            continue
        try:
            data, w, h = process_image(f.read(MAX_UPLOAD_BYTES + 1))
        except SlideError as e:
            errors.append(f"{f.filename}: {e}")
            continue
        pos += 1
        db.session.add(Slide(data=data, width=w, height=h, position=pos))
        added += 1
    db.session.commit()
    return added, errors


def slide_list():
    return Slide.query.order_by(Slide.position, Slide.id).all()
