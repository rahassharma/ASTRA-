# ASTRA v2.0 — STEP-BY-STEP TODO (What To Do Next)

This is the **practical guide** showing you **exactly what code to add where**.

---

## TODO #1: Integrate v2 Endpoints into Backend (20 lines of code)

### Where: `astra_backend.py`
### Time: 10 minutes

### Step 1a: Add these imports at the TOP of the file (after line 27)

**Find this line:**
```python
import os
```

**Add AFTER it:**
```python
# Load environment variables
try:
    from pathlib import Path
    from dotenv import load_dotenv
    env_path = Path(__file__).parent / ".env"
    if env_path.exists():
        load_dotenv(env_path)
except ImportError:
    pass

# Import v2.0 modules
try:
    from astra_backend_v2_api import ASTRABackendV2
except ImportError:
    print("[WARNING] astra_backend_v2_api.py not found. v2.0 features disabled.")
    ASTRABackendV2 = None
```

### Step 1b: Find the `do_POST` method and add v2 routes

**Find this line in `do_POST()` (around line 1329):**
```python
if parsed_path == '/api/force-refresh':
```

**Add BEFORE it:**
```python
        # ============ INITIALIZE V2 API HANDLER (ONE TIME) ============
        if not hasattr(self, 'astra_v2'):
            if ASTRABackendV2:
                self.astra_v2 = ASTRABackendV2(CROP_AGMARKNET_DATABASE)
            else:
                self.astra_v2 = None

        # ============ V2.0 API ROUTES ============
        if self.astra_v2:
            if parsed_path == '/api/v2/soil/collect':
                res = self.astra_v2.handle_post_soil_collect(payload)
            elif parsed_path == '/api/v2/soil/time-series':
                res = self.astra_v2.handle_post_soil_timeseries(payload)
            elif parsed_path == '/api/v2/crops/recommend':
                res = self.astra_v2.handle_post_crops_recommend(payload)
            # If none of the above, fall through to v1 routes
            elif parsed_path == '/api/force-refresh':
                pass  # Continue to existing code below
            else:
                res = None
            
            # If we handled it, send response
            if res is not None:
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self._set_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps(res).encode('utf-8'))
                return
```

### Step 1c: Find the `do_GET` method and add v2 routes

**Find this line in `do_GET()` (around line 1285):**
```python
if path in ['/api/status', '/api/v1/system/status']:
```

**Add BEFORE it:**
```python
        # ============ INITIALIZE V2 API HANDLER ============
        if not hasattr(self, 'astra_v2'):
            if ASTRABackendV2:
                self.astra_v2 = ASTRABackendV2(CROP_AGMARKNET_DATABASE)
            else:
                self.astra_v2 = None

        # ============ V2.0 API ROUTES (GET) ============
        if self.astra_v2:
            if path == '/api/v2/languages':
                query_params = urllib.parse.parse_qs(parsed.query)
                lang = query_params.get('lang', ['en'])[0]
                res = self.astra_v2.handle_get_languages(lang)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self._set_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps(res).encode('utf-8'))
                return
            
            elif path.startswith('/api/v2/translations/'):
                lang = path.split('/')[-1]
                res = self.astra_v2.handle_get_translations(lang)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self._set_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps(res).encode('utf-8'))
                return
```

### Step 1d: Test it!

Start the backend:
```bash
cd /Users/rahassharma/Programming/Research/NCSC_2026-27/ASTRA/DEP/03_Core_OS_App
python astra_backend.py
```

In a new terminal, test:
```bash
# Should return list of 22 languages
curl http://localhost:8000/api/v2/languages

# Should return Hindi translations
curl http://localhost:8000/api/v2/translations/hi

# Should store a soil reading
curl -X POST http://localhost:8000/api/v2/soil/collect \
  -H "Content-Type: application/json" \
  -d '{
    "vwc_percent": 42.5,
    "soil_temp_c": 24.3,
    "ec_ppm": 950,
    "air_temp_c": 28.0,
    "humidity_percent": 62.0,
    "light_lux": 45000
  }'
```

**✅ If you see JSON responses → TODO #1 is DONE!**

---

---

## TODO #2: Update Frontend UI with i18n (100 lines of code)

### Where: `Core_UI.html`
### Time: 30 minutes

