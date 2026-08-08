"""
IMD API credentials.

All four imd_* scripts import from this file.
"""

# --- REPLACE THESE THREE VALUES ---
IMD_EMAIL    = "rahas.sudan0@gmail.com"
IMD_PASSWORD = "rahas452010"
IMD_API_KEY  = "1f7098c3c499fd7bd69e0c6ce6b1dc88f0f93a24a2d70f33ae36a77a5ad639ab"   # from the IMD console

# --- Leave the rest alone ---
import os
_DIR = os.path.dirname(os.path.abspath(__file__))

BASE_URL       = "https://api.imd.gov.in/api/v1"
TOKEN_URL      = "https://api.imd.gov.in/api/oauth/token.php"
TOKEN_CACHE    = os.path.join(_DIR, "imd_token.json")     # local file; script re-uses until expiry
CAPTURE_DIR    = os.path.join(_DIR, "imd_captures")       # per-endpoint JSON dumps land here
