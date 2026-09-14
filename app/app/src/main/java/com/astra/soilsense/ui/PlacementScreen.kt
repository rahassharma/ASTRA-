package com.astra.soilsense.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp

/**
 * Native port of Core_UI.html's page-placement. The web page uses a hand-drawn SVG diagram
 * of the field/device/probe; here that's simplified into clear numbered steps (per the task
 * brief -- no need for a pixel-perfect SVG port) that carry the same placement guidance.
 */
@Composable
fun PlacementScreen(onBack: () -> Unit, onContinue: () -> Unit) {
    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(20.dp)
    ) {
        Text("Device Placement Guide", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
        Text(
            "Before analysis starts, place the sensor unit correctly so the collected data reflects real soil conditions.",
            style = MaterialTheme.typography.bodyMedium
        )
        Spacer(modifier = Modifier.height(20.dp))

        val tips = listOf(
            "Place the unit in representative soil, not in the wettest or driest corner.",
            "Keep the main device body above the splash zone and safe from standing water.",
            "Insert the moisture probe near the root-zone depth of the intended crop.",
            "Avoid field edges, water channels, bunds, or heavy shade points.",
            "Leave the device undisturbed during the initial soil analysis period."
        )

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(modifier = Modifier.padding(16.dp)) {
                Text("How to place the device", style = MaterialTheme.typography.titleMedium)
                Spacer(modifier = Modifier.height(12.dp))
                tips.forEachIndexed { index, tip ->
                    Row(
                        modifier = Modifier.padding(vertical = 6.dp),
                        verticalAlignment = Alignment.Top
                    ) {
                        Surface(
                            shape = CircleShape,
                            color = MaterialTheme.colorScheme.primary,
                            modifier = Modifier.size(26.dp)
                        ) {
                            Box(contentAlignment = Alignment.Center) {
                                Text(
                                    "${index + 1}",
                                    color = MaterialTheme.colorScheme.onPrimary,
                                    style = MaterialTheme.typography.labelMedium
                                )
                            }
                        }
                        Spacer(modifier = Modifier.width(12.dp))
                        Text(tip, modifier = Modifier.weight(1f))
                    }
                }
            }
        }

        Spacer(modifier = Modifier.height(20.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            OutlinedButton(onClick = onBack) { Text("Back to Setup") }
            Button(onClick = onContinue) { Text("Continue to Calibration") }
        }
    }
}
