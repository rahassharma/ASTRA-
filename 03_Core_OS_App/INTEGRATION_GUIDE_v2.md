# ASTRA v2.0 Integration Guide

## Overview

ASTRA v2.0 introduces three major improvements:
1. **Real Crop Selection Algorithm** — Multi-factor optimization using soil aggregates, market prices, and weather
2. **Multi-Day Soil Data Collection** — 30-minute interval collection with rolling statistics
3. **Real 22-Language Internationalization** — Proper i18n system across the entire UI

This guide explains how to integrate these new components into the existing ASTRA backend.

---

## 1. Prerequisites

### Python Packages

Add to `requirements.txt`:

```
numpy==1.24.0
pandas==2.0.0
python-dotenv==1.0.0
```

Install:
```bash
pip install -r requirements.txt
```

### Directory Structure

```
03_Core_OS_App/
├── astra_backend.py              (updated for v2.0 API)
├── astra_backend_v2_api.py       (NEW: v2.0 endpoint handlers)
├── crop_optimizer.py             (NEW: real optimization algorithm)
├── soil_time_series.py           (NEW: time-series collection & aggregation)
├── i18n_manager.py               (NEW: i18n system)
├── ml_engine.py                  (existing)
├── .env.example                  (NEW: credentials template)
├── .env                          (local, not in git - created by you)
├── DATA/
│   ├── imd_credentials.py        (UPDATED: reads from .env)
│   └── imd_*.py                  (existing)
├── lang/
│   ├── en.json                   (NEW: English translations)
│   ├── hi.json                   (NEW: Hindi translations)
│   ├── pa.json, ta.json, ...     (NEW: 20 other languages)
├── soil_data/                    (NEW: will be created at runtime)
│   └── soil_YYYY-MM-DD.json      (time-series readings)
└── astra_node_v2/
    └── astra_node_v2.ino        (NEW: ESP32 firmware v2.0)
```

---

## 2. Setup Environment Variables

### Step 1: Create `.env` File

Copy `.env.example` to `.env`:

```bash
cp .env.example .env
```

### Step 2: Fill in Credentials

Edit `.env`:

```
IMD_EMAIL=your_imd_email@example.com
IMD_PASSWORD=your_imd_password
IMD_API_KEY=your_imd_api_key_from_console
DATAGOV_API_KEY=your_data_gov_in_api_key
PORT=8000
```

### Step 3: Add to `.gitignore`

Make sure `.env` is **never** committed:

```bash
echo ".env" >> .gitignore
```

---

## 3. Integrate v2.0 API Endpoints

### In `astra_backend.py`

#### Import v2.0 Module

At the top of the file (after existing imports):

```python
from astra_backend_v2_api import ASTRABackendV2
```

#### In `MasterASTRABackendHandler.do_POST()`

Add after the existing route handling (around line 1318):

```python
def do_POST(self):
    # ... existing code ...
    
    parsed_path = urllib.parse.urlparse(self.path).path

    # Initialize v2 API handler (singleton)
    if not hasattr(self, 'astra_v2'):
        self.astra_v2 = ASTRABackendV2(CROP_AGMARKNET_DATABASE)

    # ============ v2.0 API Routes ============
    if parsed_path == '/api/v2/soil/collect':
        res = self.astra_v2.handle_post_soil_collect(payload)
        
    elif parsed_path == '/api/v2/soil/time-series':
        res = self.astra_v2.handle_post_soil_timeseries(payload)
        
    elif parsed_path == '/api/v2/crops/recommend':
        res = self.astra_v2.handle_post_crops_recommend(payload)
    
    # ============ Existing v1 routes ============
    elif parsed_path == '/api/force-refresh':
        # ... existing code ...
    
    # ... rest of existing routes ...
```

#### In `MasterASTRABackendHandler.do_GET()`

Add after existing GET routes (around line 1300):

```python
def do_GET(self):
    # ... existing code ...
    
    parsed = urllib.parse.urlparse(self.path)
    path = parsed.path
    
    # Initialize v2 API handler
    if not hasattr(self, 'astra_v2'):
        self.astra_v2 = ASTRABackendV2(CROP_AGMARKNET_DATABASE)
    
    # ============ v2.0 API Routes ============
    if path == '/api/v2/languages':
        lang = urllib.parse.parse_qs(parsed.query).get('lang', ['en'])[0]
        res = self.astra_v2.handle_get_languages(lang)
        
    elif path.startswith('/api/v2/translations/'):
        lang = path.split('/')[-1]
        res = self.astra_v2.handle_get_translations(lang)
    
    # ============ Existing v1 routes ============
    elif path in ['/api/status', '/api/v1/system/status']:
        # ... existing code ...
    
    # ... rest of existing routes ...
```

---

## 4. Update ESP32 Firmware

### Upload New Firmware

