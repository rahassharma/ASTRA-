package com.astra.soilsense.ble

import android.annotation.SuppressLint
import android.bluetooth.*
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanFilter
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.Context
import android.os.Handler
import android.os.Looper
import android.util.Log
import com.astra.soilsense.data.SensorReading
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.UUID

enum class BleConnectionState { DISCONNECTED, SCANNING, CONNECTING, DISCOVERING, READY }

/**
 * Native BLE client for the ASTRA Arduino UNO R4 -- talks to android.bluetooth.BluetoothGatt
 * directly. This is what makes the app "fully native, no web tech underneath": there is no
 * WebView, no Chrome process, and no navigator.bluetooth anywhere in this path -- it's the
 * same class of API a native fitness-tracker or heart-rate-monitor app would use.
 *
 * Every UUID and property flag below is copied verbatim from
 * astra_node_uno_r4_ble_PRODUCTION.ino (BLEService/BLEFloatCharacteristic/BLEByteCharacteristic
 * declarations) -- this is the single source of truth for the GATT layout, not a guess.
 */
@SuppressLint("MissingPermission") // Callers (MainActivity) gate every entry point on
// ACCESS_FINE_LOCATION / BLUETOOTH_SCAN / BLUETOOTH_CONNECT already being granted.
class AstraBleManager(private val context: Context) {

    companion object {
        private const val TAG = "AstraBleManager"

        const val DEVICE_NAME = "ASTRA-UNO-R4"
        val SERVICE_UUID: UUID = UUID.fromString("12345678-1234-5678-1234-567812345678")

        val CHAR_MOISTURE: UUID = UUID.fromString("12345678-1234-5678-1234-567812345679") // vwc
        val CHAR_SOIL_TEMP: UUID = UUID.fromString("12345678-1234-5678-1234-56781234567a") // temp
        val CHAR_EC: UUID = UUID.fromString("12345678-1234-5678-1234-56781234567b")        // ec
        val CHAR_HUMIDITY: UUID = UUID.fromString("12345678-1234-5678-1234-56781234567c")  // humidity
        val CHAR_AIR_TEMP: UUID = UUID.fromString("12345678-1234-5678-1234-56781234567d")  // airTemp
        val CHAR_LIGHT: UUID = UUID.fromString("12345678-1234-5678-1234-56781234567e")     // light
        val CHAR_RELAY: UUID = UUID.fromString("12345678-1234-5678-1234-56781234567f")     // relay
        // UP1 (crop confirmed in setup) / UP2 (daily reconnect sync) write here -- see the
        // CropProfile struct in astra_node_uno_r4_ble_PRODUCTION.ino for the exact byte layout.
        val CHAR_CROP_PROFILE: UUID = UUID.fromString("12345678-1234-5678-1234-567812345680")

        // Standard BLE "Client Characteristic Configuration Descriptor" -- writing this
        // is what actually turns notifications on at the GATT-server (Arduino) side.
        val CCCD_UUID: UUID = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")
    }

    private val bluetoothManager = context.getSystemService(Context.BLUETOOTH_SERVICE) as BluetoothManager
    private val adapter: BluetoothAdapter? = bluetoothManager.adapter

    private var gatt: BluetoothGatt? = null
    private var relayCharacteristic: BluetoothGattCharacteristic? = null
    private var cropProfileCharacteristic: BluetoothGattCharacteristic? = null

    private val _connectionState = MutableStateFlow(BleConnectionState.DISCONNECTED)
    val connectionState: StateFlow<BleConnectionState> = _connectionState.asStateFlow()

    private val _latestReading = MutableStateFlow<SensorReading?>(null)
    val latestReading: StateFlow<SensorReading?> = _latestReading.asStateFlow()

    private val _relayState = MutableStateFlow(false)
    val relayState: StateFlow<Boolean> = _relayState.asStateFlow()

    // Running values, filled in as each characteristic's first notification arrives, so a
    // reading isn't posted upstream until at least one value from every sensor is known.
    private var lastMoisture: Float? = null
    private var lastSoilTemp: Float? = null
    private var lastEc: Float? = null
    private var lastHumidity: Float? = null
    private var lastAirTemp: Float? = null
    private var lastLight: Float? = null

    // Android's BluetoothGatt can only have ONE read/write operation in flight at a time --
    // issuing a second one before the previous op's callback fires makes the second silently
    // fail (this was the actual bug behind "no reading available" errors right after connecting:
    // onServicesDiscovered used to fire off all 7 descriptor writes back-to-back in a loop, so
    // only one or two ever actually completed and most characteristics never got notifications
    // enabled at all). Every writeDescriptor()/readCharacteristic() call below now goes through
    // this queue instead, one at a time, each waiting for its own onDescriptorWrite()/
    // onCharacteristicRead() callback before the next is allowed to start.
    private val gattOpQueue = ArrayDeque<() -> Unit>()
    private var gattOpInFlight = false

    private fun enqueueGattOp(op: () -> Unit) {
        gattOpQueue.addLast(op)
        processGattOpQueueIfIdle()
    }

