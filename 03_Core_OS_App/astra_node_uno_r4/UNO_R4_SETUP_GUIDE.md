# UNO R4 Wi-Fi + BLE Setup Guide

## ✅ You've Chosen: WiFi + BLE Dual Connectivity

Your firmware file: `astra_node_uno_r4_ble.ino`

This gives you the BEST of both worlds:
- **WiFi:** Upload data to ASTRA backend server
- **BLE:** Local Bluetooth connection (phone app, no WiFi needed)
- **Fallback:** If WiFi fails, still collects data in local buffer

---

## Step 1: Install Arduino IDE

1. Download from: https://www.arduino.cc/en/software
2. Install on your computer

---

## Step 2: Install UNO R4 Board Support

1. Open Arduino IDE
2. **Arduino → Preferences** (Mac) or **File → Preferences** (Windows/Linux)
3. Find: "Additional Boards Manager URLs"
4. Add this URL:
   ```
   https://github.com/arduino/ArduinoCore-renesas/releases/download/0.0.1/package_arduinorenesas_index.json
   ```
5. Click OK
6. **Tools → Board → Boards Manager**
7. Search: "Arduino Uno R4"
8. Install: "Arduino UNO R4 Boards" by Arduino

---

## Step 3: Install Required Libraries

1. **Sketch → Include Library → Manage Libraries**
2. Search and install these:

   - **ArduinoJson** (by Benoit Blanchon)
     - Search: "ArduinoJson"
     - Install latest version
   
   - **DHT sensor library** (by Adafruit)
     - Search: "DHT sensor library"
     - Install latest version
   
   - **DallasTemperature** (by Miles Burton)
     - Search: "DallasTemperature"
     - Install latest version
   
   - **Arduino_BLE** (should be pre-installed)
     - Verify it's there
     - If not: Search "Arduino_BLE" and install

---

## Step 4: Copy & Configure Firmware

1. **Copy:** `astra_node_uno_r4_ble.ino` to your Arduino sketches folder
   - Recommended location: `~/Documents/Arduino/astra_uno_r4/astra_uno_r4_ble.ino`

2. **Open in Arduino IDE:** File → Open → select the .ino file

3. **Update WiFi Credentials** (lines 27-28):
   ```cpp
   const char* ssid = "YOUR_WIFI_SSID";              // ← CHANGE THIS
   const char* password = "YOUR_WIFI_PASSWORD";      // ← CHANGE THIS
   ```
   Replace with YOUR actual WiFi network name and password.

---

## Step 5: Select Board & Port

1. **Tools → Board → Arduino UNO R4 WiFi**
   - Must select the WiFi variant (not just "UNO R4")

2. **Tools → Port → /dev/cu.usbmodem* or COM*_**
   - Connect your UNO R4 via USB
   - Select the port that appears

---

## Step 6: Upload Firmware

1. Click **Verify** button (✓ checkmark)
   - Compiles the code, should see "Done compiling"

2. Click **Upload** button (→ arrow)
   - Uploads to board
   - Wait for "Done uploading"

3. **Serial Monitor** (Tools → Serial Monitor)
   - Set baud rate to **115200**
   - Should see:
     ```json
     {"status":"ASTRA_NODE_UNO_R4_DUAL_READY","node_id":"ASTRA-UNO-R4-01","connectivity":"WiFi+BLE"}
     ```

---

## Step 7: Verify It Works

### Check WiFi Connection
1. Serial Monitor (115200 baud)
2. Should show:
   ```
   [WIFI] Connecting to YOUR_SSID...
   [WIFI] Connected! IP: 192.168.1.xxx
   [TIME] Synced: ...
   ```

### Check BLE is Advertising
1. Look for message:
   ```
   [BLE] GATT server started, advertising...
   ```

2. On your phone:
   - Open Bluetooth settings
   - Should see "ASTRA-UNO-R4" device
   - (Don't connect yet - just verify it appears)

### Check Sensor Data
1. Every 30 minutes, should see JSON readings:
   ```json
   {
     "node_id": "ASTRA-UNO-R4-01",
     "ekf_moisture": 42.5,
     "soil_temp": 24.3,
     "tds": 950,
     "buffer_size": 1,
     "wifi_status": "connected",
     "ble_status": "disconnected"
   }
   ```

---

## Step 8: Test Connectivity

### Test WiFi
- Device should connect to your WiFi network
- Time should sync from NTP (NTP sync shows in serial monitor)
- Look for: `[TIME] Synced: ...`

### Test BLE
- Try connecting via phone Bluetooth
- Once connected, should see: `[BLE] Connected to: xx:xx:xx:xx:xx:xx`
- Sensor values should update in BLE characteristics

### Test Serial Commands
Type in Serial Monitor (with line ending set to "Newline"):
```
STATUS
```
Should return:
```json
{"wifi":"connected","ble":"disconnected","buffer":5,"time_synced":true}
```

---

## Troubleshooting

| Problem | Solution |
|---------|----------|
| "Board not found" | Install UNO R4 board support + ArduinoCore-renesas |
| "Port not available" | Connect USB cable, restart Arduino IDE |
| Serial shows garbage | Check baud rate is 115200 |
| WiFi won't connect | Check SSID/password (case-sensitive) |
| BLE doesn't appear | Check Arduino_BLE library is installed |
| No sensor readings | Verify wiring: A0 (moisture), A1 (TDS), Pin 2 (DS18B20), Pin 3 (DHT22) |
| Time won't sync | WiFi must be connected first, or use local time |

---

## Pin Reference

| Sensor | Arduino Pin | Type |
|--------|------------|------|
| Moisture (Capacitive) | A0 | Analog input |
| TDS/EC | A1 | Analog input |
| DS18B20 (Soil Temp) | 2 | Digital 1-Wire |
| DHT22 (Air Temp/Humidity) | 3 | Digital |
| Light (optional) | A2 | Analog input |

---

## What Happens During Operation

### First Time
1. **Boots up** → Initializes sensors, starts WiFi, starts BLE
2. **Tries WiFi** → Connects to your network
3. **Syncs time** → Gets time from NTP server
4. **Waits 30 min** → Collects first sensor reading

### Every 30 Minutes
1. **Reads all sensors**
2. **Stores in local buffer** (if full, overwrites oldest)
3. **Sends via WiFi** (if connected) to backend
4. **Broadcasts via BLE** (if phone connected)
5. **Repeats**

### If WiFi Drops
- Still collects data every 30 minutes
- Stores in local buffer (100 readings = ~3 days)
- Tries to reconnect every 5 minutes
- If reconnects, uploads buffered data

### If BLE Phone Connects
- Receives live sensor data updates
- Can read current soil moisture, temperature, etc.
- Works even without WiFi

---

## Next: Backend Integration

Once this is working, go back to the main TODO:

1. ✅ Step 3 (ESP32/UNO R4 Firmware) — DONE
2. TODO: Do steps 1, 2, and 5 from `STEP_BY_STEP_TODO.md`

Your UNO R4 is now collecting data every 30 minutes. The backend will receive it when WiFi is available!

---

## Support

If stuck:
1. Check Serial Monitor (115200 baud)
2. Type "STATUS" to see connectivity
3. Verify WiFi credentials in code
4. Check ArduinoJson and DHT library versions match documentation