1. **Install Arduino IDE** with ESP32 board support
2. **Copy** `astra_node_v2/astra_node_v2.ino` to your Arduino projects folder
3. **Update WiFi credentials** in the sketch:
   ```cpp
   const char* ssid = "YOUR_WIFI_SSID";
   const char* password = "YOUR_WIFI_PASSWORD";
   ```
4. **Install dependencies**:
   - ArduinoJson
   - DHT sensor library
   - DallasTemperature
   - OneWire
   - ESP32 BLE library (built-in)
5. **Compile & upload** to ESP32

### Features

- **30-minute sampling**: Collects soil data every 30 minutes
- **BLE GATT Server**: Advertise sensor data via Bluetooth Low Energy
- **WiFi + BLE**: Dual connectivity for robustness
- **Buffer management**: Stores up to 100 readings locally
- **NTP time sync**: Accurate timestamps
- **Reconnection logic**: Exponential backoff for failed connections

---

## 5. API Endpoints

### Soil Data Collection

**POST** `/api/v2/soil/collect`

Request:
```json
{
  "vwc_percent": 42.5,
  "soil_temp_c": 24.3,
  "ec_ppm": 950,
  "air_temp_c": 28.0,
  "humidity_percent": 62.0,
  "light_lux": 45000,
  "timestamp_unix": 1234567890
}
```

Response:
```json
{
  "status": "SUCCESS",
  "message": "Reading stored",
  "timestamp": 1234567890,
  "reading": {
    "vwc": 42.5,
    "temp": 24.3,
    "ec": 950.0
  }
}
```

### Soil Time-Series Statistics

**GET** `/api/v2/soil/time-series?days=7&lang=en`

Response:
```json
{
  "status": "SUCCESS",
  "data_quality": "VALID",
  "window_days": 7,
  "readings_count": 336,
  "aggregates": {
    "vwc": {
      "mean": 42.5,
      "std": 8.3,
      "min": 28.0,
      "max": 62.0
    },
    "temp": {
      "mean": 24.3,
      "std": 4.1,
      "min": 18.5,
      "max": 32.1
    },
    "ec": {
      "mean": 950.0,
      "std": 120.0,
      "min": 780.0,
      "max": 1200.0
    },
    "dry_down_rate_pct_per_day": 0.8,
    "temporal_stability": 0.85
  }
}
```

### Crop Recommendation

**POST** `/api/v2/crops/recommend`

Request:
```json
{
  "days": 7,
  "water_available_m3": 25000,
  "land_ha": 1.0,
  "lang": "en",
  "soil_npk": [80, 40, 40],
  "region_state": "Jammu and Kashmir",
  "region_district": "Jammu",
  "imd_forecast": [
    {"day_name": "Day 1", "t_max_c": 32, "rain_prob_percent": 20, "rain_volume_mm": 0}
  ]
}
```

Response:
```json
{
  "status": "SUCCESS",
  "timestamp": 1234567890,
  "soil_window_days": 7,
  "soil_statistics": {
    "vwc_mean": 42.5,
    "temp_mean": 24.3,
    "ec_mean": 950.0,
    "stability_score": 0.85
  },
  "recommendations": [
    {
      "rank": 1,
      "crop_name": "Wheat (गेहूं)",
      "score": 0.782,
      "confidence": 0.85,
      "predicted_yield_qtl_ha": 48.2,
      "market_price_rs_qtl": 2350,
      "expected_profit_rs_ha": 98500,
      "factors": {
        "soil_fitness": 0.88,
        "agronomic_fitness": 0.82,
        "market_fitness": 0.75,
        "weather_fitness": 0.80,
        "water_fitness": 0.78
      },
      "explanation": {
        "ph": "Soil pH 6.5 within optimal range (6.0-7.5)",
        "moisture": "Mean VWC 42.5% ideal for 45%±15%",
        "price_level": "Current ₹2350/qtl vs baseline ₹2275 (ratio 1.03)",
        "weather": "3 hot days, 1 rain events; risk penalty -0.02"
      }
    }
  ]
}
```

### Languages

**GET** `/api/v2/languages?lang=en`

Response:
```json
{
  "status": "SUCCESS",
  "languages": {
    "en": "English",
    "hi": "हिंदी (Hindi)",
    "pa": "ਪੰਜਾਬੀ (Punjabi)",
    ...
  },
  "rtl_languages": {
    "ur": true,
    "sd": true,
    "ks": true
  },
  "total_count": 22
}
```

### Translations

**GET** `/api/v2/translations/hi`

Response:
```json
{
  "status": "SUCCESS",
  "language": "hi",
  "direction": "ltr",
  "translations": {
    "app_name": "ASTRA SoilSense",
    "setup.welcome_title": "ASTRA SoilSense में आपका स्वागत है",
    "dashboard.soil_moisture": "मिट्टी की नमी",
    ...
  },
  "count": 127
}
```

---

## 6. Frontend Integration (HTML/JavaScript)

### Load Translations in `Core_UI.html`

Add to the `<head>`:

