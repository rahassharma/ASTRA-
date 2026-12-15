"""Offline release signing and server-side verification. No private keys on the server."""

import hashlib
import os
import re
import zlib
from pathlib import Path


class ReleaseVerificationError(ValueError):
    """Stored bytes did not pass integrity or signature checks."""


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


# This marker identifies our experimental format, not firmware attestation.
# Shared rollout is separately disabled by default and requires live readiness.
COMMON_UNO_MARKER = b"ASTRA-COMMON-IDENTITY-V1:CORE\0"
WIFI_UNO_MARKER = b"ASTRA-WIFI-STORE-V1\0"
UNO_LIMIT = 0x40000 - 0x4000
# Store only hashes of confirmed common images, never device-specific binaries
# which may contain credentials. This cache is an optimization, not authority.
_common_digests = set()

def inspect_shared_uno(content):
    """Identify a tagged common build in a bounded valid UNO OTA container."""
    if not isinstance(content, bytes):
        return False
    if len(content)<12 or content[8:12] != b'\x02\x10\x41\x23':
        if COMMON_UNO_MARKER in content:
            raise ValueError("Common UNO images must use the validated OTA container.")
        return False
    if not 20 < len(content) <= 300000:
        raise ValueError("Invalid shared UNO OTA package size.")
    digest = hashlib.sha256(content).digest()
    if digest in _common_digests:
        return True
    result = _inspect_shared_uno(content)
    if result:
        if len(_common_digests) >= 64: _common_digests.clear()
        _common_digests.add(digest)
    return result

def _inspect_shared_uno(content, marker=COMMON_UNO_MARKER):
    if (int.from_bytes(content[:4], 'little') != len(content)-8 or
        int.from_bytes(content[8:12], 'little') != 0x23411002 or
        content[12:19] != bytes(7) or content[19] != 64 or
        int.from_bytes(content[4:8], 'little') != zlib.crc32(content[8:])):
        raise ValueError("Invalid shared UNO OTA header or CRC.")
    packed=content[20:]; bits=len(packed)*8; pos=0
    ring=bytearray(b' '*2031 + bytes(17)); raw=bytearray()
    def read(n):
        nonlocal pos
        if bits-pos < n: raise ValueError("Incomplete UNO OTA stream.")
        value=0
        for _ in range(n):
            value=(value<<1)|((packed[pos>>3]>>(7-(pos&7)))&1); pos+=1
        return value
    def append(value):
        if len(raw)>=UNO_LIMIT: raise ValueError("UNO OTA expands beyond application flash.")
        ring[(2031+len(raw)) & 2047]=value; raw.append(value)
    while bits-pos>=9:
        if read(1): append(read(8))
        else:
            start=read(11); count=read(4)+2
            for j in range(count): append(ring[(start+j)&2047])
    if read(bits-pos)!=0: raise ValueError("Invalid UNO OTA padding.")
    if len(raw)<64: raise ValueError("Invalid UNO application image.")
    sp=int.from_bytes(raw[:4],'little'); entry=int.from_bytes(raw[4:8],'little')
    if not (0x20000000 < sp <= 0x20008000 and not sp%4 and entry&1 and 0x4001 <= entry < 0x4000+len(raw)):
        raise ValueError("Invalid UNO application vector table.")
    count=raw.count(marker)
    if count>1: raise ValueError("Invalid repeated UNO compatibility marker.")
    return count==1

def inspect_wifi_uno(content):
    """Format hint only; a marker is not proof of firmware behavior."""
    if not isinstance(content,bytes) or not 20<len(content)<=300000:
        return False
    if content[8:12]!=b'\x02\x10\x41\x23':
        return False
    return _inspect_shared_uno(content,WIFI_UNO_MARKER)


def verify_shared_uno(content):
    if not inspect_shared_uno(content):
        raise ValueError("Not a tagged experimental common-identity build.")
    return True


def ota_configuration_error():
    root = os.getenv("ASTRA_OTA_DIR")
    bucket = os.getenv("ASTRA_OTA_BUCKET")
    if root and bucket:
        return "Choose one OTA store: ASTRA_OTA_BUCKET or ASTRA_OTA_DIR, not both."
    if not root and not bucket:
        return "Set ASTRA_OTA_BUCKET to a private Supabase bucket (no Render disk needed) or configure ASTRA_OTA_DIR. Set ASTRA_OTA_PUBLIC_KEY to the signing public key."
    if bucket:
        if not re.fullmatch("[a-z0-9][a-z0-9_-]{0,62}", bucket):
            return "Set ASTRA_OTA_BUCKET to a bucket name such as astra-ota, not a URL."
        if not os.getenv("SUPABASE_SERVICE_ROLE_KEY"):
            return "Supabase Storage requires SUPABASE_SERVICE_ROLE_KEY on the backend."
    elif not os.path.isdir(root) or not os.access(root, os.W_OK):
        return "ASTRA_OTA_DIR must be an existing writable private directory."
    if not re.fullmatch("[0-9a-fA-F]{64}", os.getenv("ASTRA_OTA_PUBLIC_KEY", "")):
        return "Set ASTRA_OTA_PUBLIC_KEY to the 64-character public hex value from releases.py."
    return None


def ota_ready():
    return ota_configuration_error() is None


