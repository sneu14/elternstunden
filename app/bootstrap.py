# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Erzeugt beim ersten Start die Geheimnisse (Container "init").

Ablage im Volume /secrets:
  secret_key      – Schlüssel für Sessions/CSRF
  db_password     – Passwort der PostgreSQL-Datenbank (auch vom db-Container gelesen)
  admin_password  – Passwort des ersten Admin-Kontos

Ist der entsprechende Wert in .env gesetzt (SECRET_KEY, POSTGRES_PASSWORD, ADMIN_PASSWORD),
wird dieser übernommen – bestehende Installationen laufen so unverändert weiter.
Vorhandene Dateien werden nie überschrieben, außer ein Wert kommt explizit aus .env.
"""
import os
import secrets
import sys
from pathlib import Path

SECRETS_DIR = Path(os.environ.get("SECRETS_DIR", "/secrets"))

# Datei -> (Umgebungsvariable, Dateirechte)
FILES = {
    "secret_key": ("SECRET_KEY", 0o600),
    "admin_password": ("ADMIN_PASSWORD", 0o600),
    # der postgres-Container liest die Datei als eigener Benutzer -> lesbar
    "db_password": ("POSTGRES_PASSWORD", 0o644),
}
PLACEHOLDERS = {"", "bitte-aendern"}


def main():
    SECRETS_DIR.mkdir(parents=True, exist_ok=True)
    created = []
    for name, (env, mode) in FILES.items():
        path = SECRETS_DIR / name
        from_env = os.environ.get(env, "")
        if from_env not in PLACEHOLDERS:
            if not path.exists() or path.read_text() != from_env:
                path.write_text(from_env)
                print(f"{name}: aus .env übernommen")
        elif not path.exists():
            path.write_text(secrets.token_urlsafe(24 if name == "admin_password" else 48))
            created.append(name)
            print(f"{name}: neu erzeugt")
        os.chmod(path, mode)

    if "admin_password" in created:
        user = os.environ.get("ADMIN_USERNAME", "admin")
        pw = (SECRETS_DIR / "admin_password").read_text()
        print("\n" + "=" * 60)
        print("  Erstes Admin-Konto")
        print(f"  Benutzer: {user}")
        print(f"  Passwort: {pw}")
        print("  Bitte nach der ersten Anmeldung unter 'Admins' ändern.")
        print("  Später erneut anzeigen:  docker compose run --rm init cat /secrets/admin_password")
        print("=" * 60 + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
