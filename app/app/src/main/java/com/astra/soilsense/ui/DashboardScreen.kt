package com.astra.soilsense.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.astra.soilsense.ble.BleConnectionState
import com.astra.soilsense.data.SensorReading
import com.astra.soilsense.data.WateringDecision

@Composable
fun DashboardScreen(
    userEmail: String,
    bleState: BleConnectionState,
    reading: SensorReading?,
    relayOn: Boolean,
    decision: WateringDecision?,
    onConnect: () -> Unit,
    onDisconnect: () -> Unit,
    onOverride: (String) -> Unit,
    onManualRelay: (Boolean) -> Unit,
    onLogout: () -> Unit
) {
    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(20.dp)
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Column {
                Text("ASTRA", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
                Text(userEmail, style = MaterialTheme.typography.bodySmall)
            }
            TextButton(onClick = onLogout) { Text("Log Out") }
        }

        Spacer(modifier = Modifier.height(16.dp))

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(modifier = Modifier.padding(16.dp)) {
                Text("Device connection", style = MaterialTheme.typography.titleMedium)
                Spacer(modifier = Modifier.height(8.dp))
                Text(
                    when (bleState) {
                        BleConnectionState.DISCONNECTED -> "Not connected"
                        BleConnectionState.SCANNING -> "Scanning for ASTRA-UNO-R4..."
                        BleConnectionState.CONNECTING -> "Connecting..."
                        BleConnectionState.DISCOVERING -> "Reading device services..."
                        BleConnectionState.READY -> "Connected -- live"
                    }
                )
                Spacer(modifier = Modifier.height(12.dp))
                Row {
                    Button(
                        onClick = onConnect,
                        enabled = bleState == BleConnectionState.DISCONNECTED
                    ) { Text("Connect") }
                    Spacer(modifier = Modifier.width(8.dp))
                    OutlinedButton(
                        onClick = onDisconnect,
                        enabled = bleState != BleConnectionState.DISCONNECTED
                    ) { Text("Disconnect") }
                }
            }
        }

        Spacer(modifier = Modifier.height(16.dp))

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(modifier = Modifier.padding(16.dp)) {
                Text("Live readings", style = MaterialTheme.typography.titleMedium)
                Spacer(modifier = Modifier.height(8.dp))
                if (reading == null) {
                    Text("No live reading yet -- connect the device above.")
                } else {
                    ReadingRow("Soil moisture", "${"%.1f".format(reading.moisturePct)} %")
                    ReadingRow("Soil temperature", "${"%.1f".format(reading.soilTempC)} °C")
                    ReadingRow("Air temperature", "${"%.1f".format(reading.airTempC)} °C")
                    ReadingRow("Humidity", "${"%.1f".format(reading.humidityPct)} %")
                    ReadingRow("EC / TDS", "${"%.0f".format(reading.ecValue)}")
                    ReadingRow("Light", "${"%.0f".format(reading.lightLux)} lux")
                }
            }
        }

        Spacer(modifier = Modifier.height(16.dp))

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(modifier = Modifier.padding(16.dp)) {
                Text("Watering decision", style = MaterialTheme.typography.titleMedium)
                Spacer(modifier = Modifier.height(8.dp))
                if (decision == null) {
                    Text("Waiting for the watering engine...")
                } else {
                    Text(
                        when (decision.shouldWater) {
                            true -> "Recommendation: WATER NOW"
                            false -> "Recommendation: hold off"
                            null -> "No decision yet"
                        },
                        fontWeight = FontWeight.Bold
                    )
                    Text(decision.reason, style = MaterialTheme.typography.bodySmall)
                    Text("State: ${decision.state}", style = MaterialTheme.typography.bodySmall)
                }
                Spacer(modifier = Modifier.height(12.dp))
                Row {
                    Button(onClick = { onOverride("auto") }) { Text("Auto") }
                    Spacer(modifier = Modifier.width(8.dp))
                    Button(onClick = { onOverride("force") }) { Text("Force") }
                    Spacer(modifier = Modifier.width(8.dp))
                    Button(onClick = { onOverride("prevent") }) { Text("Prevent") }
                }
            }
        }

        Spacer(modifier = Modifier.height(16.dp))

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(modifier = Modifier.padding(16.dp)) {
                Text("Manual relay control", style = MaterialTheme.typography.titleMedium)
                Spacer(modifier = Modifier.height(8.dp))
                Text(if (relayOn) "Relay is ON" else "Relay is OFF")
                Spacer(modifier = Modifier.height(12.dp))
                Row {
                    Button(
                        onClick = { onManualRelay(true) },
                        enabled = bleState == BleConnectionState.READY
                    ) { Text("Turn ON") }
                    Spacer(modifier = Modifier.width(8.dp))
                    OutlinedButton(
                        onClick = { onManualRelay(false) },
                        enabled = bleState == BleConnectionState.READY
                    ) { Text("Turn OFF") }
                }
            }
        }
    }
}

@Composable
private fun ReadingRow(label: String, value: String) {
    Row(
        modifier = Modifier.fillMaxWidth().padding(vertical = 4.dp),
        horizontalArrangement = Arrangement.SpaceBetween
    ) {
        Text(label)
        Text(value, fontWeight = FontWeight.SemiBold)
    }
}