### Step 2a: Add i18n initialization script to `<head>` section

**Find this in `Core_UI.html` (in the `<head>`):**
```html
<meta name="theme-color" content="#121212">
```

**Add AFTER it:**
```html
  <script>
    // ============ ASTRA v2.0 i18n SYSTEM ============
    let currentLang = localStorage.getItem('astra_lang') || 'en';
    let translations = {};
    let availableLanguages = {};

    // Load translations on page load
    async function initI18n() {
      try {
        // 1. Load all available languages
        const langsResponse = await fetch(`/api/v2/languages?lang=${currentLang}`);
        const langsData = await langsResponse.json();
        if (langsData.status === 'SUCCESS') {
          availableLanguages = langsData.languages;
        }

        // 2. Load translations for current language
        const transResponse = await fetch(`/api/v2/translations/${currentLang}`);
        const transData = await transResponse.json();
        if (transData.status === 'SUCCESS') {
          translations = transData.translations;
          
          // Set page language and direction
          document.documentElement.lang = currentLang;
          const direction = transData.direction === 'rtl' ? 'rtl' : 'ltr';
          document.documentElement.dir = direction;
          
          // Apply CSS class for RTL styling if needed
          if (direction === 'rtl') {
            document.body.classList.add('rtl');
          } else {
            document.body.classList.remove('rtl');
          }
        }

        // 3. Replace all data-i18n attributes with actual translations
        document.querySelectorAll('[data-i18n]').forEach(element => {
          const key = element.getAttribute('data-i18n');
          if (translations[key]) {
            // Replace text content
            if (element.tagName === 'INPUT' || element.tagName === 'BUTTON') {
              element.value = translations[key];
            } else {
              element.textContent = translations[key];
            }
          }
        });

        // 4. Update language selector
        updateLanguageSelector();
      } catch (error) {
        console.error('i18n initialization failed:', error);
        console.log('Falling back to English with hardcoded strings');
      }
    }

    // Helper function: Get translated string
    function t(key, defaultText = key) {
      if (translations[key]) {
        return translations[key];
      }
      return defaultText;
    }

    // Switch to a different language
    async function switchLanguage(lang) {
      currentLang = lang;
      localStorage.setItem('astra_lang', lang);
      await initI18n();
      console.log(`Language switched to: ${lang}`);
    }

    // Update language selector dropdown
    function updateLanguageSelector() {
      const select = document.getElementById('lang-select');
      if (select) {
        select.value = currentLang;
      }
    }

    // Initialize i18n when page loads
    document.addEventListener('DOMContentLoaded', initI18n);
  </script>
```

### Step 2b: Add Language Selector to UI (add to header/navbar)

**Find where your navbar/header is in `Core_UI.html`. Add this:**

```html
<!-- Language Selector -->
<div style="position: absolute; top: 10px; right: 10px;">
  <select id="lang-select" onchange="switchLanguage(this.value)" 
          style="padding: 8px 12px; border-radius: 6px; border: 1px solid #ccc; font-size: 14px;">
    <option value="en">English</option>
    <option value="hi">हिंदी (Hindi)</option>
    <option value="pa">ਪੰਜਾਬੀ (Punjabi)</option>
    <option value="ta">தமிழ் (Tamil)</option>
    <option value="te">తెలుగు (Telugu)</option>
    <option value="bn">বাংলা (Bengali)</option>
    <option value="mr">मराठी (Marathi)</option>
    <option value="gu">ગુજરાતી (Gujarati)</option>
    <option value="kn">ಕನ್ನಡ (Kannada)</option>
    <option value="ml">മലയാളം (Malayalam)</option>
    <option value="or">ଓଡ଼ିଆ (Odia)</option>
    <option value="ur">اردو (Urdu)</option>
    <option value="as">অসমীয়া (Assamese)</option>
    <option value="mai">मैथिली (Maithili)</option>
    <option value="ks">کٲشُر (Kashmiri)</option>
    <option value="ne">नेपाली (Nepali)</option>
    <option value="sa">संस्कृतम् (Sanskrit)</option>
    <option value="sat">ᱥᱟᱱᱛᅡᱲᱤ (Santali)</option>
    <option value="brx">बड़ो (Bodo)</option>
    <option value="mni">মৈতৈলোন্ (Manipuri)</option>
    <option value="gom">कोंकणी (Konkani)</option>
    <option value="sd">سنڌي (Sindhi)</option>
  </select>
</div>
```

