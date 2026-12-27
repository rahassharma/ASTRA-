"""IMD API settings. Credentials come only from environment variables, never from a file.

Set IMD_EMAIL, IMD_PASSWORD and IMD_API_KEY on the server (Render: Environment tab) or in the
shell that starts ASTRA. IMD also checks the caller's IP address, so this works only from an
approved connection. To refresh by hand from one: run imd_01_get_token.py, then
imd_02_hit_all_endpoints.py, and copy imd_captures/ to the machine that runs the demo. Without them ASTRA keeps using the saved captures and shows their age.
"""
import os
import sys

_DIR = os.path.dirname(os.path.abspath(__file__))

IMD_EMAIL = os.environ.get("IMD_EMAIL", "")
IMD_PASSWORD = os.environ.get("IMD_PASSWORD", "")
IMD_API_KEY = os.environ.get("IMD_API_KEY", "")

BASE_URL = "https://api.imd.gov.in/api/v1"
TOKEN_URL = "https://api.imd.gov.in/api/oauth/token.php"
TOKEN_CACHE = os.path.join(_DIR, "imd_token.json")
CAPTURE_DIR = os.path.join(_DIR, "imd_captures")


def require_credentials():
    missing = [n for n in ("IMD_EMAIL", "IMD_PASSWORD", "IMD_API_KEY") if not os.environ.get(n)]
    if missing:
        sys.exit("Set these environment variables first: " + ", ".join(missing))