    private fun processGattOpQueueIfIdle() {
        if (gattOpInFlight) return
        val next = gattOpQueue.removeFirstOrNull() ?: return
        gattOpInFlight = true
        next()
    }

    private fun onGattOpFinished() {
        gattOpInFlight = false
        processGattOpQueueIfIdle()
    }

    private val mainHandler = Handler(Looper.getMainLooper())
    private var scanTimeoutRunnable: Runnable? = null

    /** Returns false immediately if the scan could not even be started (Bluetooth off/missing),
     *  so callers (see AstraWebBleBridge.gattConnect()) can reject right away instead of hanging
     *  forever with the connectionState stuck wherever it was before this call. */
    fun startScanAndConnect(): Boolean {
        val scanner = adapter?.takeIf { it.isEnabled }?.bluetoothLeScanner
        if (scanner == null) {
            Log.e(TAG, "Bluetooth adapter unavailable or Bluetooth is turned off")
            _connectionState.value = BleConnectionState.DISCONNECTED
            return false
        }
        _connectionState.value = BleConnectionState.SCANNING

        // Deliberately scanning WITHOUT a ScanFilter here (matching is done by device name in
        // scanCallback below instead). A ScanFilter.setServiceUuid() filter only matches
        // against whatever's in the primary advertising packet, and a 128-bit service UUID
        // plus the "ASTRA-UNO-R4" device name together don't reliably fit in legacy BLE's
        // 31-byte advertising payload -- ArduinoBLE commonly ends up putting the service UUID
        // in the scan-response packet instead, which some Android/OEM BLE stacks then filter
        // out before this app ever sees the result. This was the actual cause of the app never
        // getting past "scanning": the OS-level filter was silently discarding every result.
        val settings = ScanSettings.Builder()
            .setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY)
            .build()

        scanTimeoutRunnable?.let { mainHandler.removeCallbacks(it) }
        val timeout = Runnable {
            if (_connectionState.value == BleConnectionState.SCANNING) {
                Log.e(TAG, "BLE scan timed out after 20s -- $DEVICE_NAME not found nearby")
                scanner.stopScan(scanCallback)
                _connectionState.value = BleConnectionState.DISCONNECTED
            }
        }
        scanTimeoutRunnable = timeout
        mainHandler.postDelayed(timeout, 20_000)

