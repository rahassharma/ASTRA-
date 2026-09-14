package com.astra.soilsense.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.astra.soilsense.data.AnalysisStatus
import com.astra.soilsense.data.SensorReading

/** Native port of Core_UI.html's page-analysis: the day-progress ring, collect/start/stop
 *  controls for automatic sampling, and a summary list of what's been gathered so far. */
@Composable
fun AnalysisScreen(
    targetDays: Int,
    status: AnalysisStatus?,
    running: Boolean,
    error: String?,
    reading: SensorReading?,
    onCollectSample: () -> Unit,
    onStart: () -> Unit,
    onStop: () -> Unit,
    onSeeRecommendations: () -> Unit
) {
    val daysDone = status?.daysDone ?: 0
    val progress = if (targetDays > 0) (daysDone.toFloat() / targetDays.toFloat()).coerceIn(0f, 1f) else 0f

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(20.dp)
    ) {
        Text("Initial Soil Analysis Mode", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
        Text(
            "Run for a few days, gather readings, and let the system understand the field before sowing advice is shown.",
            style = MaterialTheme.typography.bodyMedium
        )
        Spacer(modifier = Modifier.height(16.dp))

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(
                modifier = Modifier.padding(16.dp).fillMaxWidth(),
                horizontalAlignment = Alignment.CenterHorizontally
            ) {
                Text("Analysis day ring", style = MaterialTheme.typography.titleMedium)
                Spacer(modifier = Modifier.height(16.dp))
                ProgressRing(progress = progress, label = "$daysDone / $targetDays days")
                Spacer(modifier = Modifier.height(10.dp))
                Text(
                    "${status?.readingsCollected ?: 0} readings collected",
                    style = MaterialTheme.typography.bodySmall
                )
                if (reading == null) {
                    Text(
                        "Connect the sensor device to begin collecting readings.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.error
                    )
                }
                Spacer(modifier = Modifier.height(16.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = onCollectSample, enabled = reading != null) {
                        Text("Collect Today's Sample")
                    }
                }
                Spacer(modifier = Modifier.height(8.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(onClick = onStart, enabled = !running) { Text("Start/Resume Automatic Collection") }
                    OutlinedButton(onClick = onStop, enabled = running) { Text("Stop Automatic Collection") }
                }
                Spacer(modifier = Modifier.height(10.dp))
                Text(
                    if (running) "Automatic sampling is running in the background." else "Automatic sampling is stopped.",
                    style = MaterialTheme.typography.bodySmall
                )
                if (error != null) {
                    Spacer(modifier = Modifier.height(6.dp))
                    Text(error, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
                }
            }
        }

        Spacer(modifier = Modifier.height(16.dp))

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(modifier = Modifier.padding(16.dp)) {
                Text("Analysis summary", style = MaterialTheme.typography.titleMedium)
                Spacer(modifier = Modifier.height(10.dp))
                if (status == null) {
                    Text("No readings yet. Start automatic collection or connect the device.")
                } else {
                    SummaryRow("Readings collected", "${status.readingsCollected}")
                    SummaryRow("Days completed", "${status.daysDone} / ${status.targetDays}")
                    status.avgMoisturePct?.let { SummaryRow("Avg. moisture", "%.1f%%".format(it)) }
                    status.avgSoilTempC?.let { SummaryRow("Avg. soil temp", "%.1f°C".format(it)) }
                    status.avgAirTempC?.let { SummaryRow("Avg. air temp", "%.1f°C".format(it)) }
                    status.avgHumidityPct?.let { SummaryRow("Avg. humidity", "%.1f%%".format(it)) }
                }
            }
        }

        Spacer(modifier = Modifier.height(16.dp))

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(modifier = Modifier.padding(16.dp)) {
                Text("When analysis is done", style = MaterialTheme.typography.titleMedium)
                Spacer(modifier = Modifier.height(6.dp))
                Text(
                    "ASTRA will recommend the best sowing options using the collected field profile.",
                    style = MaterialTheme.typography.bodySmall
                )
                Spacer(modifier = Modifier.height(12.dp))
                Button(onClick = onSeeRecommendations, modifier = Modifier.fillMaxWidth()) {
                    Text("See Sowing Recommendations")
                }
            }
        }
    }
}

@Composable
private fun SummaryRow(label: String, value: String) {
    Row(
        modifier = Modifier.fillMaxWidth().padding(vertical = 4.dp),
        horizontalArrangement = Arrangement.SpaceBetween
    ) {
        Text(label)
        Text(value, fontWeight = FontWeight.SemiBold)
    }
}

@Composable
private fun ProgressRing(progress: Float, label: String) {
    val trackColor = MaterialTheme.colorScheme.surfaceVariant
    val progressColor = MaterialTheme.colorScheme.primary
    Box(contentAlignment = Alignment.Center, modifier = Modifier.size(140.dp)) {
        Canvas(modifier = Modifier.size(140.dp)) {
            val stroke = Stroke(width = 14f, cap = StrokeCap.Round)
            drawArc(
                color = trackColor,
                startAngle = -90f,
                sweepAngle = 360f,
                useCenter = false,
                style = stroke,
                size = Size(size.width, size.height)
            )
            drawArc(
                color = progressColor,
                startAngle = -90f,
                sweepAngle = 360f * progress,
                useCenter = false,
                style = stroke,
                size = Size(size.width, size.height)
            )
        }
        Text(label, fontWeight = FontWeight.Bold)
    }
}
