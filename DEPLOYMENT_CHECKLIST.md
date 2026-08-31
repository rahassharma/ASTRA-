# ASTRA v2.0 — Deployment Checklist & Troubleshooting

## ⚠️ CRITICAL FIX APPLIED
**Issue:** BLE connection was failing silently on Render because `bleak` was not in `requirements.txt`
**Status:** ✅ FIXED — bleak, flask, flask-cors, python-dotenv added to requirements.txt

---

## 🚀 Deployment Steps

### Step 1: Update Requirements (CRITICAL)
```bash
# Ensure you're in 03_Core_OS_App directory
cd 03_Core_OS_App

# requirements.txt should now contain:
# - numpy, pandas, scikit-learn, statsmodels (ML)
# - flask, flask-cors (web server)
# - bleak (BLE central client) ← THIS WAS MISSING
# - python-dotenv (.env support)

# On Render: Git push triggers automatic: pip install -r requirements.txt
git add requirements.txt
git commit -m "Add missing bleak, flask, flask-cors, python-dotenv"
git push
```

### Step 2: Arduino Setup (No Changes Needed)
```bash
# Upload astra_node_uno_r4_ble_PRODUCTION.ino to UNO R4 Wi-Fi
# - Open Arduino IDE
# - Select Board: Arduino UNO R4 WiFi
# - Select Port: /dev/cu.usbmodem... (Mac) or COM... (Windows)
# - Sketch → Upload
# - Check Serial Monitor for startup messages (should show BLE init)
```

### Step 3: Python Backend on Render
```bash
# Your build.sh should call:
pip install -r 03_Core_OS_App/requirements.txt
python3 03_Core_OS_App/astra_backend.py

# Expected Render logs on startup:
# [BLE] ⭐ START: Initializing BLE collection...
# [BLE] ✓ Bleak library available, creating manager...
# [BLE] 📌 Creating daemon thread...
# [BLE] ✅ Collection thread started (thread=ASTRA-BLE-Collector, daemon=True)
# [BLE] 🔧 Thread: Calling asyncio.run(collect_loop)...
# [BLE] 🔍 find_astra_device() called
# [BLE] 📡 Starting BleakScanner.discover(timeout=10)...
```

### Step 4: HTML Frontend
```bash
# Open Core_UI.html in browser
# Should connect to: http://localhost:8000 (local) or your Render URL (cloud)
# Status indicator should show "Connected (Backend)" in green
```

---

## 📋 Verification Checklist

### After Render Deployment:
- [ ] Render logs show `[BLE] ✅ Collection thread started`
- [ ] Logs show device scan happening: `[BLE] 🔍 find_astra_device() called`
- [ ] If ASTRA-UNO-R4 found: `[BLE] ✅ MATCHED: ASTRA-UNO-R4 at [address]`
- [ ] Connection successful: `[BLE] ✅ Successfully connected to [address]`
- [ ] Every 2 sec: `[BLE] 📡 Read #10: VWC=45.3% Temp=22.5°C EC=250ppm` (every 20 sec)
- [ ] Every 30 min: `[DATA] ✅ Snapshot 1/25 stored`

### If BLE Connection Still Fails:
```
Check 1: Bleak Installed?
  Error: [BLE] ❌ FAILED: Bleak not installed
  Fix: pip install bleak (or update requirements.txt)

Check 2: Arduino Broadcasting?
  Error: [BLE] ❌ ASTRA-UNO-R4 not found after scan
  Fix: 
    1. Check Arduino Serial Monitor (should show "BLE Server: Ready")
    2. Verify UNO R4 board selected in Arduino IDE
    3. Power cycle Arduino
    4. Restart Render deployment

Check 3: BLE Hardware Available?
  Error: [BLE] ❌ Scan exception: [some error]
  Fix: Render may not have Bluetooth adapter
       Contact Render support or request Bluetooth device access

Check 4: Connection Timeout?
  Error: [BLE] ❌ Connection timeout after 10s
  Fix:
    1. Move Arduino closer to Render server (<5 meters)
    2. Check for BLE interference (WiFi, microwaves)
    3. Restart both Arduino and Render
```

---

## 🔄 Data Flow with Enhanced Logging

