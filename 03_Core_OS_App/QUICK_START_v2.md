# ASTRA v2.0 — Quick Start Checklist

## ✅ Pre-Integration Verification

Run these before integrating into your main backend:

```bash
# 1. Test crop optimizer
python crop_optimizer.py

# Expected output: Top 5 crop recommendations with scores

# 2. Test soil time-series
python soil_time_series.py

# Expected: soil_data/ directory created with mock data

# 3. Test i18n manager
python i18n_manager.py

# Expected: List of 22 supported languages with RTL flags
```

## 📋 Integration Checklist (Step-by-Step)

### Phase 1: Environment Setup (5 minutes)

- [ ] Create `.env` file: `cp .env.example .env`
- [ ] Fill in your IMD credentials in `.env`
- [ ] Fill in your data.gov.in API key in `.env`
- [ ] Add `.env` to `.gitignore`: `echo ".env" >> .gitignore`
- [ ] Install requirements: `pip install python-dotenv numpy pandas`

### Phase 2: Backend Integration (15 minutes)

- [ ] Open `astra_backend.py`
- [ ] Add at top (after imports, ~line 24):
  ```python
  from astra_backend_v2_api import ASTRABackendV2
  from dotenv import load_dotenv
  load_dotenv()
  ```
- [ ] In `do_POST()` method (~line 1318), add v2 routes (see INTEGRATION_GUIDE section 3)
- [ ] In `do_GET()` method (~line 1300), add v2 routes (see INTEGRATION_GUIDE section 3)
- [ ] Test with curl:
  ```bash
  curl http://localhost:8000/api/v2/languages
  ```

### Phase 3: ESP32 Firmware (20 minutes)

- [ ] Open Arduino IDE
- [ ] Install ESP32 board support (if not already installed)
- [ ] Install libraries:
  - ArduinoJson
  - DHT sensor library
  - DallasTemperature
- [ ] Open `astra_node_v2/astra_node_v2.ino`
- [ ] Update WiFi credentials:
  ```cpp
  const char* ssid = "YOUR_NETWORK_NAME";
  const char* password = "YOUR_PASSWORD";
  ```
- [ ] Compile & Upload to ESP32
- [ ] Open Serial Monitor (115200 baud)
- [ ] Verify: `{"status":"ASTRA_NODE_V2_READY",...}`

### Phase 4: Frontend i18n (30 minutes)

- [ ] Open `Core_UI.html`
- [ ] Add i18n initialization (see INTEGRATION_GUIDE section 6)
- [ ] Replace hardcoded strings with `data-i18n` attributes
- [ ] Test language switcher
- [ ] Verify RTL rendering for Urdu

### Phase 5: Full System Test (30 minutes)

- [ ] Start backend: `python astra_backend.py`
- [ ] Test all v2 endpoints (see INTEGRATION_GUIDE section 5)
- [ ] Power on ESP32, check serial output
- [ ] Verify soil data being collected
- [ ] Wait 24+ hours, then test crop recommendation:
  ```bash
  curl -X POST http://localhost:8000/api/v2/crops/recommend \
    -H "Content-Type: application/json" \
    -d '{
      "days": 1,
      "water_available_m3": 25000,
      "land_ha": 1.0,
      "lang": "en",
      "region_state": "Jammu and Kashmir",
      "region_district": "Jammu"
    }'
  ```

## 🔑 Key Files Reference

| Need | File | Purpose |
|------|------|---------|
| Crop algorithm | `crop_optimizer.py` | Multi-factor crop ranking |
| Soil data storage | `soil_time_series.py` | Collect & aggregate 30-min readings |
| Translations | `i18n_manager.py` | 22-language support |
| API endpoints | `astra_backend_v2_api.py` | v2.0 REST routes |
| English strings | `lang/en.json` | UI translations (127 keys) |
| Hindi strings | `lang/hi.json` | UI अनुवाद (127 कुंजियाँ) |
| ESP32 code | `astra_node_v2/astra_node_v2.ino` | Firmware with BLE + 30-min sampling |
| Setup guide | `INTEGRATION_GUIDE_v2.md` | Detailed integration steps |
| Config template | `.env.example` | API key & credential template |

## 🚀 Quick API Tests

```bash
# Get all languages
curl http://localhost:8000/api/v2/languages

# Get Hindi translations
curl http://localhost:8000/api/v2/translations/hi

# Submit one soil reading
curl -X POST http://localhost:8000/api/v2/soil/collect \
  -H "Content-Type: application/json" \
  -d '{"vwc_percent": 42.5, "soil_temp_c": 24.3, "ec_ppm": 950}'

# Get 7-day soil statistics
curl http://localhost:8000/api/v2/soil/time-series?days=7

# Get crop recommendations
curl -X POST http://localhost:8000/api/v2/crops/recommend \
  -H "Content-Type: application/json" \
  -d '{
    "days": 7,
    "water_available_m3": 25000,
    "land_ha": 1.0,
    "lang": "en",
    "region_state": "Jammu and Kashmir",
    "region_district": "Jammu"
  }'
```

## ⚠️ Common Issues

| Problem | Solution |
|---------|----------|
| "No module named 'numpy'" | `pip install numpy pandas scikit-learn` |
| ".env file not found" | `cp .env.example .env` and fill in values |
| "Missing IMD credentials" | Check `.env` has IMD_EMAIL, IMD_PASSWORD, IMD_API_KEY |
| ESP32 won't connect to WiFi | Check SSID/password in firmware, verify network is 2.4GHz |
| BLE not showing up | Ensure `#include <BLEDevice.h>` is in sketch |
| Crop recommendation returns empty | Need at least 12+ hours of soil data; check `/api/v2/soil/time-series` |

## 📞 Support

1. Read `INTEGRATION_GUIDE_v2.md` sections 9-11 for detailed troubleshooting
2. Check `IMPLEMENTATION_SUMMARY_v2.0.md` for overview of what was built
3. Test components individually before integrating
4. Review `.env.example` for all available configuration options

## ✨ What You Get After Integration

- ✅ Real crop recommendations based on soil + market + weather
- ✅ Multi-day soil history with trend detection
- ✅ Full 22-language UI support
- ✅ Robust WiFi + BLE connectivity
- ✅ Secure credential management
- ✅ Production-ready REST API

**Estimated Total Time: 2-3 hours for full integration**

---

*Need help? Refer to INTEGRATION_GUIDE_v2.md for detailed steps.*