        scanner.startScan(emptyList(), settings, scanCallback)
        return true
    }

    fun disconnect() {
        scanTimeoutRunnable?.let { mainHandler.removeCallbacks(it) }
        scanTimeoutRunnable = null
        adapter?.bluetoothLeScanner?.let {
            try { it.stopScan(scanCallback) } catch (e: Exception) { /* already stopped */ }
        }
        gatt?.disconnect()
        gatt?.close()
        gatt = null
        relayCharacteristic = null
        cropProfileCharacteristic = null
        gattOpQueue.clear()
        gattOpInFlight = false
        lastMoisture = null
        lastSoilTemp = null
        lastEc = null
        lastHumidity = null
        lastAirTemp = null
        lastLight = null
        _latestReading.value = null
        _connectionState.value = BleConnectionState.DISCONNECTED
    }

    /** Manual relay override from the UI (mirrors writeRelayIfNeeded() in Core_UI.html). */
    fun writeRelay(on: Boolean) {
        val characteristic = relayCharacteristic ?: return
        val value = byteArrayOf(if (on) 1 else 0)
        @Suppress("DEPRECATION")
        characteristic.value = value
        gatt?.writeCharacteristic(characteristic)
    }

    /** UP1/UP2 crop-intelligence sync -- pushes the packed CropProfile struct built in
     *  Core_UI.html (confirmSelectedCrop() / pushCropProfileToDevice()) straight through
     *  to the board's write-only characteristic. Silently no-ops if this firmware/connection
     *  doesn't have the characteristic (older board, or not connected yet). */
    fun writeCropProfile(bytes: ByteArray) {
        val characteristic = cropProfileCharacteristic ?: return
        @Suppress("DEPRECATION")
        characteristic.value = bytes
        gatt?.writeCharacteristic(characteristic)
    }

    private val scanCallback = object : ScanCallback() {
        override fun onScanResult(callbackType: Int, result: ScanResult) {
            val device = result.device
            if (device.name != DEVICE_NAME) return // the actual filter now happens here, not in ScanFilter
            scanTimeoutRunnable?.let { mainHandler.removeCallbacks(it) }
            adapter?.bluetoothLeScanner?.stopScan(this)
            _connectionState.value = BleConnectionState.CONNECTING
            gatt = device.connectGatt(context, false, gattCallback)
        }

        override fun onScanFailed(errorCode: Int) {
            Log.e(TAG, "BLE scan failed: $errorCode")
            scanTimeoutRunnable?.let { mainHandler.removeCallbacks(it) }
            _connectionState.value = BleConnectionState.DISCONNECTED
        }
    }

    private val gattCallback = object : BluetoothGattCallback() {
        override fun onConnectionStateChange(g: BluetoothGatt, status: Int, newState: Int) {
            when (newState) {
                BluetoothProfile.STATE_CONNECTED -> {
                    _connectionState.value = BleConnectionState.DISCOVERING
                    g.discoverServices()
                }
                BluetoothProfile.STATE_DISCONNECTED -> {
                    _connectionState.value = BleConnectionState.DISCONNECTED
                    relayCharacteristic = null
                    cropProfileCharacteristic = null
                }
            }
        }

        override fun onServicesDiscovered(g: BluetoothGatt, status: Int) {
            if (status != BluetoothGatt.GATT_SUCCESS) {
                Log.e(TAG, "Service discovery failed: $status")
                return
            }
            val service = g.getService(SERVICE_UUID)
            if (service == null) {
                Log.e(TAG, "ASTRA sensor service not found on this device")
                return
            }

            val notifyUuids = listOf(
                CHAR_MOISTURE, CHAR_SOIL_TEMP, CHAR_EC, CHAR_HUMIDITY, CHAR_AIR_TEMP,
                CHAR_LIGHT, CHAR_RELAY
            )
            val characteristics = notifyUuids.mapNotNull { service.getCharacteristic(it) }
            relayCharacteristic = service.getCharacteristic(CHAR_RELAY)
            cropProfileCharacteristic = service.getCharacteristic(CHAR_CROP_PROFILE)

            // Enable notifications one characteristic at a time -- see gattOpQueue's doc
            // comment for why this can't just be a plain loop.
            for (characteristic in characteristics) {
                g.setCharacteristicNotification(characteristic, true) // local-only, no BLE traffic
                val descriptor = characteristic.getDescriptor(CCCD_UUID) ?: continue
                enqueueGattOp {
                    @Suppress("DEPRECATION")
                    descriptor.value = BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
                    @Suppress("DEPRECATION")
                    val started = g.writeDescriptor(descriptor)
                    if (!started) {
                        Log.e(TAG, "writeDescriptor failed to start for ${characteristic.uuid}")
                        onGattOpFinished()
                    }
                }
            }

            // Once notifications are (queued to be) enabled, also do one explicit read of every
            // characteristic -- still through the same serialized queue -- so the first
            // SensorReading appears immediately instead of waiting on the Arduino's own notify
            // interval, which is what made the very first few seconds after connecting look
            // like a failed/stuck connection.
            for (characteristic in characteristics) {
                enqueueGattOp {
                    @Suppress("DEPRECATION")
                    val started = g.readCharacteristic(characteristic)
                    if (!started) {
                        Log.e(TAG, "readCharacteristic failed to start for ${characteristic.uuid}")
                        onGattOpFinished()
                    }
                }
            }

            _connectionState.value = BleConnectionState.READY
        }

        @Suppress("DEPRECATION")
        override fun onDescriptorWrite(
            g: BluetoothGatt,
            descriptor: BluetoothGattDescriptor,
            status: Int
        ) {
            if (status != BluetoothGatt.GATT_SUCCESS) {
                Log.e(TAG, "Failed to enable notifications for ${descriptor.characteristic?.uuid}: status=$status")
            }
            onGattOpFinished()
        }

        @Suppress("DEPRECATION")
        override fun onCharacteristicChanged(
            g: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic
        ) {
            handleCharacteristicUpdate(characteristic.uuid, characteristic.value)
        }

        @Suppress("DEPRECATION")
        override fun onCharacteristicRead(
            g: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            status: Int
        ) {
            if (status == BluetoothGatt.GATT_SUCCESS) {
                handleCharacteristicUpdate(characteristic.uuid, characteristic.value)
            }
            onGattOpFinished()
        }
    }

    private fun handleCharacteristicUpdate(uuid: UUID, value: ByteArray?) {
        if (value == null) return

        if (uuid == CHAR_RELAY) {
            _relayState.value = value.isNotEmpty() && value[0].toInt() != 0
            return
        }

        // Arduino's ArduinoBLE BLEFloatCharacteristic sends the raw 4-byte IEEE-754 float
        // in the board's native (little-endian) byte order.
        if (value.size < 4) return
        val floatValue = ByteBuffer.wrap(value).order(ByteOrder.LITTLE_ENDIAN).float

        when (uuid) {
            CHAR_MOISTURE -> lastMoisture = floatValue
            CHAR_SOIL_TEMP -> lastSoilTemp = floatValue
            CHAR_EC -> lastEc = floatValue
            CHAR_HUMIDITY -> lastHumidity = floatValue
            CHAR_AIR_TEMP -> lastAirTemp = floatValue
            CHAR_LIGHT -> lastLight = floatValue
            else -> return
        }

        val moisture = lastMoisture
        val soilTemp = lastSoilTemp
        val ec = lastEc
        val humidity = lastHumidity
        val airTemp = lastAirTemp
        val light = lastLight
        if (moisture != null && soilTemp != null && ec != null && humidity != null &&
            airTemp != null && light != null
        ) {
            _latestReading.value = SensorReading(
                moisturePct = moisture,
                soilTempC = soilTemp,
                airTempC = airTemp,
                humidityPct = humidity,
                ecValue = ec,
                lightLux = light
            )
        }
    }
}
