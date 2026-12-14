"""Offline release signing and server-side verification. No private keys on the server."""

import hashlib
import os
import re
from pathlib import Path


def version(value):
    match = re.fullmatch(r"(\d{1,5})\.(\d{1,5})\.(\d{1,5})(?:-[A-Za-z0-9.-]+)?", value or "")
    if not match:
        raise ValueError("Signed OTA needs a reported major.minor.patch version.")
    return tuple(map(int, match.groups()))


def release_path(root, device, model, target):
    version(target)
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", device):
        raise ValueError("Invalid device ID.")
    ext = {"UNO R4 WiFi": "ota", "ESP32": "bin"}[model]
    return Path(root) / device / f"{target}.{ext}"


def signed_message(device, model, target, digest):
    return f"ASTRA/1\n{device}\n{model}\n{target}\n{digest}\n".encode()


MAX_IMAGE = 8 * 1024 * 1024


def ota_ready():
    root = os.getenv("ASTRA_OTA_DIR")
    return bool(
        root
        and os.path.isdir(root)
        and os.access(root, os.W_OK)
        and re.fullmatch("[0-9a-fA-F]{64}", os.getenv("ASTRA_OTA_PUBLIC_KEY", ""))
    )


def verify_image(device, model, target, content, signature):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    if not 0 < len(content) <= MAX_IMAGE or len(signature) != 64:
        raise ValueError("Expected a firmware image up to 8 MiB and a 64-byte signature.")
    digest = hashlib.sha256(content).hexdigest()
    try:
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(os.environ["ASTRA_OTA_PUBLIC_KEY"]))
        key.verify(signature, signed_message(device, model, target, digest))
    except (InvalidSignature, ValueError) as exc:
        raise ValueError("Signature mismatch. Check device, model, version and image.") from exc
    return digest


def stage_release(device, model, target, content, signature):
    """Called inside a serialized fleet write transaction. Never replace an image."""
    import tempfile

    if not ota_ready():
        raise ValueError("Configure private OTA storage and a verification key on the server.")
    path = release_path(os.environ["ASTRA_OTA_DIR"], device, model, target)
    digest = verify_image(device, model, target, content, signature)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    if path.parent.is_symlink():
        raise ValueError("Invalid release directory.")
    if path.exists():
        if verified_release(device, model, target)[0] != digest:
            raise ValueError("Version already staged. Choose a new version.")
        return digest
    # Publish the image last; interrupted uploads never become downloadable.
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        image = Path(tmp) / "image"
        sig = Path(tmp) / "signature"
        for file, data in ((image, content), (sig, signature)):
            file.write_bytes(data)
            file.chmod(0o600)
        os.replace(sig, str(path) + ".sig")
        os.link(image, path)
    return digest


def verified_release(device, model, target):
    root = os.getenv("ASTRA_OTA_DIR")
    if not root or not os.getenv("ASTRA_OTA_PUBLIC_KEY"):
        raise ValueError("Signed release storage is not configured.")
    path = release_path(root, device, model, target)
    try:
        with path.open("rb") as src:
            content = src.read(MAX_IMAGE + 1)
        signature = Path(str(path) + ".sig").read_bytes()
        return verify_image(device, model, target, content, signature), content
    except (OSError, ValueError) as exc:
        raise ValueError(f"Missing or invalid signed release for {device}.") from exc


if __name__ == "__main__":
    import argparse
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    parser = argparse.ArgumentParser(
        description="Sign an already built, device-specific ASTRA image offline."
    )
    parser.add_argument("directory")
    parser.add_argument("device")
    parser.add_argument("model", choices=["UNO R4 WiFi", "ESP32"])
    parser.add_argument("target")
    parser.add_argument("--key", type=Path, required=True, help="Operator-only Ed25519 PEM file")
    args = parser.parse_args()
    key = load_pem_private_key(args.key.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        parser.error("Expected Ed25519 signing key.")
    path = release_path(args.directory, args.device, args.model, args.target)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    Path(str(path) + ".sig").write_bytes(
        key.sign(signed_message(args.device, args.model, args.target, digest))
    )
    print("ASTRA_OTA_PUBLIC_KEY=" + key.public_key().public_bytes_raw().hex())
