#!/usr/bin/env python3
"""Local-only UNO R4 WiFi build helper. Serves ASTRA-UNO-Compiler.html."""
import argparse
import io
import json
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zipfile import BadZipFile, ZipFile

HERE = Path(__file__).resolve().parent
MAX_ZIP = 16 * 1024 * 1024
MAX_EXTRACTED = 32 * 1024 * 1024
MAX_FILES = 512
MAX_BIN = 8 * 1024 * 1024
FQBN = "arduino:renesas_uno:unor4wifi"


class BuildError(Exception):
    pass


def extract_sketch(data, workspace):
    """Validate a ZIP completely before writing; return the main sketch directory."""
    try:
        archive = ZipFile(io.BytesIO(data))
        entries = archive.infolist()
        if not entries or len(entries) > MAX_FILES:
            raise BuildError("ZIP is empty or has too many entries (maximum 512).")
        files, names, total = [], set(), 0
        for info in entries:
            name = info.filename
            if name.startswith("__MACOSX/") or name.endswith("/.DS_Store"):
                continue
            path = PurePosixPath(name)
            mode = info.external_attr >> 16
            if (not name or "\\" in name or ":" in name or name.startswith("/") or
                    any(part in (".", "..") for part in name.split("/")) or
                    stat.S_ISLNK(mode) or (mode and stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR))):
                raise BuildError("ZIP contains an unsafe path or link.")
            if info.flag_bits & 1:
                raise BuildError("Encrypted ZIPs are not supported.")
            normalized = path.as_posix().rstrip("/")
            if normalized in names:
                raise BuildError("ZIP contains duplicate paths.")
            names.add(normalized)
            if info.is_dir():
                continue
            total += info.file_size
            if total > MAX_EXTRACTED:
                raise BuildError("Uncompressed ZIP exceeds 32 MiB.")
            files.append((info, path))
        # Accept a folder ZIP or an ASTRA starter ZIP containing Setup.html
        # next to one sketch folder. Reject archives with ambiguous sketches.
        candidates = [p for _, p in files if len(p.parts) > 1 and p.name == p.parent.name + ".ino"]
        root_main = [p for _, p in files if len(p.parts) == 1 and p.suffix.lower() == ".ino"]
        if len(candidates) == 1 and not root_main:
            prefix = candidates[0].parent.parts
            sketch_name = candidates[0].parent.name
        elif not candidates and len(root_main) == 1:
            prefix = ()
            sketch_name = root_main[0].stem
        else:
            raise BuildError("ZIP one sketch folder whose folder and main .ino have the same name, or ZIP one root-level .ino and its files.")
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,62}", sketch_name):
            raise BuildError("Sketch name must use letters, numbers, underscores, dots or hyphens.")
        destination = workspace / "project" / sketch_name
        project = workspace / "project"
        project.mkdir(exist_ok=True)
        # Preserve the path for the same project, but clear source files on every
        # upload so removing a header from a ZIP cannot retain stale credentials.
        for child in project.iterdir():
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
        destination.mkdir()
        for info, path in files:
            if prefix and path.parts[:len(prefix)] != prefix:
                continue
            parts = path.parts[len(prefix):]
            if not parts:
                continue
            target = destination.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst, 65536)
        return destination
    except (BadZipFile, OSError, RuntimeError, ValueError) as exc:
        if isinstance(exc, BuildError):
            raise
        raise BuildError("Could not read ZIP: " + str(exc)) from exc


def compile_zip(data, workspace, cli="arduino-cli"):
    sketch = extract_sketch(data, workspace)
    # Do not link orphaned .o files after a sketch tab/header is removed.
    # Core and installed-library objects can still be reused for the same sketch.
    build = workspace / "build"
    identity = workspace / "project-name"
    previous = identity.read_text(encoding="utf-8") if identity.exists() else ""
    if previous != sketch.name and build.exists():
        shutil.rmtree(build)
    elif (build / "sketch").exists():
        shutil.rmtree(build / "sketch")
    identity.write_text(sketch.name, encoding="utf-8")
    # Read the exact application artifact emitted by the Renesas platform's
    # objcopy recipe; exported names vary across Arduino CLI versions.
    image = build / (sketch.name + ".ino.bin")
    image.unlink(missing_ok=True)
    try:
        result = subprocess.run(
            [cli, "compile", "--fqbn", FQBN, "--build-path", str(build), str(sketch)],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600, check=False,
        )
    except FileNotFoundError as exc:
        raise BuildError("arduino-cli not found. Install Arduino CLI and restart this helper; see README.md.") from exc
    except subprocess.TimeoutExpired as exc:
        raise BuildError("Compilation exceeded 10 minutes and was stopped.") from exc
    if result.returncode:
        log = result.stdout.decode("utf-8", "replace")[-12000:]
        raise BuildError("Arduino compilation failed:\n" + log)
    if not image.is_file() or not 0 < image.stat().st_size <= MAX_BIN:
        raise BuildError("Compilation did not produce the expected UNO application .ino.bin (up to 8 MiB).")
    return image.read_bytes()


def make_handler(workspace, token, port, cli):
    lock = threading.Lock()
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            # Do not print uploaded data, credentials, paths or access tokens.
            pass

        def send_data(self, status, body, content_type):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def error_json(self, status, message):
            self.send_data(status, json.dumps({"error": message}).encode(), "application/json")

        def valid_host(self):
            return self.headers.get("Host", "") in allowed_hosts

        def do_GET(self):
            if not self.valid_host() or self.path != "/":
                return self.error_json(404, "Not found.")
            body = (HERE / "ASTRA-UNO-Compiler.html").read_text(encoding="utf-8")
            self.send_data(200, body.replace("__ASTRA_TOKEN__", token).encode(), "text/html; charset=utf-8")

        def do_POST(self):
            host = self.headers.get("Host", "")
            if (self.path != "/compile" or not self.valid_host() or
                    self.headers.get("Origin") != "http://" + host or
                    not secrets.compare_digest(self.headers.get("X-Astra-Token", ""), token)):
                return self.error_json(403, "Forbidden.")
            if self.headers.get_content_type() != "application/zip":
                return self.error_json(415, "Expected a ZIP upload.")
            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                size = 0
            if not 0 < size <= MAX_ZIP:
                return self.error_json(413, "Expected a ZIP up to 16 MiB.")
            if not lock.acquire(blocking=False):
                return self.error_json(409, "Another compilation is already running.")
            try:
                data = self.rfile.read(size)
                if len(data) != size:
                    raise BuildError("Incomplete ZIP upload.")
                image = compile_zip(data, workspace, cli)
                self.send_data(200, image, "application/octet-stream")
            except BuildError as exc:
                self.error_json(400, str(exc))
            finally:
                lock.release()

    return Handler


def main():
    parser = argparse.ArgumentParser(description="Run the local UNO R4 WiFi compiler interface.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--cli", default="arduino-cli", help="Path to arduino-cli executable")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("port must be between 1024 and 65535")
    with tempfile.TemporaryDirectory(prefix="astra-uno-build-") as tmp:
        handler = make_handler(Path(tmp), secrets.token_urlsafe(32), args.port, args.cli)
        try:
            server = ThreadingHTTPServer(("127.0.0.1", args.port), handler)
        except OSError as exc:
            print(f"Unable to start local server: {exc}", file=sys.stderr)
            return 1
        print(f"Open http://127.0.0.1:{args.port}/ on this computer. Press Ctrl+C to stop.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nStopping; removing temporary build files.")
        finally:
            server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
