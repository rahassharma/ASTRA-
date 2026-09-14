package com.astra.soilsense.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp

/**
 * Native port of Core_UI.html's page-startup: a welcome/orientation screen explaining the
 * farm journey (setup -> initial soil analysis -> crop recommendation & care) before the
 * farmer starts the onboarding flow.
 */
@Composable
fun StartupScreen(
    hasSavedProgress: Boolean,
    onStartSetup: () -> Unit,
    onContinue: () -> Unit
) {
    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(20.dp)
    ) {
        Surface(
            shape = RoundedCornerShape(20.dp),
            color = MaterialTheme.colorScheme.primary,
            modifier = Modifier.fillMaxWidth()
        ) {
            Column(modifier = Modifier.padding(24.dp)) {
                AssistChip(onClick = {}, label = { Text("Startup Page") })
                Spacer(modifier = Modifier.height(12.dp))
                Text(
                    "Understand the soil first, sow the right crop next.",
                    style = MaterialTheme.typography.headlineSmall,
                    fontWeight = FontWeight.Bold,
                    color = MaterialTheme.colorScheme.onPrimary
                )
                Spacer(modifier = Modifier.height(10.dp))
                Text(
                    "ASTRA follows a proper farm journey: first it sets up the device, then it " +
                        "studies the field for a few days, then it ranks the best crops for sowing, " +
                        "and after crop selection it helps manage that crop through maturity, water, " +
                        "risk and market value.",
                    color = MaterialTheme.colorScheme.onPrimary
                )
                Spacer(modifier = Modifier.height(20.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Button(onClick = onStartSetup) { Text("Start Initial Setup") }
                    if (hasSavedProgress) {
                        OutlinedButton(onClick = onContinue) { Text("Continue Saved Workflow") }
                    }
                }
            }
        }

        Spacer(modifier = Modifier.height(20.dp))

        StartupStepCard("1. Initial setup", "Connect the SoilSense device, choose analysis duration, and prepare the field sensor workflow.")
        Spacer(modifier = Modifier.height(12.dp))
        StartupStepCard("2. Initial soil mode", "Run a few days of readings before sowing. This lets the system understand moisture, temperature, salt pressure and field conditions.")
        Spacer(modifier = Modifier.height(12.dp))
        StartupStepCard("3. Crop recommendation + care", "After enough data is collected, ASTRA shows the best Indian crops to sow and then switches into crop-specific management mode.")
    }
}

@Composable
private fun StartupStepCard(title: String, body: String) {
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(modifier = Modifier.padding(16.dp)) {
            Text(title, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
            Spacer(modifier = Modifier.height(6.dp))
            Text(body, style = MaterialTheme.typography.bodyMedium)
        }
    }
}
