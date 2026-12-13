"""Firebase HTTPS ingest. No Render dependency or client-supplied timestamps."""

import os
from firebase_admin import db, initialize_app
from firebase_functions import https_fn
from telemetry import accept

initialize_app()


@https_fn.on_request(region="asia-southeast1", max_instances=5, timeout_sec=15)
def astraPing(req: https_fn.Request) -> https_fn.Response:
    if req.method != "POST" or not req.is_json or not 0 < (req.content_length or 0) <= 4096:
        return https_fn.Response(status=400)
    try:
        root = db.reference("/fleet_v1", url=os.environ["ASTRA_FIREBASE_FLEET_URL"])
        accept(root, req.headers.get("X-Device-Token"), req.get_json(silent=True))
    except PermissionError:
        return https_fn.Response(status=403)
    except (ValueError, TypeError, OverflowError):
        return https_fn.Response(status=400)
    return https_fn.Response("{}", mimetype="application/json")
