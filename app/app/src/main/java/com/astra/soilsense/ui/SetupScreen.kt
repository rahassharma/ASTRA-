package com.astra.soilsense.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.astra.soilsense.ble.BleConnectionState
import com.astra.soilsense.data.BackendStatus

/** Native port of Core_UI.html's page-setup: device connection, analysis configuration,
 *  cloud sync, and market/weather connector status. */
@Composable
fun SetupScreen(
    deviceName: String,
    onDeviceNameChange: (String) -> Unit,
    bleState: BleConnectionState,
    onConnectDevice: () -> Unit,
    analysisDays: Int?, // null = "1 Reading (TESTING ONLY)"
    onAnalysisDaysChange: (Int?) -> Unit,
    landSizeHa: String,
    onLandSizeChange: (String) -> Unit,
    backendStatus: BackendStatus?,
    onRefreshBackendStatus: () -> Unit,
    userEmail: String,
    onLogout: () -> Unit,
    onNext: () -> Unit
) {
    LaunchedEffect(Unit) { onRefreshBackendStatus() }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(20.dp)
    ) {
        Text("Initial Setup", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
        Text(
            "Connect the device, choose how many days to analyse the soil, and prepare the first monitoring cycle.",
            style = MaterialTheme.typography.bodyMedium
        )
        Spacer(modifier = Modifier.height(16.dp))

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(modifier = Modifier.padding(16.dp)) {
                Text("Device connection", style = MaterialTheme.typography.titleMedium)
                Spacer(modifier = Modifier.height(10.dp))
                OutlinedTextField(
                    value = deviceName,
                    onValueChange = onDeviceNameChange,
                    label = { Text("SoilSense device ID") },
                    placeholder = { Text("e.g. North Plot Sensor") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth()
                )
                Spacer(modifier = Modifier.height(12.dp))
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        when (bleState) {
                            BleConnectionState.DISCONNECTED -> "Device not connected yet."
                            BleConnectionState.SCANNING -> "Scanning for the ASTRA sensor node..."
                            BleConnectionState.CONNECTING -> "Connecting..."
                            BleConnectionState.DISCOVERING -> "Reading device services..."
                            BleConnectionState.READY -> "Connected."
                        }
                    )
                    AssistChip(
                        onClick = {},
                        label = { Text(if (bleState == BleConnectionState.READY) "Online" else "Offline") }
                    )
                }
                Spacer(modifier = Modifier.height(12.dp))
                Button(
                    onClick = onConnectDevice,
                    enabled = bleState == BleConnectionState.DISCONNECTED,
                    modifier = Modifier.fillMaxWidth()
                ) { Text("Connect Device") }
            }
        }

        Spacer(modifier = Modifier.height(16.dp))

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(modifier = Modifier.padding(16.dp)) {
                Text("Analysis configuration", style = MaterialTheme.typography.titleMedium)
                Spacer(modifier = Modifier.height(10.dp))
                Text("How long should setup analysis run?", style = MaterialTheme.typography.labelLarge)
                Spacer(modifier = Modifier.height(6.dp))
                AnalysisDaysDropdown(selected = analysisDays, onSelected = onAnalysisDaysChange)

                if (analysisDays == null) {
                    Spacer(modifier = Modifier.height(10.dp))
                    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)) {
                        Column(modifier = Modifier.padding(12.dp)) {
                            Text(
                                "Only For Testing Purposes ONLY",
                                fontWeight = FontWeight.Bold,
                                color = MaterialTheme.colorScheme.onErrorContainer
                            )
                            Text(
                                "Single Reading Mode unlocks sowing recommendations after just one real " +
                                    "sensor reading instead of a full multi-day profiling window. Never use " +
                                    "this for an actual farmer's field.",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onErrorContainer
                            )
                        }
                    }
                }

                Spacer(modifier = Modifier.height(16.dp))
                Text("Land size for prediction (hectares)", style = MaterialTheme.typography.labelLarge)
                Spacer(modifier = Modifier.height(6.dp))
                OutlinedTextField(
                    value = landSizeHa,
                    onValueChange = onLandSizeChange,
                    placeholder = { Text("e.g. 2.5") },
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                    modifier = Modifier.fillMaxWidth()
                )

                Spacer(modifier = Modifier.height(16.dp))
                Button(onClick = onNext, modifier = Modifier.fillMaxWidth()) {
                    Text("Next: Placement Guide")
                }
            }
        }

        Spacer(modifier = Modifier.height(16.dp))

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(modifier = Modifier.padding(16.dp)) {
                Text("Cloud sync", style = MaterialTheme.typography.titleMedium)
                Spacer(modifier = Modifier.height(8.dp))
                Text("Signed in as $userEmail", style = MaterialTheme.typography.bodySmall)
                Spacer(modifier = Modifier.height(12.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(onClick = onRefreshBackendStatus) { Text("Sync Workflow Now") }
                    TextButton(onClick = onLogout) { Text("Log Out") }
                }
            }
        }

        Spacer(modifier = Modifier.height(16.dp))

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(modifier = Modifier.padding(16.dp)) {
                Text("Market and weather connectors", style = MaterialTheme.typography.titleMedium)
                Spacer(modifier = Modifier.height(10.dp))
                ConnectorRow(
                    title = "eNAM / Mandi market feed",
                    detail = if (backendStatus?.mandiApiConfigured == true)
                        "Live data.gov.in feed active. ${backendStatus.mandiLivePricesLoaded} crop prices loaded."
                    else "Mandi API key not configured on the backend yet. Using estimated prices.",
                    ok = backendStatus?.mandiApiConfigured == true
                )
                Spacer(modifier = Modifier.height(10.dp))
                ConnectorRow(
                    title = "IMD weather feed",
                    detail = if (backendStatus?.imdCacheAvailable == true)
                        "Live IMD forecasts driving water and ET0 predictions."
                    else "IMD data not available yet from the backend.",
                    ok = backendStatus?.imdCacheAvailable == true
                )
            }
        }
    }
}

@Composable
private fun ConnectorRow(title: String, detail: String, ok: Boolean) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween
    ) {
        Column(modifier = Modifier.weight(1f)) {
            Text(title, fontWeight = FontWeight.SemiBold)
            Text(detail, style = MaterialTheme.typography.bodySmall)
        }
        Spacer(modifier = Modifier.width(8.dp))
        AssistChip(onClick = {}, label = { Text(if (ok) "Active" else "Inactive") })
    }
}

@Composable
private fun AnalysisDaysDropdown(selected: Int?, onSelected: (Int?) -> Unit) {
    var expanded by remember { mutableStateOf(false) }
    val options: List<Int?> = listOf(1, 2, 3, 4, 5, 6, 7, null)
    fun labelFor(v: Int?) = if (v == null) "1 Reading (TESTING ONLY)" else "$v day${if (v > 1) "s" else ""}"

    Box {
        OutlinedButton(onClick = { expanded = true }, modifier = Modifier.fillMaxWidth()) {
            Text(labelFor(selected))
        }
        DropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }) {
            options.forEach { opt ->
                DropdownMenuItem(text = { Text(labelFor(opt)) }, onClick = {
                    onSelected(opt)
                    expanded = false
                })
            }
        }
    }
}
