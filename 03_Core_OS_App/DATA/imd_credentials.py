"""
IMD API credentials — SECURE VERSION (reads from environment variables)

All four imd_* scripts import from this file.

IMPORTANT: Credentials are now read from environment variables or .env file.
Never hardcode secrets directly in source code!

Setup:
1. Copy .env.example to .env
2. Fill in your IMD credentials in .env
3. This file will read from os.environ with .env as fallback
"""

import os
import sys
from pathlib import Path

# Try to load .env file if python-dotenv is available
try:
    from dotenv import load_dotenv
    # Load .env from parent directory of this script
    env_path = Path(__file__).parent.parent / ".env"
    if env_path.exists():
        load_dotenv(env_path)
except ImportError:
    pass

# Read credentials from environment variables (with fallback for development)
IMD_EMAIL = os.environ.get(
    'IMD_EMAIL',
    os.environ.get('IMD_EMAIL_DEV', None)
)
IMD_PASSWORD = os.environ.get(
    'IMD_PASSWORD',
    os.environ.get('IMD_PASSWORD_DEV', None)
)
IMD_API_KEY = os.environ.get(
    'IMD_API_KEY',
    os.environ.get('IMD_API_KEY_DEV', None)
)

# Validate that credentials are set
if not all([IMD_EMAIL, IMD_PASSWORD, IMD_API_KEY]):
    print("\n" + "="*70)
    print("ERROR: Missing IMD credentials!")
    print("="*70)
    print("\nPlease set the following environment variables:")
    print("  - IMD_EMAIL")
    print("  - IMD_PASSWORD")
    print("  - IMD_API_KEY")
    print("\nOptions:")
    print("  1. Create a .env file in the project root with these values")
    print("  2. Set them as system environment variables")
    print("  3. For development, set IMD_EMAIL_DEV, IMD_PASSWORD_DEV, IMD_API_KEY_DEV")
    print("\nFor setup instructions, see: .env.example")
    print("="*70 + "\n")
    # Only exit if we're running the IMD scripts directly
    if __name__ == "__main__" or any("imd_" in arg for arg in sys.argv):
        sys.exit(1)

# Static configuration
_DIR = os.path.dirname(os.path.abspath(__file__))

BASE_URL = "https://api.imd.gov.in/api/v1"
TOKEN_URL = "https://api.imd.gov.in/api/oauth/token.php"
TOKEN_CACHE = os.path.join(_DIR, "imd_token.json")     # local file; script re-uses until expiry
CAPTURE_DIR = os.path.join(_DIR, "imd_captures")       # per-endpoint JSON dumps land here
