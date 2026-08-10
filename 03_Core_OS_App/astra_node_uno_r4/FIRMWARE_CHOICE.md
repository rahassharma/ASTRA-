# UNO R4 Wi-Fi — Firmware Choice

## ⚠️ Important: Two Options for Your Board

The Arduino UNO R4 Wi-Fi has **both WiFi AND Bluetooth**. You need to choose which one to use:

---

## Option 1: WiFi Only (Simpler)
**File:** `astra_node_uno_r4_wifi.ino`

**Pros:**
- ✅ Simpler to set up
- ✅ Good WiFi range
- ✅ Can upload data directly to backend
- ✅ Standard Arduino WiFiS3 library (well-documented)

**Cons:**
- ❌ No BLE (local Bluetooth connection)
- ❌ Requires WiFi in field

**Use when:**
- You have WiFi coverage where sensors are placed
- You want to upload data directly to server
- You prefer simpler setup

---

## Option 2: Dual WiFi + BLE (Better Robustness)
**File:** `astra_node_uno_r4_dual.ino` (I'll create this)

**Pros:**
- ✅ WiFi for backend upload
- ✅ BLE for local mobile app connection
- ✅ Works without WiFi (local data collection)
- ✅ Dual connectivity = robust

**Cons:**
- ⚠️ More complex code
- ⚠️ Requires Arduino_BLE library (newer)
- ⚠️ Slightly more power consumption

**Use when:**
- You want offline capability
- You want local Bluetooth phone connection
- You need maximum robustness

---

## ⚡ RECOMMENDATION FOR YOUR PROJECT

**Go with Option 2: Dual WiFi + BLE**

**Why?**
- Original design was WiFi + BLE dual connectivity
- Gives you offline data collection capability
- Can connect via phone's Bluetooth if WiFi fails
- Most robust for farm environment

---

## What You Need to Know

### UNO R4 Wi-Fi Specs
- **WiFi:** Built-in WiFiS3 module (2.4 GHz)
- **Bluetooth:** Built-in BLE (Low Energy)
- **ADC:** 10-bit (0-1023 for 3.3V)
- **Flash:** 256 KB
- **RAM:** 32 KB

### Libraries Required

For **WiFi only**:
```
- ArduinoJson
- DHT sensor library  
- DallasTemperature
- OneWire
(WiFi is built-in with WiFiS3)
```

For **WiFi + BLE dual**:
```
- ArduinoJson
- DHT sensor library
- DallasTemperature
- OneWire
- Arduino_BLE (if not pre-installed)
(WiFi is built-in with WiFiS3)
```

---

## Quick Decision Matrix

| Need | Option | File |
|------|--------|------|
| Simple, WiFi upload | Option 1 | `astra_node_uno_r4_wifi.ino` |
| Robust, offline + BLE | Option 2 | `astra_node_uno_r4_dual.ino` |
| Original design (WiFi + BLE) | Option 2 | `astra_node_uno_r4_dual.ino` |

---

## ✅ NEXT STEPS

1. **Choose your option** (I recommend Option 2)
2. **I'll create the right firmware file** for you
3. **You upload it to UNO R4**

Which one do you want? 👇

- [ ] Option 1: WiFi Only (simpler)
- [ ] Option 2: WiFi + BLE Dual (original design, more robust)
