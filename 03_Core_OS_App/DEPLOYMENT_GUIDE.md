# ASTRA v2.0 - Production Deployment Guide

## 🎯 System Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                      ASTRA System v2.0                          │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  1. HARDWARE LAYER (Arduino UNO R4 Wi-Fi)                      │
│     ├─ Soil Moisture (A0)                                      │
│     ├─ TDS/EC (A1)                                             │
│     ├─ DS18B20 Soil Temp (Pin 2)                               │
│     ├─ DHT22 Air Temp/Humidity (Pin 3)                         │
│     └─ Optional: Light sensor (A2)                             │
│                                                                 │
│  2. BLE STREAMING (LIVE DATA - every 1-2 seconds)              │
│     ├─ Characteristic 1: VWC %                                 │
│     ├─ Characteristic 2: Soil Temp °C                          │
│     ├─ Characteristic 3: EC ppm                                │
│     └─ Characteristic 4: Humidity %                            │
│                                                                 │
│  3. SNAPSHOT RECORDING (every 30 minutes)                      │
│     ├─ HTML records live BLE values                            │
│     ├─ Creates 30-min snapshot locally                         │
│     └─ After 25 snapshots (12.5 hrs): POST to Python           │
│                                                                 │
│  4. PYTHON BACKEND (Decision Hub)                              │
│     ├─ Receives 25 snapshots from HTML                         │
│     ├─ Computes soil statistics                                │
│     ├─ Runs multi-factor crop optimizer                        │
│     └─ Returns ranked recommendations (5 crops)                │
│                                                                 │
│  5. CROP RECOMMENDATIONS                                       │
│     ├─ Multi-factor weighted scoring:                          │
│     │  • Soil Fitness (25%) - VWC, Temperature, EC, Stability │
│     │  • Agronomic (20%) - NPK availability                    │
│     │  • Market (20%) - Prices & demand                        │
│     │  • Weather (15%) - IMD forecast alignment                │
│     │  • Water (20%) - Irrigation availability                 │
│     └─ Returns confidence score + profit projection            │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

---

## 📋 Installation & Setup

### Prerequisites
- Arduino UNO R4 Wi-Fi (not ESP32)
- Sensors: Moisture, TDS, DS18B20, DHT22
- Python 3.8+ with Flask
- WiFi network (for Python backend)

### Step 1: Upload Arduino Firmware

```bash
# File: astra_node_uno_r4_ble_PRODUCTION.ino

# In Arduino IDE:
1. Tools > Board > Arduino UNO R4 WiFi
2. Tools > Port > /dev/cu.usbmodem* (macOS/Linux) or COM* (Windows)
3. Sketch > Upload

# Verify upload success:
- Serial Monitor should show:
  ╔════════════════════════════════════════════════════════╗
  ║  ASTRA Node v2.0 - UNO R4 BLE LIVE STREAMING         ║
  ╚════════════════════════════════════════════════════════╝
  [SENSORS] Initialized
  [BLE] ✅ GATT server started, advertising as ASTRA-UNO-R4
  ✅ SYSTEM READY
```

**Key Features:**
- **Live BLE Push**: Every 1-2 seconds, sends sensor values to HTML
- **30-min Snapshots**: Full reading recorded every 30 minutes
- **Extended Kalman Filter**: Noise reduction on moisture data
- **Local Buffer**: Stores up to 100 readings (~3 days)

**Testing:**
```bash
# In Serial Monitor (115200 baud):

# Check status:
STATUS
# Expected output: {"readings_buffered":5,"current_vwc":42.5,"current_temp":24.3}

# Every 30 minutes you'll see:
{"node_id":"ASTRA-UNO-R4-01","timestamp_unix":1693497000,"ekf_moisture":42.5,"soil_temp":24.3,"air_temp":28.2,"humidity":62.0,"tds":950,"light_lux":5000,"buffer_size":5}
```

---

### Step 2: Start Python Backend

