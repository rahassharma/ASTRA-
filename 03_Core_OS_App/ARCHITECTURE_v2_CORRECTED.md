# ASTRA v2.0 — CORRECTED ARCHITECTURE

## ✅ Python as Data Hub (Fixed)

**Previous (WRONG):**
```
Arduino → HTML (collects) → Python (analyzes)
              ↑ Data responsibility in wrong place
```

**Now (CORRECT):**
```
Arduino (BLE PERIPHERAL)
    ↓
Python (BLE CENTRAL) ← **ALL data collection here**
    ├─ Reads BLE characteristics (live)
    ├─ Stores 30-min snapshots
    ├─ Counts to 25 readings (12.5 hours)
    ├─ Analyzes & returns recommendations
    └─ REST API for results
    
HTML (DISPLAY ONLY) ← just renders what Python sends
    ├─ Polls Python for live values
    ├─ Shows progress ring
    └─ Displays crop recommendations
```

---

## 🚀 Setup (Three Components)

### 1. ARDUINO (No changes)
```bash
# File: astra_node_uno_r4_ble_PRODUCTION.ino
# Upload as-is to UNO R4 Wi-Fi
```

**What it does:**
- BLE GATT server advertising 4 characteristics (VWC, Temp, EC, Humidity)
- Live updates every 1-2 seconds
- 30-min snapshot JSON to Serial Monitor

---

### 2. PYTHON BACKEND (Data Hub)
```bash
# Install dependencies:
pip install flask flask-cors bleak

# Run:
python3 astra_backend.py
```

**Automatic at startup:**
1. Scans for "ASTRA-UNO-R4" BLE device
2. Connects as BLE Central (consumer)
3. Reads all 4 characteristics continuously
4. Every 30 minutes: stores snapshot to `soil_data/soil_YYYY-MM-DD.json`
5. Tracks count toward 25 readings
6. After 25 readings: analyzes with crop optimizer
7. Returns rankings via `/api/v2/crops/recommend`

**REST Endpoints:**
```
GET  /api/v2/status         → {readings_collected, percentage, ready}
POST /api/v2/crops/recommend → {recommendations: [...top 5 crops]}
GET  /api/v2/languages      → {languages, rtl_languages}
GET  /api/v2/health         → {status, version}
```

---

### 3. HTML FRONTEND (Display Only)
```bash
# File: Core_UI_v2_DisplayOnly.html
# Open in browser: file:///path/to/Core_UI_v2_DisplayOnly.html
# OR serve: python3 -m http.server 8000
```

**What it does:**
- Polls Python every 5 seconds
- Shows live sensor values (from Python, not BLE)
- Shows progress ring (X/25 readings)
- When 25 readings ready: enable "Analyze" button
- Click button → POST to Python → display recommendations

**No data collection logic. Pure display layer.**

---

## 📊 Data Flow Timeline

```
T=0 min: Python boots
├─ Scans for ASTRA-UNO-R4
├─ Connects via BLE (Central mode)
└─ Starts reading loop (every 2 sec)

T=0 sec: HTML loads
├─ Polls Python /api/v2/status
├─ Shows "0/25 readings"
└─ Button disabled

T=30 min: 1st Snapshot
├─ Python: Stores SoilReading to JSON
├─ Python: readings_count = 1
├─ HTML: Polls → Shows "1/25 (4%)"
└─ Python: Continues reading every 2 sec

T=60 min: 2nd Snapshot
└─ Same as above, now "2/25 (8%)"

... (every 30 min) ...

T=375 min (12.5 hours): 25th Snapshot
├─ Python: readings_count = 25
├─ HTML: Polls → Shows "25/25 (100%)"
├─ HTML: Button ENABLED "✓ Get Crop Recommendations"
└─ User clicks button

T=376 min: Analysis
├─ HTML: POST /api/v2/crops/recommend
├─ Python: 
│   ├─ Read all 25 from soil_data/
│   ├─ Aggregate statistics
│   ├─ Score 5 crops (multi-factor)
│   └─ Return top 5
│
├─ HTML: Render recommendations
└─ Display: Rice (93.6% score, ₹90k/ha profit), Wheat, Maize, etc.
```

