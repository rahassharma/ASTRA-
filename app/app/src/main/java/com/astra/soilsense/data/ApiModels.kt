package com.astra.soilsense.data

import org.json.JSONObject

/**
 * Plain data holders for the JSON this app exchanges with astra_backend.py and with
 * Supabase Auth. Kept as simple classes (not Gson/Moshi-annotated) because everything
 * is parsed by hand in [BackendApiClient] / [SupabaseAuthClient] with org.json -- there
 * just isn't enough JSON traffic here to justify a serialization library dependency.
 */

/** One reading cycle read off the Arduino over BLE, ready to POST to /api/sensor-reading. */
data class SensorReading(
    val moisturePct: Float,
    val soilTempC: Float,
    val airTempC: Float,
    val humidityPct: Float,
    val ecValue: Float,
    val lightLux: Float
)

/** Response shape from GET /api/watering/decision (see astra_backend.py's do_GET route). */
data class WateringDecision(
    val shouldWater: Boolean?,
    val reason: String,
    val state: String,
    val confidence: Double?,
    val pendingDeadline: String?
)

/** Response shape from a successful Supabase Auth call (sign-in or sign-up). */
data class SupabaseSession(
    val accessToken: String,
    val refreshToken: String?,
    val userId: String,
    val userEmail: String?
)

// ---------------------------------------------------------------------------------------
// Onboarding / analysis / recommendations models -- these mirror the JSON shapes Core_UI.html's
// fetchWithFallback() calls exchange with astra_backend.py (see extracted.js: startAnalysisCollection(),
// postSensorReadingAndRefreshProgress(), fetchBackendData(), renderBackendStatus()).
// ---------------------------------------------------------------------------------------

/** Response of POST /api/analysis-start {days}. */
data class AnalysisStartResult(
    val sessionId: String?,
    val targetDays: Int
)

/** Response of POST /api/analysis-status -- the summary rendered into analysisSummaryList. */
data class AnalysisStatus(
    val readingsCollected: Int,
    val daysDone: Int,
    val targetDays: Int,
    val avgMoisturePct: Double?,
    val avgSoilTempC: Double?,
    val avgAirTempC: Double?,
    val avgHumidityPct: Double?,
    val raw: JSONObject
)

/** One row of the backend's profitability_matrix inside compute-full-advisory's response. */
data class CropProfitabilityEntry(
    val cropKey: String,
    val cropName: String,
    val profitRsPerHa: Double?,
    val mandiPriceRsQtl: Double?,
    val marketName: String?,
    val priceSource: String?,
    val riskPenaltyPct: Double?,
    val predictedYieldQtlHa: Double?,
    val maturityDays: Int?,
    val paretoScore: Double?,
    val soilFitness: Double?,
    val rejectionReason: String?
)

/** One live mandi price row (data.gov.in / eNAM) inside compute-full-advisory's response. */
data class MandiRecord(
    val commodity: String,
    val variety: String?,
    val minPrice: Double,
    val modalPrice: Double,
    val maxPrice: Double,
    val market: String,
    val arrivalDate: String?
)

data class MandiData(
    val district: String,
    val totalCommodities: Int,
    val records: List<MandiRecord>
)

data class ForecastDay(
    val dayName: String,
    val tMaxC: Double?,
    val tMinC: Double?,
    val rainProbPercent: Double?,
    val rainVolumeMm: Double?
)

/** Full response of POST /api/compute-full-advisory. */
data class AdvisoryResult(
    val profitabilityMatrix: List<CropProfitabilityEntry>,
    val mandiData: MandiData?,
    val forecastDays: List<ForecastDay>,
    val awsStation: String?,
    val awsCurrTemp: Double?,
    val raw: JSONObject
)

/** Response of GET /api/status -- used by SetupScreen's market/weather connector cards. */
data class BackendStatus(
    val mandiApiConfigured: Boolean,
    val mandiLivePricesLoaded: Int,
    val mandiCacheAgeSeconds: Long?,
    val imdCacheAvailable: Boolean,
    val imdTokenValid: Boolean
)

/** Shape documented (and consumed defensively) by Core_UI.html for GET/POST /api/device/status
 *  and /api/device/connect -- see applyDeviceStatus() there. Never actually the primary path
 *  for the native app (AstraBleManager holds the real GATT link, same as the web app's own
 *  Web Bluetooth code holds it in-browser rather than on the backend), but useful as an
 *  optional secondary status source, e.g. when the backend has its own last-known reading. */
data class DeviceStatus(
    val connected: Boolean,
    val bleAvailable: Boolean,
    val lastError: String?,
    val lastReadingAgeSeconds: Double?
)

/** One row of GET /api/v1/market/mandi-prices or /api/market/crop-profitability. */
data class MarketMandiPrice(
    val commodity: String,
    val variety: String?,
    val market: String,
    val minPrice: Double,
    val modalPrice: Double,
    val maxPrice: Double
)

data class CropProfitability(
    val cropKey: String,
    val profitRsPerHa: Double?,
    val mandiPriceRsQtl: Double?
)

data class CropOptimization(
    val cropKey: String,
    val recommendedAction: String?,
    val notes: String?
)

/** One entry of /api/v1/vernacular/languages or /api/languages -- same shape as Core_UI.html's
 *  hardcoded `languages` array (see extracted.js), just sourced from the network instead. */
data class LanguageOption(
    val code: String,
    val label: String,
    val dir: String
)