```bash
# Install dependencies
pip install flask flask-cors

# Run server
python3 astra_backend_v2_PRODUCTION.py

# Expected output:
╔════════════════════════════════════════════════════════╗
║  ASTRA Backend v2.0 - Production Ready               ║
║  Multi-Factor Crop Optimization Engine                ║
╚════════════════════════════════════════════════════════╝

📊 Endpoints:
   POST   /api/v2/soil/collect          (Store reading)
   GET    /api/v2/soil/time-series      (Get aggregates)
   POST   /api/v2/crops/recommend       (Get recommendations)
   GET    /api/v2/languages             (List languages)
   GET    /api/v2/status                (System status)
   POST   /api/v2/reset                 (Reset counter)
   GET    /api/v2/health                (Health check)

🚀 Starting server on http://localhost:5000
```

**Firewall Setup:**
- Allow port 5000 on your machine
- Update HTML backend URL if running on different IP

---

### Step 3: Open HTML Frontend

```bash
# Open in web browser:
file:///path/to/Core_UI.html

# Or serve via HTTP:
python3 -m http.server 8000
# Then: http://localhost:8000/Core_UI.html
```

**Expected UI:**
- Connection status indicator
- Live sensor values updating every 1-2 seconds
- Progress ring: "X/25 readings collected"
- After 25 readings → "Get Crop Recommendations" button enabled

---

## 🔄 Workflow: 25 Readings (12.5 Hours)

### Timeline

```
T=0 min
├─ Arduino boots, starts BLE advertising
├─ HTML connects via BLE
└─ Live sensor values appear in dashboard

T=30 min (1st Snapshot)
├─ Arduino records full sensor reading
├─ HTML detects 30-min tick
├─ Progress: 1/25 readings
└─ Local buffer: 1 reading stored

T=60 min (2nd Snapshot)
├─ Arduino records 2nd reading
├─ HTML records 2nd snapshot
├─ Progress: 2/25 readings
└─ Continues every 30 min...

T=375 min (12.5 hours, 25th Snapshot)
├─ HTML detects 25 readings reached
├─ Progress ring: 25/25 COMPLETE ✅
├─ "Get Crop Recommendations" button ENABLED
└─ User clicks button → POST to Python

T=376 min
├─ Python receives all 25 snapshots
├─ Computes soil statistics:
│  • VWC mean/std
│  • Temperature stability
│  • EC levels
│  • Dry-down rate (water loss per day)
│  • Temporal stability (0-1)
├─ Runs optimizer for 5 crops
│  • Rice, Wheat, Maize, Potato, Tomato
└─ Returns top recommendations

T=377 min
├─ HTML displays recommendations:
│  1. Crop name + confidence
│  2. Predicted yield & profit
│  3. Factor breakdown (5 scores)
│  4. Explanation text
└─ System ready for next 25-reading cycle
```

---

## 📊 API Endpoints

### 1. Store Single Reading
```bash
POST /api/v2/soil/collect

Request:
{
  "vwc_percent": 42.5,
  "soil_temp_c": 24.3,
  "ec_ppm": 950,
  "air_temp_c": 28.0,
  "humidity_percent": 62.0,
  "light_lux": 45000,
  "timestamp_unix": 1693497000  (optional)
}

Response:
{
  "status": "SUCCESS",
  "readings_collected": 1,
  "ready_for_analysis": false,
  "timestamp": 1693497000
}
```

### 2. Get Time-Series Aggregates
```bash
GET /api/v2/soil/time-series?days=1

Response:
{
  "status": "SUCCESS",
  "window_days": 1,
  "readings_count": 25,
  "aggregates": {
    "vwc": {"mean": 42.5, "std": 3.2, "min": 38.1, "max": 48.9},
    "temp": {"mean": 24.3, "std": 1.5, "min": 22.1, "max": 26.8},
    "ec": {"mean": 950, "std": 120, "min": 800, "max": 1150},
    "dry_down_rate_pct_per_day": -0.5,
    "temporal_stability": 0.85
  }
}
```

### 3. Get Crop Recommendations
```bash
POST /api/v2/crops/recommend

Request:
{
  "days": 1,
  "water_available_m3": 25000,
  "land_ha": 1.0,
  "soil_npk": [80, 40, 40],
  "region_state": "Jammu and Kashmir",
  "region_district": "Jammu"
}

Response:
{
  "status": "SUCCESS",
  "recommendations": [
    {
      "rank": 1,
      "crop_name": "Rice",
      "score": 0.842,
      "confidence": 0.90,
      "predicted_yield_qtl_ha": 50.0,
      "market_price_rs_qtl": 2100,
      "expected_profit_rs_ha": 90000,
      "factors": {
        "soil_fitness": 0.88,
        "agronomic_fitness": 0.85,
        "market_fitness": 0.80,
        "weather_fitness": 0.75,
        "water_fitness": 0.92
      },
      "explanation": "Soil conditions optimal. Market stable..."
    },
    {...},  // 4 more crops
  ],
  "message": "✅ Analysis complete. Recommended: Rice"
}
```

