"""Render start command: python run_production.py (one instance, mounted disk)."""

import os
from pathlib import Path


def validate():
    os.umask(0o077)
    if len(os.environ.get("ASTRA_ADMIN_SECRET", "")) < 32:
        raise SystemExit("Set a random ASTRA_ADMIN_SECRET of at least 32 characters.")
    if not os.environ.get("SUPABASE_SERVICE_ROLE_KEY"):
        raise SystemExit("Missing server-only SUPABASE_SERVICE_ROLE_KEY.")
    path = Path(os.environ.get("ASTRA_FLEET_DB", ""))
    if not path.is_absolute() or not path.parent.is_dir() or not os.access(path.parent, os.W_OK):
        raise SystemExit(
            "Mount persistent storage and set ASTRA_FLEET_DB to an absolute writable file path."
        )
    if not os.environ.get("ASTRA_ALLOW_NEW_FLEET") == "1" and not path.is_file():
        raise SystemExit(
            "No existing fleet DB on disk. Restore the volume or explicitly initialize with ASTRA_ALLOW_NEW_FLEET=1."
        )
    if bool(os.environ.get("ASTRA_OTA_PUBLIC_KEY")) != bool(os.environ.get("ASTRA_OTA_DIR")):
        raise SystemExit("Configure both OTA settings or neither.")
    if os.environ.get("ASTRA_OTA_DIR"):
        if (
            not Path(os.environ["ASTRA_OTA_DIR"]).is_dir()
            or len(bytes.fromhex(os.environ["ASTRA_OTA_PUBLIC_KEY"])) != 32
        ):
            raise SystemExit("Check the OTA directory and public key.")
    os.environ["ASTRA_MANAGED_ONLY"] = "1"


if __name__ == "__main__":
    validate()
    import astra_backend as backend

    with backend.FLEET.connect() as db:
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise SystemExit("Fleet database integrity check failed.")
    backend.run_server(int(os.environ.get("PORT", 8000)))
