# BLE Connection Troubleshooting Guide

## ✅ ROBUST VERSION CREATED
**File:** `astra_node_uno_r4_ble_ROBUST.ino`

This version has failsafe BLE connection with automatic recovery.

---

## 🔧 Setup Steps

### 1. Upload the ROBUST firmware
```
File > Open > astra_node_uno_r4_ble_ROBUST.ino
Tools > Board > Arduino UNO R4 WiFi
Tools > Port > /dev/cu.usbmodem* (or COM port)
Sketch > Upload
```

### 2. Update WiFi credentials (lines 68-69)
```cpp
const char* ssid = "YOUR_WIFI_SSID";        // CHANGE THIS
const char* password = "YOUR_WIFI_PASSWORD"; // CHANGE THIS
```

### 3. Open Serial Monitor
```
Tools > Serial Monitor
Baud rate: 115200
Line ending: Newline
```

You should see:
```
╔════════════════════════════════════════════════════════════╗
║  ASTRA Node v2.0 - UNO R4 WiFi + BLE (ROBUST)            ║
╚════════════════════════════════════════════════════════════╝
[SENSORS] Initialized
[BLE] Initializing BLE...
[BLE] BLE hardware initialized successfully
[BLE] ✅ GATT server started, advertising as ASTRA-UNO-R4
```

---

## 📱 Connect via Bluetooth

### On Android:
1. Settings > Bluetooth
2. Scan for devices
3. Look for **ASTRA-UNO-R4**
4. Tap to connect
5. Should show "Connected"

### On iOS:
1. Settings > Bluetooth
2. Look for **ASTRA-UNO-R4**
3. Tap to connect
4. Should show "Connected"

---

## 🐛 Troubleshooting Commands

Type these in Serial Monitor and press Enter:

### Check Status
```
STATUS
```
Expected output:
```json
{"wifi":"connected","ble":"connected","ble_init":true,"buffer":5,"time_synced":true}
```

### Restart BLE
```
BLE_RESTART
```
Use this if BLE stops responding.

### Reset System
```
RESET
```
Clears buffer and resets retry counters.

---

## ❌ If Device Not Found

### Issue 1: BLE Not Initializing
**Symptom:** Serial shows `[BLE] ERROR: Failed to initialize BLE!`

**Solutions:**
1. Check USB cable connection
2. Restart Arduino IDE
3. Unplug board, wait 5 seconds, replug
4. Type `BLE_RESTART` in Serial Monitor

### Issue 2: Device Doesn't Appear in Bluetooth Settings
**Symptom:** "ASTRA-UNO-R4" not in Bluetooth device list

**Solutions:**
1. Verify serial output shows `advertising as ASTRA-UNO-R4`
2. Clear Bluetooth cache on phone:
   - **Android:** Settings > Apps > Bluetooth > Storage > Clear Cache
   - **iOS:** Forget all Bluetooth devices, restart phone
3. Move phone closer (< 5 meters)
4. Check if BLE antenna is connected (should be built-in on UNO R4)

### Issue 3: Connects Then Disconnects
**Symptom:** `[BLE] Connected to: ...` then `[BLE] Disconnected`

**Solutions:**
1. Don't send data while connecting (wait 2 seconds)
2. Keep phone within 3 meters
3. Avoid WiFi interference (move away from router)
4. Check if phone has other Bluetooth devices paired that might interfere

### Issue 4: Can Connect But No Data
**Symptom:** Connected but no sensor values received

**Solutions:**
1. Check sensors are wired correctly:
   - A0: Moisture sensor
   - A1: TDS/EC sensor
   - Pin 2: DS18B20 temperature
   - Pin 3: DHT22 temp/humidity

2. Verify sensor readings in Serial Monitor JSON output

3. Check if characteristics were added:
   - Serial should show "All characteristics added"
   - If not, hardware may not support BLE

---

## 📊 Understanding Serial Output

### Every 30 minutes you'll see:
```json
{
  "node_id": "ASTRA-UNO-R4-01",
  "timestamp_unix": 1723300000,
  "ekf_moisture": 44.5,
  "soil_temp": 23.5,
  "air_temp": 28.2,
  "humidity": 62.0,
  "tds": 950,
  "light_lux": 5000,
  "buffer_size": 5,
  "wifi_status": "connected",
  "ble_status": "connected",
  "ble_initialized": true,
  "time_synced": true
}
```

### Key fields:
- `ble_initialized`: true = BLE hardware working
- `ble_status`: connected = device paired
- `buffer_size`: number of readings stored (max 100)
- `wifi_status`: for backend upload

---

## 🚀 Advanced Features

### Auto-Restart BLE
If BLE fails, code automatically tries to restart every 10 seconds.

### Graceful Degradation
- If BLE fails: Still collects data locally
- If WiFi fails: Still collects data locally
- Local buffer holds ~3 days of data

### Extended Kalman Filter
Moisture data is filtered to reduce noise from sensor fluctuations.

---

## 🔌 PIN Configuration

| Component | Pin | Type |
|-----------|-----|------|
| Soil Moisture | A0 | Analog |
| TDS/EC | A1 | Analog |
| DS18B20 Temp | Pin 2 | 1-Wire |
| DHT22 Temp/Humidity | Pin 3 | Digital |
| Light (optional) | A2 | Analog |

---

## 💡 Tips

1. **First time setup:** Allow 30-60 seconds after upload before trying to connect
2. **Keep it close:** BLE range is ~10 meters, but works best at <5 meters
3. **Check antenna:** Make sure BLE antenna is not blocked by metal or water
4. **Power:** Use quality USB cable and power adapter
5. **Serial Monitor:** Keep open while testing - helps diagnose issues

---

## 📝 Contact

If BLE still not working:
1. Keep Serial Monitor output visible
2. Note exact error messages
3. Check if board supports BLE (UNO R4 should)
4. Verify `Arduino_BLE` library is installed

---

**Version:** astra_node_uno_r4_ble_ROBUST.ino  
**Last Updated:** 2026-08-10  
**Status:** ✅ Ready for deployment