```
T=0s: Render Startup
├─ [BLE] ⭐ START message
├─ [BLE] ✓ Bleak library check
├─ [BLE] 📌 Thread creation
└─ [BLE] ✅ Thread started

T=1s-10s: BLE Scan & Connect
├─ [BLE] 🔍 find_astra_device() called
├─ [BLE] 📡 Starting BleakScanner.discover(timeout=10)
├─ [BLE] ✓ Found N total BLE devices
├─ [BLE]   [0] Device-A @ address
├─ [BLE]   [1] Device-B @ address
├─ [BLE]   ...
├─ [BLE] ✅ MATCHED: ASTRA-UNO-R4 @ address
├─ [BLE] 🔗 connect() called
├─ [BLE] 🔌 Creating BleakClient(address)
├─ [BLE] ⏳ Connecting to BLE device
└─ [BLE] ✅ Successfully connected

T=10s+: Continuous Reading
├─ [BLE] ✅ Connected! Starting live read loop...
├─ [BLE] 📡 Read #10: VWC=45.3% Temp=22.5°C EC=250ppm
├─ [BLE] 📡 Read #20: VWC=45.2% Temp=22.4°C EC=250ppm
└─ [BLE] 📡 Read #30: VWC=45.1% Temp=22.6°C EC=251ppm

T=30min: First Snapshot
├─ [DATA] ✅ Snapshot 1/25 stored at 2026-08-31 12:30:45
└─ HTML shows: 1/25 readings (4%)

T=60min: Second Snapshot
├─ [DATA] ✅ Snapshot 2/25 stored at 2026-08-31 13:00:45
└─ HTML shows: 2/25 readings (8%)

...repeat every 30 minutes...

T=375min (12.5 hours): 25th Snapshot
├─ [DATA] ✅ Snapshot 25/25 stored at 2026-08-31 20:45:45
└─ HTML shows: 25/25 readings (100%) ← BUTTON ENABLED
```

---

## 🛠️ Quick Fixes for Common Issues

### 1. No logs appearing at all
```
Cause: Python backend not starting
Fix: Check Render build logs for errors
     Verify requirements.txt has all packages
     Check astra_backend.py syntax: python3 -m py_compile astra_backend.py
```

### 2. BLE logs appear but no devices found
```
Cause: Bluetooth adapter not available on Render instance
Fix: 1. Verify Bluetooth permissions on Render
     2. Try running on local machine first to test
     3. Contact Render: may need special hardware request
```

### 3. Connection timeout
```
Cause: Arduino not responding or too far away
Fix: 1. Check Arduino Serial Monitor for errors
     2. Move Arduino closer to Render machine
     3. Power cycle Arduino
     4. Check ASTRA-UNO-R4 broadcast name matches (case-sensitive)
```

### 4. HTML not showing updates
```
Cause: Backend offline or HTML can't reach it
Fix: 1. Check BACKEND_URL in Core_UI.html matches Render URL
     2. Verify /api/v2/health returns 200
     3. Check browser console for CORS errors
     4. Ensure Flask CORS is enabled (flask-cors installed)
```

---

## 📁 Files Modified in This Fix

| File | Change |
|------|--------|
| `requirements.txt` | Added: bleak, flask, flask-cors, python-dotenv |
| `astra_backend.py:803` | Enhanced start_ble_collection() with logging |
| `astra_backend.py:676` | Enhanced find_astra_device() with device listing |
| `astra_backend.py:702` | Enhanced connect() with timeout & exceptions |
| `astra_backend.py:745` | Enhanced collect_loop() with read logging |

---

## 🎯 Next Steps

1. **Commit & Push:**
   ```bash
   git add requirements.txt astra_backend.py
   git commit -m "Fix: Add bleak to requirements + enhance BLE logging"
   git push
   ```

2. **Render Deployment:**
   - Trigger automatic deployment via git push
   - Monitor Render logs for [BLE] messages
   - Verify device found within 30 seconds

3. **Local Testing (Optional):**
   ```bash
   cd 03_Core_OS_App
   pip install -r requirements.txt
   python3 astra_backend.py
   # Watch for [BLE] logs
   ```

4. **End-to-End Test:**
   - Leave system running for 30+ minutes
   - Verify first snapshot appears in logs
   - Refresh HTML dashboard → see progress increment

---

**Version:** ASTRA v2.0 BLE Fix  
**Date:** 2026-08-31  
**Status:** ✅ Ready for Deployment
