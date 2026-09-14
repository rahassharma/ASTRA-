package com.astra.soilsense.ui

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.astra.soilsense.data.AdvisoryResult
import com.astra.soilsense.data.SensorReading
import com.astra.soilsense.ui.data.crops
import com.astra.soilsense.ui.data.offlineSuitabilityScore
import kotlin.math.roundToInt

private data class RankedCrop(
    val name: String,
    val score: Int,
    val notViable: Boolean,
    val maturityDays: Int,
    val category: String,
    val priceLabel: String?,
    val isLivePrice: Boolean,
    val riskPct: Double?,
    val rejectionReason: String?
)

/** Native port of Core_UI.html's page-recommendations: crop suitability grid, live mandi
 *  price table, and IMD/AWS weather banner, backed by POST /api/compute-full-advisory when
 *  reachable and falling back to the local crop database (ui/data/CropData.kt) otherwise. */
@Composable
fun RecommendationsScreen(
    advisory: AdvisoryResult?,
    loading: Boolean,
    reading: SensorReading?,
    selectedCrop: String?,
    onSelectCrop: (String) -> Unit,
    onConfirmCrop: () -> Unit,
    onFetch: () -> Unit
) {
    LaunchedEffect(Unit) { onFetch() }

    val ranked = rankCrops(advisory, reading)
    val allNotViable = ranked.isNotEmpty() && ranked.all { it.notViable }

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
            Column(modifier = Modifier.weight(1f)) {
                Text("Crop Selection Page", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
                Text(
                    "These are the best available crop options for sowing based on the soil data " +
                        "gathered during setup. Select one crop first, then confirm it.",
                    style = MaterialTheme.typography.bodyMedium
                )
            }
        }
        Spacer(modifier = Modifier.height(12.dp))
        Button(onClick = onConfirmCrop, enabled = selectedCrop != null) { Text("Confirm Crop") }
        Spacer(modifier = Modifier.height(16.dp))

        Text(
            "Market prices shown below are powered by a live mandi/eNAM feed via the ASTRA backend. " +
                "IMD weather analytics are natively integrated where reachable.",
            style = MaterialTheme.typography.bodySmall
        )
        Spacer(modifier = Modifier.height(12.dp))

        if (loading) {
            Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                CircularProgressIndicator(modifier = Modifier.size(20.dp), strokeWidth = 2.dp)
                Spacer(modifier = Modifier.width(10.dp))
                Text("Fetching latest market prices & IMD data...")
            }
            Spacer(modifier = Modifier.height(12.dp))
        }

        val forecastToday = advisory?.forecastDays?.firstOrNull()
        if (advisory?.awsCurrTemp != null) {
            AdvisoryBanner(
                title = "Live AWS Sensor" + (advisory.awsStation?.let { " -- $it" } ?: ""),
                body = "${advisory.awsCurrTemp}°C current" +
                    (forecastToday?.rainProbPercent?.let { " · ${it.roundToInt()}% rain chance" } ?: "")
            )
        } else if (forecastToday != null) {
            AdvisoryBanner(
                title = "IMD Forecast",
                body = "Today: ${forecastToday.tMaxC ?: "--"}°C max / ${forecastToday.tMinC ?: "--"}°C min · " +
                    "${forecastToday.rainProbPercent?.roundToInt() ?: "--"}% rain"
            )
        }

        if (allNotViable) {
            Spacer(modifier = Modifier.height(12.dp))
            Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)) {
                Column(modifier = Modifier.padding(12.dp)) {
                    Text(
                        "No crop currently clears the agronomic thresholds",
                        fontWeight = FontWeight.Bold,
                        color = MaterialTheme.colorScheme.onErrorContainer
                    )
                    Text(
                        "Current field readings are outside the viable range for every crop right now. " +
                            "The closest matches are shown below for reference only.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onErrorContainer
                    )
                }
            }
        }

        val mandiRecords = advisory?.mandiData?.records.orEmpty()
        if (mandiRecords.isNotEmpty()) {
            Spacer(modifier = Modifier.height(12.dp))
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(modifier = Modifier.padding(16.dp)) {
                    Text(
                        "Live Mandi -- ${advisory?.mandiData?.district ?: ""}",
                        style = MaterialTheme.typography.titleMedium
                    )
                    Spacer(modifier = Modifier.height(10.dp))
                    Column(modifier = Modifier.horizontalScroll(rememberScrollState())) {
                        Row(modifier = Modifier.padding(bottom = 4.dp)) {
                            HeaderCell("Commodity")
                            HeaderCell("Variety")
                            HeaderCell("Min ₹")
                            HeaderCell("Modal ₹")
                            HeaderCell("Max ₹")
                            HeaderCell("Market")
                        }
                        mandiRecords.forEach { r ->
                            Row {
                                Cell(r.commodity)
                                Cell(r.variety ?: "--")
                                Cell("₹${r.minPrice.roundToInt()}")
                                Cell("₹${r.modalPrice.roundToInt()}")
                                Cell("₹${r.maxPrice.roundToInt()}")
                                Cell(r.market)
                            }
                        }
                    }
                }
            }
        }

        Spacer(modifier = Modifier.height(16.dp))

        ranked.forEach { crop ->
            Spacer(modifier = Modifier.height(10.dp))
            CropCard(crop = crop, selected = crop.name == selectedCrop, onClick = { onSelectCrop(crop.name) })
        }
    }
}