```html
<script>
// Global i18n state
let currentLang = localStorage.getItem('astra_lang') || 'en';
let translations = {};

// Fetch translations on page load
async function initI18n() {
  try {
    const response = await fetch(`/api/v2/translations/${currentLang}`);
    const data = await response.json();
    if (data.status === 'SUCCESS') {
      translations = data.translations;
      document.documentElement.lang = currentLang;
      document.documentElement.dir = data.direction === 'rtl' ? 'rtl' : 'ltr';
      // Apply translations to all data-i18n attributes
      document.querySelectorAll('[data-i18n]').forEach(el => {
        const key = el.getAttribute('data-i18n');
        if (translations[key]) {
          el.textContent = translations[key];
        }
      });
    }
  } catch (e) {
    console.error('Failed to load translations:', e);
  }
}

// Translation helper function
function t(key, defaultText = key) {
  return translations[key] || defaultText;
}

// Call on page load
document.addEventListener('DOMContentLoaded', initI18n);

// Language switcher
async function switchLanguage(lang) {
  currentLang = lang;
  localStorage.setItem('astra_lang', lang);
  await initI18n();
}
</script>
```

### Update HTML Elements

Replace hardcoded strings with data attributes:

**Before:**
```html
<h1>Welcome to ASTRA SoilSense</h1>
```

**After:**
```html
<h1 data-i18n="setup.welcome_title">Welcome to ASTRA SoilSense</h1>
```

### Language Selector

```html
<select id="lang-select" onchange="switchLanguage(this.value)">
  <option value="en">English</option>
  <option value="hi">हिंदी</option>
  <option value="pa">ਪੰਜਾਬੀ</option>
  <!-- ...etc... -->
</select>
```

---

## 7. Crop Recommendation Workflow

### Step 1: Collect Data

Device sends readings every 30 minutes:
```
Device → POST /api/v2/soil/collect
```

### Step 2: Aggregate Over N Days

Fetch stats after 1-7 days:
```
Frontend → GET /api/v2/soil/time-series?days=7
```

### Step 3: Get Recommendations

Based on aggregates + market + weather:
```
Frontend → POST /api/v2/crops/recommend
Response: Top 5 crops with confidence scores
```

---

## 8. Security Checklist

- ✓ Move all API keys to `.env`
- ✓ Add `.env` to `.gitignore`
- ✓ Rotate IMD password immediately
- ✓ Never commit credentials to git
- ✓ Use HTTPS in production
- ✓ Add rate limiting to sensitive endpoints
- ✓ Implement input validation on all endpoints

---

## 9. Testing

### Test Crop Optimizer

```bash
python crop_optimizer.py
```

Expected output: Top 5 crop recommendations with factor breakdowns

### Test Soil Time-Series

```bash
python soil_time_series.py
```

Creates `soil_data/` directory with mock readings

### Test i18n

```bash
python i18n_manager.py
```

Lists all 22 supported languages

### Test Backend API

```bash
python astra_backend.py
```

Server runs on port 8000. Test endpoints:

```bash
# Get languages
curl http://localhost:8000/api/v2/languages

# Get Hindi translations
curl http://localhost:8000/api/v2/translations/hi

# Submit a soil reading
curl -X POST http://localhost:8000/api/v2/soil/collect \
  -H "Content-Type: application/json" \
  -d '{"vwc_percent": 42.5, "soil_temp_c": 24.3, "ec_ppm": 950}'
```

---

## 10. Troubleshooting

### "ModuleNotFoundError: No module named 'numpy'"

```bash
pip install numpy pandas scikit-learn
```

### ".env file not found"

Create `.env` from `.env.example`:
```bash
cp .env.example .env
```

### "Missing IMD credentials"

Set environment variables:
```bash
export IMD_EMAIL="your_email"
export IMD_PASSWORD="your_password"
export IMD_API_KEY="your_key"
```

### Soil data not persisting

Check directory permissions:
```bash
chmod -R 755 soil_data/
```

### BLE not connecting

On ESP32:
- Check that `setup.h` includes WiFi library
- Ensure BLEDevice.h is properly included
- Verify ESP32 board support in Arduino IDE

---

## 11. Performance Notes

- Crop optimizer: ~100ms for 17 crops
- Soil aggregation: ~50ms for 7 days of data
- i18n lookup: <1ms per translation
- Backend memory: ~50MB at idle

---

## 12. Future Enhancements

- [ ] Database backend (SQLite/PostgreSQL) instead of JSON files
- [ ] Real-time WebSocket notifications for advisories
- [ ] Mobile app (React Native)
- [ ] Drone imagery integration for field analysis
- [ ] IoT gateway for connecting multiple sensors
- [ ] SMS alerts for critical advisories
- [ ] Integration with government e-NAM platform

---

**Last Updated:** August 2026  
**Version:** 2.0.0  
**Author:** Rahas Sharma, NCSC 2026-27
