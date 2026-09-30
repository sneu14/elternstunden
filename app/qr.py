# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
import qrcode
import qrcode.image.svg
from flask import current_app
from markupsafe import Markup


def login_url(family):
    return f"{current_app.config['PUBLIC_BASE_URL']}/app/login/{family.token}"


def qr_svg(data):
    img = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2,
                      error_correction=qrcode.constants.ERROR_CORRECT_M)
    return img.to_string(encoding="unicode")


def qr_inline(family):
    """SVG zum direkten Einbetten in HTML."""
    svg = qr_svg(login_url(family))
    if svg.startswith("<?xml"):
        svg = svg.split("?>", 1)[1]
    return Markup(svg)
