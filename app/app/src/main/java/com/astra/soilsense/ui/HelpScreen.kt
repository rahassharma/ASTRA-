package com.astra.soilsense.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp

/** Native port of Core_UI.html's page-help: FAQ list and contact support. */
@Composable
fun HelpScreen() {
    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(20.dp)
    ) {
        Text("Help & Support", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
        Text("Get answers to common questions and support.", style = MaterialTheme.typography.bodyMedium)
        Spacer(modifier = Modifier.height(16.dp))

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(modifier = Modifier.padding(16.dp)) {
                Text("Frequently Asked Questions", style = MaterialTheme.typography.titleMedium)
                Spacer(modifier = Modifier.height(12.dp))
                FaqItem(
                    "How often does the sensor sync?",
                    "Readings are updated every 15 minutes via Bluetooth or LoRa depending on setup."
                )
                FaqItem(
                    "When should I reset?",
                    "Reset only when you want to start again from device setup and fresh soil analysis."
                )
                FaqItem(
                    "Why is crop selection after analysis?",
                    "The system needs baseline soil behaviour before giving reliable sowing suggestions."
                )
            }
        }

        Spacer(modifier = Modifier.height(16.dp))

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(modifier = Modifier.padding(16.dp)) {
                Text("Contact Support", style = MaterialTheme.typography.titleMedium)
                Spacer(modifier = Modifier.height(12.dp))
                Text("Email support", fontWeight = FontWeight.SemiBold)
                Text("support@astra.local", style = MaterialTheme.typography.bodyMedium)
                Spacer(modifier = Modifier.height(8.dp))
                Text(
                    "Use support contact for sensor setup problems, dashboard errors, price issues, " +
                        "or help understanding crop care actions.",
                    style = MaterialTheme.typography.bodySmall
                )
            }
        }

        Spacer(modifier = Modifier.height(16.dp))

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(modifier = Modifier.padding(16.dp)) {
                Text("Proper visual manual", style = MaterialTheme.typography.titleMedium)
                Spacer(modifier = Modifier.height(12.dp))
                FaqItem("Step 1 -- Setup", "Connect the device and name the field sensor clearly.")
                FaqItem("Step 2 -- Soil analysis", "Let ASTRA run for a few days before sowing so the recommendation is based on actual soil behaviour.")
                FaqItem("Step 3 -- Confirm crop", "Pick one crop from the recommendation list and confirm it to enter the main dashboard.")
                FaqItem("Step 4 -- Daily use", "Use Dashboard for status, Water Plan for irrigation estimate, and Help whenever the farmer needs support.")
            }
        }
    }
}

@Composable
private fun FaqItem(question: String, answer: String) {
    Column(modifier = Modifier.padding(vertical = 6.dp)) {
        Text(question, fontWeight = FontWeight.SemiBold)
        Text(answer, style = MaterialTheme.typography.bodySmall)
    }
}