### Step 2c: Add `data-i18n` attributes to your UI elements

**Replace hardcoded English strings with `data-i18n` attributes:**

**BEFORE (old):**
```html
<h1>Welcome to ASTRA SoilSense</h1>
<label>Soil Moisture</label>
<button>Get Recommendation</button>
```

**AFTER (new):**
```html
<h1 data-i18n="setup.welcome_title">Welcome to ASTRA SoilSense</h1>
<label data-i18n="dashboard.soil_moisture">Soil Moisture</label>
<button data-i18n="dashboard.get_recommendation">Get Recommendation</button>
```

**Available translation keys (from `lang/en.json`):**
```
setup.welcome_title
setup.welcome_subtitle
setup.select_language
setup.continue
setup.state
setup.district
setup.farm_name
setup.farm_size_ha
setup.sensor_connection
setup.waiting_for_sensor
setup.sensor_connected
setup.confirm_setup
dashboard.title
dashboard.current_conditions
dashboard.soil_moisture
dashboard.soil_temperature
dashboard.soil_ec
dashboard.air_temperature
dashboard.humidity
dashboard.get_recommendation
dashboard.recommendations
dashboard.no_data
crop.name
crop.score
crop.confidence
crop.yield
crop.price
crop.profit
advisory.title
advisory.irrigation
advisory.nutrients
advisory.disease
advisory.irrigate_now
advisory.hold_watering
advisory.pause_watering
schedule.title
schedule.morning
schedule.evening
schedule.duration
market.title
market.current_price
market.forecast
market.trend
weather.title
weather.day
weather.high
weather.low
weather.rainfall
buttons.save
buttons.cancel
buttons.next
buttons.back
buttons.submit
error.loading
error.sensor_connection
success.saved
success.sensor_connected
about.title
about.version
```

### Step 2d: Add RTL styling (optional, for Urdu/Sindhi/Kashmiri)

**Add to your CSS `<style>` section:**
```html
<style>
  /* RTL Support for Arabic-script languages */
  body.rtl {
    direction: rtl;
    text-align: right;
  }
  
  body.rtl .sidebar {
    left: auto;
    right: 0;
  }
  
  body.rtl input,
  body.rtl textarea,
  body.rtl select {
    text-align: right;
  }
</style>
```

### Step 2e: Test the i18n system

**With backend running:**
```bash
# Open Core_UI.html in browser
open Core_UI.html

# Or if using a server:
# http://localhost:8000
```

**Test:**
1. Click the language selector
2. Choose "हिंदी" (Hindi)
3. All text should change to Hindi
4. Choose "اردو" (Urdu)
5. Text should appear right-to-left

**✅ If text changes when you select language → TODO #2 is DONE!**

---

---

## TODO #3: Upload ESP32 Firmware (20 minutes)

### Where: Arduino IDE
### Time: 20 minutes

### Step 3a: Install Arduino IDE and ESP32 Support

**On Mac:**
```bash
# Install Arduino IDE
brew install arduino

# Or download from: https://www.arduino.cc/en/software
```

### Step 3b: Add ESP32 Board Support

1. Open Arduino IDE
2. Go to: **Arduino → Preferences** (Mac) or **File → Preferences** (Windows/Linux)
3. Find "Additional Boards Manager URLs" field
4. Add this URL:
   ```
   https://raw.githubusercontent.com/espressif/arduino-esp32/gh-pages/package_esp32_index.json
   ```
5. Click OK
6. Go to: **Tools → Board → Board Manager**
7. Search for "ESP32"
8. Install "ESP32 by Espressif Systems"

### Step 3c: Install Required Libraries

1. Go to: **Sketch → Include Library → Manage Libraries**
2. Search and install these one by one:
   - "ArduinoJson" by Benoit Blanchon
   - "DHT sensor library" by Adafruit
   - "DallasTemperature" by Miles Burton
   - "OneWire" by Jim Studt

### Step 3d: Copy Firmware File

