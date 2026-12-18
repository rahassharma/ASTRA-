"""Private OTA objects in ASTRA's existing Supabase project. No client URLs."""

import json
import os

import requests

SUPABASE_PROJECT_URL = "https://bwempleyqjylhkcxjqfv.supabase.co"


def _request(method, path, data=None, limit=16384, missing_ok=False):
    key = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    headers = {"apikey": key, "Cache-Control": "no-store"}
    if not key.startswith("sb_secret_"):
        headers["Authorization"] = "Bearer " + key
    if data is not None:
        headers.update({"Content-Type": "application/octet-stream", "x-upsert": "false"})
    try:
        with requests.request(
            method,
            SUPABASE_PROJECT_URL + "/storage/v1/" + path,
            headers=headers,
            data=data,
            timeout=(4, 15),
            allow_redirects=False,
            stream=True,
        ) as response:
            if missing_ok and response.status_code == 404:
                return None
            body = bytearray()
            for chunk in response.iter_content(65536):
                if len(body) + len(chunk) > limit:
                    raise ValueError("Supabase Storage response exceeds the OTA size limit.")
                body.extend(chunk)
            # Some Storage deployments wrap a missing object in HTTP 400.
            if missing_ok and response.status_code == 400:
                try:
                    error = json.loads(body)
                except (ValueError, UnicodeError):
                    error = None
                if isinstance(error, dict) and (
                    str(error.get("statusCode")) == "404" or error.get("code") == "NoSuchKey"
                ):
                    return None
            if method == "POST" and response.status_code in (400, 409):
                # Storage versions differ on the duplicate-object status code.
                if response.status_code == 409 or b"Duplicate" in body or b"already exists" in body:
                    return None
            if not 200 <= response.status_code < 300:
                raise ValueError(
                    f"Supabase Storage HTTP {response.status_code}. Check the private OTA bucket, object and server permissions."
                )
            return bytes(body)
    except requests.RequestException:
        raise ValueError("Cannot reach Supabase Storage. Retry shortly.") from None


def private_bucket():
    bucket = os.environ["ASTRA_OTA_BUCKET"]
    try:
        info = json.loads(_request("GET", "bucket/" + bucket))
    except (json.JSONDecodeError, UnicodeError):
        raise ValueError("Cannot verify Supabase bucket privacy.") from None
    if not isinstance(info, dict) or info.get("public") is not False or info.get("id") != bucket:
        raise ValueError("OTA requires a private Supabase bucket. Do not enable public access.")
    return bucket


def publish(path, signature, image):
    # Single create-only object, so an interrupted upload cannot split the pair.
    return _request("POST", f"object/{private_bucket()}/{path}", signature + image) is not None


def read(path, max_image):
    body = _request("GET", f"object/authenticated/{private_bucket()}/{path}", limit=max_image + 64)
    return body[:64], body[64:]


def reserve_version(device, digest, target, release=None, image=None):
    """One immutable device + image to version binding even after Render disk loss."""
    bucket = private_bucket()
    # Do not bind a new digest to a version already occupied by other bytes.
    if release:
        stored = _request(
            "GET",
            f"object/authenticated/{bucket}/{release}",
            limit=8 * 1024 * 1024 + 64,
            missing_ok=True,
        )
        if stored is not None and stored[64:] != image:
            raise ValueError(
                "Upload verified, but this version already contains different firmware. Build a newer version."
            )
    path = f"{bucket}/digests/{device}/{digest}"
    value = target.encode("ascii")
    if _request("POST", "object/" + path, value) is None:
        existing = _request("GET", "object/authenticated/" + path, limit=32)
        if existing != value:
            raise ValueError(
                "Identical firmware is already bound to another version. Change ASTRA_FIRMWARE_VERSION, rebuild and sign again."
            )