def ota_key_id():
    public = os.getenv("ASTRA_OTA_PUBLIC_KEY", "")
    if re.fullmatch("[0-9a-fA-F]{64}", public):
        return hashlib.sha256(bytes.fromhex(public)).hexdigest()[:16]
    return None


def verify_image(device, model, target, content, signature):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    if not 0 < len(content) <= MAX_IMAGE or len(signature) != 64:
        raise ReleaseVerificationError("Expected a firmware image up to 8 MiB and a 64-byte signature.")
    digest = hashlib.sha256(content).hexdigest()
    public = bytes.fromhex(os.environ["ASTRA_OTA_PUBLIC_KEY"])
    key = Ed25519PublicKey.from_public_bytes(public)
    try:
        key.verify(signature, signed_message(device, model, target, digest))
    except InvalidSignature as exc:
        # Studio can also export a detached public-key proof. Never accept that
        # proof as authorization for a firmware release, even if renamed.
        try:
            key.verify(signature, public)
        except InvalidSignature:
            raise ReleaseVerificationError(
                f"Uploaded signature mismatch for {device} · {model} · {target}. "
                f"Server key ID: {ota_key_id()}. Image SHA-256: {digest}. "
                "Compare these with OTA Studio and select the matching firmware .sig."
            ) from exc
        raise ReleaseVerificationError(
            "This signs the public key, not firmware. Use the .ota.sig or .bin.sig from Signed release."
        ) from exc
    return digest


def check_disk_duplicates(path, digest):
    for other in path.parent.glob("*" + path.suffix):
        if other == path or other.is_symlink() or not other.is_file():
            continue
        with other.open("rb") as src:
            if hashlib.sha256(src.read(MAX_IMAGE + 1)).hexdigest() == digest:
                raise ValueError(
                    "Identical firmware already exists for another version. Change ASTRA_FIRMWARE_VERSION, rebuild and sign again."
                )


def bind_queued_release(device, model, target, digest):
    # Also cover releases staged before digest indexing or outside Admin.
    if os.getenv("ASTRA_OTA_BUCKET"):
        from supabase_storage import reserve_version

        reserve_version(device, digest, target)
    elif os.getenv("ASTRA_OTA_DIR"):
        check_disk_duplicates(release_path(os.environ["ASTRA_OTA_DIR"], device, model, target), digest)


def stage_release(device, model, target, content, signature):
    """Called inside a serialized fleet write transaction. Never replace an image."""
    import tempfile

    if not ota_ready():
        raise ValueError("Configure private OTA storage and a verification key on the server.")
    digest = verify_image(device, model, target, content, signature)
    if os.getenv("ASTRA_OTA_BUCKET"):
        from supabase_storage import publish, read, reserve_version

        name = release_path("v1", device, model, target).as_posix()
        reserve_version(device, digest, target, name, content)
        if not publish(name, signature, content):
            # The upload has already verified under the active key. A previously
            # staged copy can carry a signature from before a key rotation.
            old_signature, stored = read(name, MAX_IMAGE)
            if stored != content:
                raise ValueError(
                    "Upload verified, but this version already contains different firmware. Build a newer version."
                )
            if old_signature != signature:
                # Preserve the immutable original. Only add a new detached signature.
                sidecar = name + ".sig." + ota_key_id()
                if not publish(sidecar, signature, b"") and read(sidecar, 0)[0] != signature:
                    raise ValueError(
                        "Stored signature conflicts with this release. Check private storage."
                    )
        return digest
    path = release_path(os.environ["ASTRA_OTA_DIR"], device, model, target)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    if path.parent.is_symlink():
        raise ValueError("Invalid release directory.")
    check_disk_duplicates(path, digest)
    if path.exists():
        with path.open("rb") as existing:
            if existing.read(MAX_IMAGE + 1) != content:
                raise ValueError(
                    "Upload verified, but this version already contains different firmware. Build a newer version."
                )
        # Atomically refresh only the detached signature, never the image.
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            sig = Path(tmp) / "signature"
            sig.write_bytes(signature)
            sig.chmod(0o600)
            os.replace(sig, str(path) + ".sig")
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
    if os.getenv("ASTRA_OTA_BUCKET"):
        from supabase_storage import read

        error = ota_configuration_error()
        if error:
            raise ValueError(error)
        name = release_path("v1", device, model, target).as_posix()
        signature, content = read(name, MAX_IMAGE)
        try:
            return verify_image(device, model, target, content, signature), content
        except ValueError:
            # Never trust a previous key. Re-verify the stored image against the
            # current key even when a matching sidecar exists.
            try:
                signature, _ = read(name + ".sig." + ota_key_id(), 0)
                return verify_image(device, model, target, content, signature), content
            except ValueError as exc:
                raise ReleaseVerificationError(
                    "Cannot verify the stored release with the active key. Check storage and re-upload the same image signed with the current key."
                ) from exc
    if not root or not os.getenv("ASTRA_OTA_PUBLIC_KEY"):
        raise ValueError("Signed release storage is not configured.")
    path = release_path(root, device, model, target)
    try:
        with path.open("rb") as src:
            content = src.read(MAX_IMAGE + 1)
        signature = Path(str(path) + ".sig").read_bytes()
        return verify_image(device, model, target, content, signature), content
    except ReleaseVerificationError:
        raise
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