```bash
# Copy the firmware file to Arduino projects folder
cp /Users/rahassharma/Programming/Research/NCSC_2026-27/ASTRA/DEP/03_Core_OS_App/astra_node_v2/astra_node_v2.ino ~/Documents/Arduino/astra_node_v2/astra_node_v2.ino
```

### Step 3e: Update WiFi Credentials in Firmware

1. Open `astra_node_v2.ino` in Arduino IDE
2. **Find lines 45-46:**
   ```cpp
   const char* ssid = "YOUR_WIFI_SSID";
   const char* password = "YOUR_WIFI_PASSWORD";
   ```
3. **Replace with YOUR actual WiFi:**
   ```cpp
   const char* ssid = "MyHomeWiFi";
   const char* password = "MyPassword123";
   ```

### Step 3f: Select Board and Port

1. **Tools → Board** → Select "ESP32 Dev Module" (or your specific board)
2. **Tools → Port** → Select the USB port your ESP32 is connected to

### Step 3g: Compile and Upload

1. Click the **Verify** button (checkmark) to compile
2. Once successful, click **Upload** button (arrow)
3. Wait for "Upload complete" message

### Step 3h: Verify It Works

1. Click **Tools → Serial Monitor**
2. Set baud rate to **115200**
3. You should see:
   ```json
   [ASTRA] Preloading ML Models from disk...
   [ASTRA] Models successfully preloaded.
   {"status":"ASTRA_NODE_V2_READY","node_id":"ASTRA-ESP32-02","connectivity":"WiFi+BLE"}
   ```

### Step 3i: Check Serial Messages

Every 30 minutes you should see:
```json
{"timestamp_ms": 1234567890, "ekf_moisture": 42.5, "soil_temp": 24.3, ...}
```

**✅ If you see JSON sensor data every 30 min → TODO #3 is DONE!**

---

---

## TODO #4: Complete Language Translations (1-2 weeks, optional)

### Where: `lang/*.json` files
### Time: 1-2 weeks (hire native speakers)

### Step 4a: Understand the Translation Structure

Each language file has this structure:
```json
{
  "app_name": "ASTRA SoilSense",
  "setup.welcome_title": "Welcome to ASTRA",
  "dashboard.soil_moisture": "Soil Moisture",
  ...
}
```

### Step 4b: Hire Translators (if you want complete translations)

We've provided skeleton files for 20 languages:
- `lang/pa.json` (Punjabi)
- `lang/ta.json` (Tamil)
- `lang/te.json` (Telugu)
- ... (18 more)

**Option 1: Use Google Translate API** (cheap, ~80% quality)
```python
from google.cloud import translate_v2
# Translate each English key to target language
```

**Option 2: Hire native speakers** (expensive, 100% quality)
- Fiverr, Upwork, local universities
- ~$100-200 per language
- 2-3 hours per language

**Option 3: Community crowdsourcing**
- Post on GitHub, ask for volunteers
- Free but slower

**For now:** English + Hindi are complete. Other languages work with English fallback.

---

---

## TODO #5: Test All Endpoints (30 minutes)

### Where: Terminal
### Time: 30 minutes

### Step 5a: Start Backend

```bash
cd /Users/rahassharma/Programming/Research/NCSC_2026-27/ASTRA/DEP/03_Core_OS_App
python astra_backend.py
```

You should see:
```
[ASTRA] Starting ASTRA Master Analytical Engine on port 8000
[ASTRA] Models successfully preloaded.
=================================================================
```

### Step 5b: Test Languages Endpoint

```bash
curl http://localhost:8000/api/v2/languages

# Expected response:
# {
#   "status": "SUCCESS",
#   "languages": {
#     "en": "English",
#     "hi": "हिंदी (Hindi)",
#     ...
#   },
#   "rtl_languages": {"ur": true, "sd": true, "ks": true},
#   "total_count": 22
# }
```

### Step 5c: Test Translations Endpoint

```bash
# Get English translations
curl http://localhost:8000/api/v2/translations/en

# Get Hindi translations
curl http://localhost:8000/api/v2/translations/hi

# Expected: 127 UI strings in the requested language
```

### Step 5d: Test Soil Collection Endpoint