### 4. System Status
```bash
GET /api/v2/status

Response:
{
  "status": "OK",
  "readings_collected": 12,
  "readings_target": 25,
  "ready_for_analysis": false,
  "percentage_complete": 48.0,
  "timestamp": "2023-08-31T15:30:45.123Z"
}
```

### 5. Get Languages
```bash
GET /api/v2/languages

Response:
{
  "status": "SUCCESS",
  "languages": {
    "en": "English",
    "hi": "हिन्दी (Hindi)",
    "ur": "اردو (Urdu)",
    ...15 more languages
  },
  "rtl_languages": ["ur", "ks", "sd"],
  "total_count": 22
}
```

---

## 🔧 Production Configuration

### Arduino Settings (in .ino file)

```cpp
// Line 68-69: WiFi Credentials (optional, for future backend upload)
const char* ssid = "YOUR_WIFI_SSID";
const char* password = "YOUR_WIFI_PASSWORD";

// Pin Configuration (lines 92-95)
#define PIN_SOIL_MOISTURE A0      // Capacitive sensor
#define PIN_TDS A1                // TDS/EC sensor
#define PIN_DS18B20 2             // Temperature
#define PIN_DHT 3                 // Temp + Humidity

// Calibration (lines 105-106)
const int MOISTURE_AIR_RAW = 650;      // ADC reading in air
const int MOISTURE_WATER_RAW = 300;    // ADC reading in water

// Timing (lines 157-158)
const unsigned long SAMPLE_INTERVAL_MS = 30 * 60 * 1000;  // 30 minutes
const unsigned long LIVE_PUSH_INTERVAL_MS = 1500;         // 1.5 seconds
```

### Python Settings (in backend .py file)

```python
# Line 584-586: Server configuration
if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=False)

# Data directory
db = SoilTimeSeriesDB("soil_data")  # Creates soil_data/ folder
```

### HTML Settings (in Core_UI.html)

```javascript
// Line ~150: Backend URL
const BACKEND_URL = 'http://localhost:5000';

// Line ~200: BLE Service UUIDs (must match Arduino)
const SERVICE_UUID = '12345678-1234-5678-1234-567812345678';
const VWC_CHAR_UUID = '12345678-1234-5678-1234-567812345679';
const TEMP_CHAR_UUID = '12345678-1234-5678-1234-56781234567a';
const EC_CHAR_UUID = '12345678-1234-5678-1234-56781234567b';
const HUMIDITY_CHAR_UUID = '12345678-1234-5678-1234-56781234567c';
```

---

## 🚨 Troubleshooting

### Problem 1: Arduino Serial Monitor Blank

**Causes:**
1. Upload failed
2. Wrong board selected
3. Firmware not running

**Solutions:**
```
1. Check Tools > Board = "Arduino UNO R4 WiFi"
2. Check Tools > Port = correct USB port
3. Verify upload message says "Done uploading"
4. Press RESET button on board
5. Wait 5 seconds for startup
6. If still blank: reinstall Arduino_BLE library
```

### Problem 2: HTML Can't Connect to Arduino

**Symptoms:**
- "Connecting..." shows forever
- Error: "Failed to find service"

**Solutions:**
```
1. Verify Arduino Serial Monitor shows:
   [BLE] ✅ GATT server started
   
2. Check BLE Service UUID matches:
   Arduino: 12345678-1234-5678-1234-567812345678
   HTML:    12345678-1234-5678-1234-567812345678
   
3. Move phone/laptop closer (< 5 meters)
4. Clear browser cache (Ctrl+Shift+Delete)
5. Disable other Bluetooth devices
6. Restart Arduino and try again
```

### Problem 3: Live Values Not Updating

**Symptoms:**
- Connected to Arduino but dashboard shows zeros

