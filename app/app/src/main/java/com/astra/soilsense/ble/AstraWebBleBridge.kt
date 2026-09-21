package com.astra.soilsense.ble

import android.util.Base64
import android.webkit.JavascriptInterface
import android.webkit.WebView
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.launch
import org.json.JSONObject

/**
 * Bridges Core_UI.html's own `navigator.bluetooth` calls (see webBleConnectGatt() / the
 * device.gatt.connect() / service.getCharacteristic() / char.readValue()/.writeValue() chain in
 * that file's <script>) to this app's native [AstraBleManager] -- real android.bluetooth.BluetoothGatt.
 *
 * Android's WebView component does not implement Web Bluetooth at all (only actual Chrome tabs
 * ever did, partially), so loading the live web app in a plain WebView would otherwise make every
 * "Connect Sensor" button silently fail. The JS polyfill installed by
 * MainActivity.installBlePolyfill() defines a fake `navigator.bluetooth` object that forwards
 * every call here instead -- Core_UI.html's own BLE code runs completely unmodified, unaware
 * it's talking to native Kotlin instead of a real browser Bluetooth stack.
 *
 * Design choice: requestDevice() only confirms Bluetooth is "supported" (there's no native
 * OS device-picker UI wired up here -- there's exactly one device this app ever looks for,
 * AstraBleManager.DEVICE_NAME); the real scan + GATT connect + service discovery all happen in
 * gattConnect(), matching where Core_UI.html actually calls device.gatt.connect() next.
 * readCharacteristic() returns AstraBleManager's already-current cached value (kept fresh by BLE
 * notifications) rather than issuing a fresh round-trip GATT read, since the sensor firmware
 * pushes updates continuously anyway.
 */
class AstraWebBleBridge(
    private val webView: WebView,
    private val bleManager: AstraBleManager,
    private val ensurePermissionThenConnect: (onDone: (Boolean) -> Unit) -> Unit
) {
    private val scope = CoroutineScope(Dispatchers.Main)
    private var watchJob: Job? = null

    private val charUuidLookup: Map<String, String> by lazy {
        mapOf(
            AstraBleManager.CHAR_MOISTURE.toString() to "moisture",
            AstraBleManager.CHAR_SOIL_TEMP.toString() to "soilTemp",
            AstraBleManager.CHAR_EC.toString() to "ec",
            AstraBleManager.CHAR_HUMIDITY.toString() to "humidity",
            AstraBleManager.CHAR_AIR_TEMP.toString() to "airTemp",
            AstraBleManager.CHAR_LIGHT.toString() to "light",
            AstraBleManager.CHAR_RELAY.toString() to "relay",
            AstraBleManager.CHAR_CROP_PROFILE.toString() to "cropProfile"
        )
    }

    private fun resolve(callId: Int, value: Any?) {
        val literal = when (value) {
            null -> "null"
            is Number -> value.toString()
            is Boolean -> value.toString()
            else -> JSONObject.quote(value.toString())
        }
        webView.post {
            webView.evaluateJavascript(
                "window.__astraBleResolve && window.__astraBleResolve($callId, true, $literal)", null
            )
        }
    }

    private fun reject(callId: Int, message: String) {
        val literal = JSONObject.quote(message)
        webView.post {
            webView.evaluateJavascript(
                "window.__astraBleResolve && window.__astraBleResolve($callId, false, $literal)", null
            )
        }
    }

    /** navigator.bluetooth.requestDevice({...}) -- see class doc comment. */
    @JavascriptInterface
    fun requestDevice(callId: Int) {
        resolve(callId, "astra-device")
    }

    /** device.gatt.connect() -- the real scan + connect + service discovery happens here. */
    @JavascriptInterface
    fun gattConnect(callId: Int) {
        ensurePermissionThenConnect { granted ->
            if (!granted) {
                reject(callId, "Bluetooth permission was not granted.")
                return@ensurePermissionThenConnect
            }
            if (!bleManager.startScanAndConnect()) {
                reject(callId, "Bluetooth is off or unavailable on this phone.")
                return@ensurePermissionThenConnect
            }
            watchJob?.cancel()
            watchJob = scope.launch {
                var wasReady = false
                bleManager.connectionState.collect { state ->
                    when (state) {
                        BleConnectionState.READY -> {
                            wasReady = true
                            resolve(callId, "connected")
                        }
                        BleConnectionState.DISCONNECTED -> {
                            if (wasReady) {
                                webView.post {
                                    webView.evaluateJavascript(
                                        "window.__astraBleFireDisconnect && window.__astraBleFireDisconnect()",
                                        null
                                    )
                                }
                            }
                        }
                        else -> { /* SCANNING / CONNECTING / DISCOVERING -- still in progress */ }
                    }
                }
            }
        }
    }

    /** service.getCharacteristic(uuid).then(c => c.readValue()) -- see class doc comment on why
     *  this returns a cached value instead of issuing a fresh GATT read. */
    @JavascriptInterface
    fun readCharacteristic(callId: Int, uuid: String) {
        val key = charUuidLookup[uuid.lowercase()]
        val reading = bleManager.latestReading.value
        val value: Number? = when (key) {
            "moisture" -> reading?.moisturePct
            "soilTemp" -> reading?.soilTempC
            "ec" -> reading?.ecValue
            "humidity" -> reading?.humidityPct
            "airTemp" -> reading?.airTempC
            "light" -> reading?.lightLux
            "relay" -> if (bleManager.relayState.value) 1 else 0
            else -> null
        }
        if (value == null) {
            reject(callId, "No reading available yet for $uuid")
        } else {
            resolve(callId, value)
        }
    }

    /** characteristic.writeValue(bytes) -- `arg` is "<uuid>:<base64 of the full byte array>".
     *  Two characteristics are ever written by Core_UI.html: the single-byte relay toggle
     *  (see writeRelayIfNeeded()) and the multi-byte crop profile struct (UP1 crop selection /
     *  UP2 daily sync -- see pushCropProfileToDevice()). Base64 keeps this one bridge method
     *  general-purpose instead of needing a second call for "long" writes. */
    @JavascriptInterface
    fun writeCharacteristic(callId: Int, arg: String) {
        val sep = arg.indexOf(':')
        if (sep < 0) {
            reject(callId, "Malformed write argument.")
            return
        }
        val uuid = arg.substring(0, sep).lowercase()
        val bytes = try {
            Base64.decode(arg.substring(sep + 1), Base64.NO_WRAP)
        } catch (e: IllegalArgumentException) {
            reject(callId, "Malformed write payload.")
            return
        }
        when (charUuidLookup[uuid]) {
            "relay" -> {
                if (bytes.isEmpty()) {
                    reject(callId, "Empty relay write.")
                    return
                }
                bleManager.writeRelay(bytes[0].toInt() != 0)
                resolve(callId, true)
            }
            "cropProfile" -> {
                bleManager.writeCropProfile(bytes)
                resolve(callId, true)
            }
            else -> reject(callId, "Writing to $uuid is not supported.")
        }
    }

    fun teardown() {
        watchJob?.cancel()
    }
}