```bash
# Submit one soil reading
curl -X POST http://localhost:8000/api/v2/soil/collect \
  -H "Content-Type: application/json" \
  -d '{
    "vwc_percent": 42.5,
    "soil_temp_c": 24.3,
    "ec_ppm": 950,
    "air_temp_c": 28.0,
    "humidity_percent": 62.0,
    "light_lux": 45000
  }'

# Expected:
# {
#   "status": "SUCCESS",
#   "message": "Reading stored",
#   "reading": {"vwc": 42.5, "temp": 24.3, "ec": 950}
# }
```

### Step 5e: Test Soil Time-Series Endpoint

```bash
# Get soil statistics (after submitting some data)
curl http://localhost:8000/api/v2/soil/time-series?days=7

# Expected:
# {
#   "status": "SUCCESS or INCOMPLETE",
#   "aggregates": {
#     "vwc": {"mean": 42.5, "std": 0.0, "min": 42.5, "max": 42.5},
#     "temp": {"mean": 24.3, ...},
#     ...
#   }
# }
```

### Step 5f: Test Crop Recommendation Endpoint (MOST IMPORTANT)

**IMPORTANT:** Need at least 12+ hours of soil data (24 readings). First time you'll get "INCOMPLETE".

```bash
# After 24+ hours of ESP32 collecting data:
curl -X POST http://localhost:8000/api/v2/crops/recommend \
  -H "Content-Type: application/json" \
  -d '{
    "days": 7,
    "water_available_m3": 25000,
    "land_ha": 1.0,
    "lang": "en",
    "soil_npk": [80, 40, 40],
    "region_state": "Jammu and Kashmir",
    "region_district": "Jammu"
  }'

# Expected response:
# {
#   "status": "SUCCESS",
#   "recommendations": [
#     {
#       "rank": 1,
#       "crop_name": "Wheat",
#       "score": 0.782,
#       "confidence": 0.85,
#       "factors": {
#         "soil_fitness": 0.88,
#         "agronomic_fitness": 0.82,
#         "market_fitness": 0.75,
#         "weather_fitness": 0.80,
#         "water_fitness": 0.78
#       },
#       "explanation": {
#         "ph": "Soil pH 6.5 within optimal range...",
#         ...
#       }
#     },
#     ...
#   ]
# }
```

### Step 5g: Test in Browser UI

```bash
# Open the web UI
open Core_UI.html

# Or if using a server:
# http://localhost:8000
```

**Test these actions:**
1. ✅ Language selector changes text
2. ✅ Soil moisture gauge updates
3. ✅ "Get Recommendation" button works
4. ✅ Top 3 crop recommendations appear with scores
5. ✅ Advisories section shows irrigation/nutrient recommendations

**✅ If all endpoints return proper JSON and UI works → TODO #5 is DONE!**

---

---

## Summary: Order of Completion

| TODO | File | Time | Status |
|------|------|------|--------|
| #1 | `astra_backend.py` | 10 min | **DO THIS FIRST** |
| #2 | `Core_UI.html` | 30 min | **DO THIS SECOND** |
| #3 | Arduino IDE + ESP32 | 20 min | **DO THIS THIRD** |
| #4 | `lang/*.json` | 1-2 weeks | Optional (works with English fallback) |
| #5 | Terminal testing | 30 min | **DO THIS LAST** |

**Total time to get working:** ~1.5 hours (just #1, #2, #3, #5)

---

## Troubleshooting

### Backend won't start
```
Error: ImportError: No module named 'astra_backend_v2_api'

Solution: Make sure astra_backend_v2_api.py is in the same folder as astra_backend.py
```

### Language selector doesn't appear
```
Check: Did you add the <select> element to your HTML?
Verify: Is <script> for i18n in the <head> section?
```

### ESP32 won't upload
```
Error: "Port not detected"

Solution:
1. Connect ESP32 via USB cable
2. Install CH340 driver (if needed): https://sparks.gogo.co.nz/ch340.html
3. Restart Arduino IDE
4. Check Tools → Port (should show /dev/cu.* or COM*)
```

### Crop recommendations empty
```
Error: "INCOMPLETE - Waiting for 1+ days of data"

Solution: ESP32 needs to run for 24+ hours before recommendations work
Check: curl http://localhost:8000/api/v2/soil/time-series?days=1
Should show readings before recommendations appear
```

---

**Now go do TODO #1 → #5 in order!** 🚀

Each one should take 10-30 minutes. Total: ~1.5-2 hours to fully working system.