**Solutions:**
```
1. Check sensor wiring:
   - A0: Moisture sensor (insert into soil)
   - A1: TDS sensor (submerge briefly to test)
   - Pin 2: DS18B20 (touch to measure temp)
   - Pin 3: DHT22 (should read ambient)
   
2. Verify BLE characteristics:
   Serial Monitor should show every 1-2 seconds:
   [BLE] 📡 Live: VWC=42.5% Temp=24.3°C EC=950ppm
   
3. Check HTML console (F12 > Console):
   Look for BLE read errors
   
4. Try refreshing HTML page
```

### Problem 4: Python Backend Not Receiving Data

**Symptoms:**
- Status shows 0/25 readings collected
- HTML shows "Failed to send to backend"

**Solutions:**
```
1. Verify Python is running:
   Terminal should show "Starting server on http://localhost:5000"
   
2. Check backend URL in HTML:
   BACKEND_URL = 'http://localhost:5000'
   Must match Python port
   
3. Test endpoint with curl:
   curl -X GET http://localhost:5000/api/v2/health
   Should return: {"status": "OK", ...}
   
4. Check Python has Flask installed:
   pip install flask flask-cors
   
5. Allow port 5000 in firewall
```

### Problem 5: After 25 Readings, No Recommendations

**Symptoms:**
- Status shows 25/25 but recommendations button disabled
- Error: "Insufficient data"

**Solutions:**
```
1. Check Python backend logs:
   Terminal should show readings being POSTed
   
2. Verify soil_data/ folder has JSON files:
   ls soil_data/
   Should see soil_YYYY-MM-DD.json files
   
3. Check reading quality:
   GET /api/v2/soil/time-series?days=1
   Should return aggregates with valid numbers
   
4. If still stuck, reset counter:
   POST /api/v2/reset
   Then start collection again
```

---

## ✅ Production Checklist

- [ ] Arduino firmware uploaded and running
- [ ] Serial Monitor shows BLE initialization success
- [ ] Python backend running on localhost:5000
- [ ] HTML file opened in web browser
- [ ] BLE connection established (live values appearing)
- [ ] First 30-min snapshot recorded (1/25)
- [ ] Data file created: soil_data/soil_YYYY-MM-DD.json
- [ ] Python receiving POST from HTML every 30 min
- [ ] Status endpoint shows incrementing counter
- [ ] After 12.5 hours: 25/25 readings complete
- [ ] Crop recommendations returned and displayed
- [ ] Confidence scores between 0.7-0.95
- [ ] Expected profit calculation correct
- [ ] All 5 crops ranked properly

---

## 📝 Key Files

| File | Purpose | Size |
|------|---------|------|
| `astra_node_uno_r4_ble_PRODUCTION.ino` | Arduino firmware with live BLE streaming | 400 lines |
| `astra_backend_v2_PRODUCTION.py` | Python decision hub & crop optimizer | 600 lines |
| `Core_UI.html` | Web frontend with BLE connection | 3000 lines |
| `soil_data/soil_YYYY-MM-DD.json` | Daily readings storage | Auto-created |

---

## 🎓 Learning Resources

**Arduino:**
- [UNO R4 Wi-Fi Docs](https://docs.arduino.cc/hardware/uno-r4-wifi)
- [ArduinoBLE Library](https://www.arduino.cc/reference/en/libraries/arduinoble/)
- Extended Kalman Filter: See comments in .ino file

**Python:**
- Flask: [flask.palletsprojects.com](https://flask.palletsprojects.com)
- CORS: `pip install flask-cors`
- Crop optimizer algorithm: See RealCropOptimizer class

**BLE:**
- UUIDs: Change if needed, but update both Arduino & HTML
- Characteristic data types: All float32 for sensor values
- Notifications: Sent automatically by Arduino

---

## 📞 Support

**Arduino Issues:**
- Check [Arduino Forum](https://forum.arduino.cc)
- Verify [UNO R4 Pinout](https://www.arduino.cc/en/products/uno-r4-wifi)

**Python Backend:**
- Flask documentation: https://flask.palletsprojects.com
- Check error logs in terminal

**BLE Issues:**
- Verify UUIDs match across Arduino & HTML
- Check phone/laptop Bluetooth is enabled
- Try different device (phone vs laptop)

---

**Version:** ASTRA v2.0 Production  
**Last Updated:** 2026-08-31  
**Status:** ✅ Ready for Deployment
