package com.astra.soilsense.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.astra.soilsense.ble.BleConnectionState
import com.astra.soilsense.data.SensorReading

/**
 * Native port of Core_UI.html's page-device. Reuses the same BLE connection state
 * AstraBleManager/DashboardScreen already surface -- "Reconnect Device" re-runs the native
 * BLE scan+connect (the phone holds the real GATT link, same as the web app's own Web
 * Bluetooth code holds it in-browser rather than on the backend), and "Check Signal" reports
 * on that same live link rather than a separate backend round-trip.
 */
@Composable
fun DeviceScreen(
    bleState: BleConnectionState,
    reading: SensorReading?,
    onReconnect: () -> Unit,
    onCheckSignal: () -> Unit
) {
    var signalMessage by remember { mutableStateOf<String?>(null) }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(20.dp)
    ) {
        Text("Device Connection & Health", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
        Text("Manage your ASTRA sensor and connection status.", style = MaterialTheme.typography.bodyMedium)
        Spacer(modifier = Modifier.height(16.dp))

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(modifier = Modifier.padding(16.dp)) {
                Text("Connection Status", style = MaterialTheme.typography.titleMedium)
                Spacer(modifier = Modifier.height(16.dp))

                StatusRow("Status", statusLabel(bleState), ok = bleState == BleConnectionState.READY)
                StatusRow(
                    "Signal strength",
                    if (bleState == BleConnectionState.READY) "Strong (live BLE link)" else "No link",
                    ok = bleState == BleConnectionState.READY
                )
                StatusRow(
                    "Last reading",
                    reading?.let { "Moisture ${"%.1f".format(it.moisturePct)}%, ${"%.1f".format(it.soilTempC)}°C soil" } ?: "No data yet",
                    ok = reading != null
                )

                Spacer(modifier = Modifier.height(12.dp))
                Row(
                    horizontalArrangement = Arrangement.spacedBy(12.dp),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Button(
                        onClick = onReconnect,
                        modifier = Modifier.weight(1f),
                        enabled = bleState == BleConnectionState.DISCONNECTED
                    ) { Text("Reconnect Device") }
                    OutlinedButton(
                        onClick = {
                            onCheckSignal()
                            signalMessage = when {
                                bleState == BleConnectionState.READY && reading != null ->
                                    "Device connected over BLE. Last reading is live."
                                bleState == BleConnectionState.READY ->
                                    "Device connected over BLE, waiting for the first reading."
                                else -> "Device not connected. No BLE link established."
                            }
                        },
                        modifier = Modifier.weight(1f)
                    ) { Text("Check Signal") }
                }

                signalMessage?.let {
                    Spacer(modifier = Modifier.height(12.dp))
                    Text(it, style = MaterialTheme.typography.bodySmall)
                }
            }
        }
    }
}

@Composable
private fun StatusRow(label: String, value: String, ok: Boolean) {
    Row(
        modifier = Modifier.fillMaxWidth().padding(vertical = 6.dp),
        horizontalArrangement = Arrangement.SpaceBetween
    ) {
        Text(label)
        Text(
            value,
            fontWeight = FontWeight.Bold,
            color = if (ok) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.error
        )
    }
}

private fun statusLabel(state: BleConnectionState): String = when (state) {
    BleConnectionState.DISCONNECTED -> "Not connected"
    BleConnectionState.SCANNING -> "Scanning..."
    BleConnectionState.CONNECTING -> "Connecting..."
    BleConnectionState.DISCOVERING -> "Reading services..."
    BleConnectionState.READY -> "Connected"
}
