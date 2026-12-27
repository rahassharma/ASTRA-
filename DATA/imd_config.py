"""IMD API settings.

Credentials come from DATA/imd_credentials.py when that file exists (it is gitignored, so it
stays local and never lands in a commit), otherwise from IMD_EMAIL, IMD_PASSWORD and
IMD_API_KEY in the environment (Render: Environment tab, or the shell that starts ASTRA).

IMD also checks the caller's IP address, so this works only from an approved connection. To
refresh by hand from one: run imd_01_get_token.py, then imd_02_hit_all_endpoints.py, and copy
imd_captures/ to the machine that runs the demo. Without credentials ASTRA keeps using the
saved captures and shows their age.
"""
import os
import sys

_DIR = os.path.dirname(os.path.abspath(__file__))

try:
    from imd_credentials import IMD_EMAIL as _FILE_EMAIL, IMD_PASSWORD as _FILE_PASSWORD, IMD_API_KEY as _FILE_KEY
except ImportError:
    _FILE_EMAIL = _FILE_PASSWORD = _FILE_KEY = ""

IMD_EMAIL = os.environ.get("IMD_EMAIL") or _FILE_EMAIL
IMD_PASSWORD = os.environ.get("IMD_PASSWORD") or _FILE_PASSWORD
IMD_API_KEY = os.environ.get("IMD_API_KEY") or _FILE_KEY

BASE_URL = "https://api.imd.gov.in/api/v1"
TOKEN_URL = "https://api.imd.gov.in/api/oauth/token.php"
TOKEN_CACHE = os.path.join(_DIR, "imd_token.json")
CAPTURE_DIR = os.path.join(_DIR, "imd_captures")


def require_credentials():
    if not (IMD_EMAIL and IMD_PASSWORD and IMD_API_KEY):
        sys.exit(
            "Set IMD_EMAIL, IMD_PASSWORD and IMD_API_KEY: either fill in DATA/imd_credentials.py "
            "(local use, never committed) or set them as environment variables (Render)."
        )