@Composable
private fun AdvisoryBanner(title: String, body: String) {
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(modifier = Modifier.padding(12.dp)) {
            Text(title, fontWeight = FontWeight.SemiBold)
            Text(body, style = MaterialTheme.typography.bodySmall)
        }
    }
}

@Composable
private fun HeaderCell(text: String) {
    Text(text, modifier = Modifier.width(100.dp), fontWeight = FontWeight.SemiBold, style = MaterialTheme.typography.labelSmall)
}

@Composable
private fun Cell(text: String) {
    Text(text, modifier = Modifier.width(100.dp), style = MaterialTheme.typography.bodySmall)
}

@Composable
private fun CropCard(crop: RankedCrop, selected: Boolean, onClick: () -> Unit) {
    Card(
        modifier = Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(
            containerColor = if (selected) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surface
        ),
        onClick = onClick
    ) {
        Column(modifier = Modifier.padding(16.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Text(crop.name, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                AssistChip(
                    onClick = {},
                    label = { Text(if (crop.notViable) "Not viable now (${crop.score})" else "Suitability ${crop.score}") }
                )
            }
            Spacer(modifier = Modifier.height(6.dp))
            Text(
                crop.rejectionReason?.takeIf { crop.notViable } ?: crops[crop.name]?.note.orEmpty(),
                style = MaterialTheme.typography.bodySmall
            )
            Spacer(modifier = Modifier.height(10.dp))
            FlowRowChips(crop)
            Spacer(modifier = Modifier.height(10.dp))
            LinearProgressIndicator(
                progress = { crop.score / 100f },
                modifier = Modifier.fillMaxWidth()
            )
        }
    }
}

@Composable
private fun FlowRowChips(crop: RankedCrop) {
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        AssistChip(onClick = {}, label = { Text("Maturity ${crop.maturityDays}d") })
        crop.priceLabel?.let {
            AssistChip(onClick = {}, label = { Text(if (crop.isLivePrice) "Live: $it" else "MSP: $it") })
        }
        crop.riskPct?.takeIf { it > 0 }?.let {
            AssistChip(onClick = {}, label = { Text("Weather risk -${it.roundToInt()}%") })
        }
        AssistChip(onClick = {}, label = { Text(crop.category) })
    }
}

private fun rankCrops(advisory: AdvisoryResult?, reading: SensorReading?): List<RankedCrop> {
    val matrix = advisory?.profitabilityMatrix
    if (matrix != null && matrix.isNotEmpty()) {
        val viable = matrix.mapNotNull { entry ->
            if (entry.rejectionReason != null) return@mapNotNull null
            val cropName = crops.keys.find { it.equals(entry.cropKey, ignoreCase = true) } ?: entry.cropKey
            val score = (((entry.paretoScore ?: 0.0) * 100).roundToInt()).coerceIn(0, 100)
            RankedCrop(
                name = cropName,
                score = score,
                notViable = false,
                maturityDays = entry.maturityDays ?: crops[cropName]?.maturityDays ?: 0,
                category = crops[cropName]?.category ?: "Crop",
                priceLabel = entry.mandiPriceRsQtl?.let { "₹${it.roundToInt()}/qtl" },
                isLivePrice = entry.priceSource?.startsWith("LIVE") == true,
                riskPct = entry.riskPenaltyPct,
                rejectionReason = null
            )
        }.sortedByDescending { it.score }

        if (viable.isNotEmpty()) return viable

        return matrix.mapNotNull { entry ->
            val cropName = crops.keys.find { it.equals(entry.cropKey, ignoreCase = true) } ?: entry.cropKey
            val score = (((entry.soilFitness ?: 0.0) * 100).roundToInt()).coerceIn(0, 100)
            RankedCrop(
                name = cropName,
                score = score,
                notViable = true,
                maturityDays = entry.maturityDays ?: crops[cropName]?.maturityDays ?: 0,
                category = crops[cropName]?.category ?: "Crop",
                priceLabel = entry.mandiPriceRsQtl?.let { "₹${it.roundToInt()}/qtl" },
                isLivePrice = false,
                riskPct = entry.riskPenaltyPct,
                rejectionReason = entry.rejectionReason
            )
        }.sortedByDescending { it.score }.take(6)
    }

    // Offline fallback: local heuristic scoring against the live reading (see CropData.kt).
    return crops.entries.map { (name, info) ->
        val score = offlineSuitabilityScore(
            info,
            reading?.moisturePct?.toDouble(),
            reading?.soilTempC?.toDouble(),
            reading?.ecValue?.toDouble()
        )
        RankedCrop(
            name = name,
            score = score,
            notViable = false,
            maturityDays = info.maturityDays,
            category = info.category,
            priceLabel = null,
            isLivePrice = false,
            riskPct = null,
            rejectionReason = null
        )
    }.filter { it.score > 20 }.sortedByDescending { it.score }
}
