"""
STEP 1 -- Get a JWT token from IMD.
Usage: python imd_01_get_token.py
"""

import json, os, sys, time
try:
    import requests
except ImportError:
    sys.exit("pip install requests   # first, then re-run")

from imd_config import IMD_EMAIL, IMD_PASSWORD, TOKEN_URL, TOKEN_CACHE, require_credentials

require_credentials()

payload = {"email": IMD_EMAIL, "password": IMD_PASSWORD}
print(f"POST {TOKEN_URL}")

r = requests.post(TOKEN_URL, json=payload, timeout=15)
print(f"HTTP {r.status_code}")
print("-" * 60)

try:
    body = r.json()
except Exception:
    sys.exit("Response was not JSON.")
# Never print the body: it holds the access token, and this output goes to the server log.

if r.status_code != 200:
    sys.exit(f"Token request failed with HTTP {r.status_code}.")

token = body.get("access_token")
if not token:
    sys.exit("No 'access_token' field in response.")

expires_in = body.get("expires_in", 3600)
cache = {
    "access_token": token,
    "expires_at":   int(time.time()) + int(expires_in) - 30,  # 30s safety
    "obtained_at":  int(time.time()),
}
with open(TOKEN_CACHE, "w") as f:
    json.dump(cache, f, indent=2)

print(f"\nOK. Token cached in {TOKEN_CACHE}")
print(f"Valid for ~{expires_in} seconds.")
print(f"Now run:  python imd_02_hit_all_endpoints.py")
