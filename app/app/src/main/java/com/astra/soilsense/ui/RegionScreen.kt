package com.astra.soilsense.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.astra.soilsense.ui.data.regionDistricts

/** Native port of Core_UI.html's page-region: State/District selection used to pull exact
 *  Mandi prices and IMD weather forecasts for the farmer's area. */
@Composable
fun RegionScreen(
    initialState: String,
    initialDistrict: String,
    saving: Boolean,
    onBack: () -> Unit,
    onSaveAndStart: (state: String, district: String) -> Unit
) {
    var selectedState by remember { mutableStateOf(initialState) }
    var selectedDistrict by remember { mutableStateOf(initialDistrict) }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(20.dp)
    ) {
        Text("Regional Calibration", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
        Text(
            "Select your State and District. ASTRA uses this to pull exact Mandi prices from " +
                "Data.gov.in and IMD weather forecasts for your area.",
            style = MaterialTheme.typography.bodyMedium
        )
        Spacer(modifier = Modifier.height(20.dp))

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(modifier = Modifier.padding(16.dp)) {
                Text("Set Region Data", style = MaterialTheme.typography.titleMedium)
                Spacer(modifier = Modifier.height(16.dp))

                Text("State / Union Territory", fontWeight = FontWeight.SemiBold)
                Spacer(modifier = Modifier.height(6.dp))
                DropdownField(
                    value = selectedState.ifBlank { "— Select State —" },
                    options = regionDistricts.keys.toList(),
                    onSelected = {
                        selectedState = it
                        selectedDistrict = ""
                    }
                )

                Spacer(modifier = Modifier.height(16.dp))
                Text("District", fontWeight = FontWeight.SemiBold)
                Spacer(modifier = Modifier.height(6.dp))
                val districts = regionDistricts[selectedState].orEmpty()
                DropdownField(
                    value = selectedDistrict.ifBlank { if (selectedState.isBlank()) "— Select State first —" else "— Select District —" },
                    options = districts,
                    enabled = districts.isNotEmpty(),
                    onSelected = { selectedDistrict = it }
                )

                Spacer(modifier = Modifier.height(16.dp))
                Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceVariant)) {
                    Text(
                        "Note: The Mandi API filters by State + District. If your district name shows " +
                            "no results, try a major nearby market district.",
                        modifier = Modifier.padding(12.dp),
                        style = MaterialTheme.typography.bodySmall
                    )
                }

                Spacer(modifier = Modifier.height(20.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    OutlinedButton(onClick = onBack) { Text("Back to Placement") }
                    Button(
                        onClick = { onSaveAndStart(selectedState, selectedDistrict) },
                        enabled = selectedState.isNotBlank() && selectedDistrict.isNotBlank() && !saving
                    ) {
                        Text(if (saving) "Saving..." else "Save & Start Initial Soil Mode")
                    }
                }
            }
        }
    }
}

@Composable
private fun DropdownField(
    value: String,
    options: List<String>,
    enabled: Boolean = true,
    onSelected: (String) -> Unit
) {
    var expanded by remember { mutableStateOf(false) }
    Box {
        OutlinedButton(
            onClick = { expanded = true },
            enabled = enabled,
            modifier = Modifier.fillMaxWidth()
        ) { Text(value) }
        DropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }) {
            options.forEach { option ->
                DropdownMenuItem(text = { Text(option) }, onClick = {
                    onSelected(option)
                    expanded = false
                })
            }
        }
    }
}