---

## 🔧 Key Components

### Python: BLEConnectionManager
```python
- Scans for "ASTRA-UNO-R4"
- Connects as BLE Central
- Reads VWC, Temp, EC, Humidity characteristics
- Every 30 min: SoilReading → soil_db.add_reading()
- readings_tracker['count'] increments
```

### Python: SoilTimeSeriesDB
```python
- Stores readings to: soil_data/soil_YYYY-MM-DD.json
- Format: [{"timestamp_unix": ..., "vwc_percent": ..., ...}]
```

### Python: RealCropOptimizer
```python
- After 25 readings collected
- Aggregates statistics (mean, std, dry-down rate, stability)
- Scores 5 crops:
  • Soil Fitness (25%) — VWC, Temp, EC, Stability
  • Agronomic (20%) — NPK levels
  • Market (20%) — Prices, demand
  • Weather (15%) — IMD forecast
  • Water (20%) — Irrigation availability
- Returns top crops with confidence + profit
```

### HTML: Display Dashboard
```javascript
- setInterval(() => fetch('/api/v2/status'), 5000)
- Updates progress ring, sensor values
- When count >= 25: enable analyze button
- Click → analyze() → fetch('/api/v2/crops/recommend')
- Render recommendations with 5 factor breakdown
```

---

## ✅ Production Checklist

**Setup:**
- [ ] Arduino firmware uploaded
- [ ] `pip install flask flask-cors bleak`
- [ ] Python backend running on port 8000
- [ ] HTML file served or opened locally

**Verification:**
- [ ] Arduino Serial Monitor shows startup messages
- [ ] Python console shows: "[BLE] Found ASTRA device"
- [ ] Python console shows: "[BLE] Connected to ..."
- [ ] Python console shows: "[DATA] Snapshot 1/25 stored" (every 30 min)
- [ ] HTML dashboard loads
- [ ] HTML shows connected status (green dot)
- [ ] HTML shows progress ring incrementing every 30 min
- [ ] After 12.5 hours: HTML button enabled
- [ ] Click button → see crop recommendations

---

## 🐛 Troubleshooting

**BLE Connection Failed:**
```
Error: bleak module not found
Fix: pip install bleak

Error: ASTRA-UNO-R4 not found
Fix: 
1. Check Arduino Serial Monitor (should show BLE startup)
2. Verify board is "Arduino UNO R4 WiFi"
3. Restart Arduino (press RESET button)
4. Restart Python backend
```

**HTML not updating:**
```
Error: Backend offline
Fix: Check Python is running on port 8000
    curl http://localhost:8000/api/v2/health

Error: Shows 0/25 readings
Fix: Python collection may be running but not yet saved first snapshot
     Wait 30 minutes for first snapshot
```

**Python not collecting:**
```
Check logs:
- [BLE] Found ASTRA device: ... ✓
- [BLE] Connected to ... ✓
- [DATA] Snapshot 1/25 stored ✓ (every 30 min)

If stuck at [BLE] Scan error:
- Restart Python
- Move computer closer to Arduino (<5m)
- Check other Bluetooth devices aren't interfering
```

---

## 📁 Files

| File | Purpose |
|------|---------|
| `astra_backend.py` | **Main backend** — BLE connection + data collection + analysis |
| `astra_node_uno_r4_ble_PRODUCTION.ino` | **Arduino firmware** — BLE server, sensor reading |
| `Core_UI_v2_DisplayOnly.html` | **Display dashboard** — Polls Python, shows progress + recommendations |
| `soil_data/soil_YYYY-MM-DD.json` | **Data store** — Auto-created daily files with readings |

---

## 🎯 Architecture Summary

| Component | Role | Data Responsibility |
|-----------|------|---------------------|
| Arduino | Sensor reader | ✓ Sends raw data |
| Python | **Data Hub** | ✓ Collects, stores, analyzes |
| HTML | Display layer | ✗ No data logic |

**Python is the single source of truth for all data.**

---

**Version:** ASTRA v2.0 Corrected  
**Date:** 2026-08-31  
**Status:** ✅ Production Ready
