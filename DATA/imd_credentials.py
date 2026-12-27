"""
IMD API credentials.

All four imd_* scripts import from this file.
"""

# --- REPLACE THESE THREE VALUES ---
IMD_EMAIL    = "rahas.sudan0@gmail.com"
IMD_PASSWORD = "rahas452010"
IMD_API_KEY  = "33e1b17204cd7e2f3fb0191368372fbea09ac203f714a5173836cc2c01d666cc"   # from the IMD console

# --- Leave the rest alone ---
import os
_DIR = os.path.dirname(os.path.abspath(__file__))

BASE_URL       = "https://api.imd.gov.in/api/v1"
TOKEN_URL      = "https://api.imd.gov.in/api/oauth/token.php"
TOKEN_CACHE    = os.path.join(_DIR, "imd_token.json")     # local file; script re-uses until expiry
CAPTURE_DIR    = os.path.join(_DIR, "imd_captures")       # per-endpoint JSON dumps land here
