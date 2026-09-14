package com.astra.soilsense.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit

/**
 * Talks to astra_backend.py, hosted on Render in production -- the same JSON routes
 * Core_UI.html's fetchWithFallback() calls (see extracted.js). This is the ONLY place the
 * native app talks HTTP to the backend; BLE stays entirely local via AstraBleManager, and
 * the backend never touches the Arduino directly (it has no Bluetooth radio of its own --
 * exactly like Core_UI.html's own architecture, where the browser tab -- not the server --
 * holds the Web Bluetooth GATT link).
 *
 * Endpoints confirmed against Core_UI.html/extracted.js's actual fetchWithFallback() calls:
 * /api/analysis-start, /api/analysis-status, /api/sensor-reading, /api/watering/decision,
 * /api/watering/override, /api/watering/farmer-response, /api/compute-full-advisory,
 * /api/status, /api/force-refresh. The /api/device/connect, /api/device/status,
 * /api/v1/market endpoints, and /api/v1/vernacular/languages routes are not actually called anywhere
 * in Core_UI.html (device pairing and language selection are handled client-side there too),
 * so their request/response shapes below are a best-effort guess at a REST-ish convention
 * consistent with the rest of this API, kept isolated behind their own methods so they are
 * easy to correct once astra_backend.py's exact routes are available to check against.
 */
class BackendApiClient(private val baseUrl: String) {

    private val client = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(20, TimeUnit.SECONDS)
        .build()

    private val jsonMedia = "application/json".toMediaType()

    // ---- sensing / watering (already wired into AppViewModel's live loop) ----------------

    /** POST /api/sensor-reading -- pushes one reading pulled off the Arduino over BLE. */
    suspend fun postSensorReading(reading: SensorReading): Unit = withContext(Dispatchers.IO) {
        val body = JSONObject().apply {
            put("moisture_pct", reading.moisturePct)
            put("soil_temp_c", reading.soilTempC)
            put("air_temp_c", reading.airTempC)
            put("humidity_pct", reading.humidityPct)
        }.toString().toRequestBody(jsonMedia)

        val request = Request.Builder()
            .url("$baseUrl/api/sensor-reading")
            .post(body)
            .build()

        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) {
                throw IOException("sensor-reading upload failed: HTTP ${response.code}")
            }
        }
    }

    /** GET /api/watering/decision -- safe-to-poll read of the engine's current state. */
    suspend fun getWateringDecision(): WateringDecision = withContext(Dispatchers.IO) {
        val request = Request.Builder()
            .url("$baseUrl/api/watering/decision")
            .get()
            .build()

        client.newCall(request).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful || text.isBlank()) {
                throw IOException("watering/decision fetch failed: HTTP ${response.code}")
            }
            val json = JSONObject(text)
            // astra_backend.py's watering/decision route nests the actual decision under
            // "last_decision" (see extracted.js's pollWateringStatus()); fall back to a
            // flat top-level shape too, so either server convention parses correctly.
            val decisionJson = json.optJSONObject("last_decision") ?: json
            WateringDecision(
                shouldWater = if (decisionJson.isNull("should_water")) null else decisionJson.optBoolean("should_water"),
                reason = decisionJson.optString("reason", ""),
                state = decisionJson.optString("state", ""),
                confidence = if (decisionJson.has("confidence") && !decisionJson.isNull("confidence")) decisionJson.optDouble("confidence") else null,
                pendingDeadline = if (decisionJson.isNull("pending_deadline")) null else decisionJson.optString("pending_deadline")
            )
        }
    }

    /** POST /api/watering/override -- mode is one of "auto", "force", "prevent". */
    suspend fun setWateringOverride(mode: String): Unit = withContext(Dispatchers.IO) {
        val body = JSONObject().apply { put("override", mode) }.toString().toRequestBody(jsonMedia)
        val request = Request.Builder()
            .url("$baseUrl/api/watering/override")
            .post(body)
            .build()

        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) {
                throw IOException("watering/override failed: HTTP ${response.code}")
            }
        }
    }

    /** POST /api/watering/farmer-response {response: Boolean} -- answers an ASK_FARMER prompt. */
    suspend fun farmerResponse(answer: Boolean): Unit = withContext(Dispatchers.IO) {
        val body = JSONObject().apply { put("response", answer) }.toString().toRequestBody(jsonMedia)
        val request = Request.Builder()
            .url("$baseUrl/api/watering/farmer-response")
            .post(body)
            .build()
        client.newCall(request).execute().use { response ->
            // 409 = nothing pending anymore (deadline already elapsed / already answered) --
            // same "not an error" handling as extracted.js's respondToFarmerPrompt().
            if (!response.isSuccessful && response.code != 409) {
                throw IOException("farmer-response failed: HTTP ${response.code}")
            }
        }
    }

    // ---- onboarding: setup / placement / region / analysis --------------------------------

    /** POST /api/analysis-start {days} -- begins the multi-day (or single-reading test mode)
     *  initial soil analysis session. `days` is an Int day count, or null for the
     *  "1 Reading (TESTING ONLY)" option. */
    suspend fun startAnalysis(days: Int?): AnalysisStartResult = withContext(Dispatchers.IO) {
        val body = JSONObject().apply {
            put("days", days ?: JSONObject.NULL)
        }.toString().toRequestBody(jsonMedia)
        val request = Request.Builder()
            .url("$baseUrl/api/analysis-start")
            .post(body)
            .build()
        client.newCall(request).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IOException("analysis-start failed: HTTP ${response.code}")
            val json = if (text.isNotBlank()) JSONObject(text) else JSONObject()
            AnalysisStartResult(
                sessionId = json.optString("session_id", null),
                targetDays = days ?: 1
            )
        }
    }

    /** POST /api/analysis-status -- polls readings collected so far for the active session. */
    suspend fun getAnalysisStatus(targetDays: Int): AnalysisStatus = withContext(Dispatchers.IO) {
        val request = Request.Builder()
            .url("$baseUrl/api/analysis-status")
            .post(JSONObject().toString().toRequestBody(jsonMedia))
            .build()
        client.newCall(request).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful || text.isBlank()) {
                throw IOException("analysis-status failed: HTTP ${response.code}")
            }
            val json = JSONObject(text)
            val readingsCollected = json.optInt("readings_collected", 0)
            AnalysisStatus(
                readingsCollected = readingsCollected,
                daysDone = (readingsCollected / 25).coerceAtMost(targetDays),
                targetDays = targetDays,
                avgMoisturePct = json.optDoubleOrNull("avg_moisture_pct"),
                avgSoilTempC = json.optDoubleOrNull("avg_soil_temp_c"),
                avgAirTempC = json.optDoubleOrNull("avg_air_temp_c"),
                avgHumidityPct = json.optDoubleOrNull("avg_humidity_pct"),
                raw = json
            )
        }
    }

    // ---- recommendations: market + weather advisory ---------------------------------------

    /** POST /api/compute-full-advisory -- the big one: crop profitability matrix, live mandi
     *  prices, and IMD/AWS weather, all keyed off the field's latest reading + region. */
    suspend fun computeFullAdvisory(
        rawMoisture: Double,
        soilTemp: Double,
        airTemp: Double,
        humidity: Double,
        tdsPpm: Double,
        lightLux: Double,
        language: String,
        cropType: String,
        landSizeHa: Double,
        regionState: String,
        regionDistrict: String
    ): AdvisoryResult = withContext(Dispatchers.IO) {
        val body = JSONObject().apply {
            put("raw_moisture", rawMoisture)
            put("soil_temp", soilTemp)
            put("air_temp", airTemp)
            put("humidity", humidity)
            put("tds_ppm", tdsPpm)
            put("light_lux", lightLux)
            put("language", language)
            put("crop_type", cropType)
            put("land_size_ha", landSizeHa)
            put("region_state", regionState)
            put("region_district", regionDistrict)
        }.toString().toRequestBody(jsonMedia)

        val request = Request.Builder()
            .url("$baseUrl/api/compute-full-advisory")
            .post(body)
            .build()

        client.newCall(request).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful || text.isBlank()) {
                throw IOException("compute-full-advisory failed: HTTP ${response.code}")
            }
            parseAdvisory(JSONObject(text))
        }
    }

    private fun parseAdvisory(json: JSONObject): AdvisoryResult {
        val matrix = json.optJSONArray("profitability_matrix")?.let { arr ->
            (0 until arr.length()).map { i ->
                val c = arr.getJSONObject(i)
                CropProfitabilityEntry(
                    cropKey = c.optString("crop_key", ""),
                    cropName = c.optString("crop_name", c.optString("crop_key", "")),
                    profitRsPerHa = c.optDoubleOrNull("profit_rs_per_ha"),
                    mandiPriceRsQtl = c.optDoubleOrNull("mandi_price_rs_qtl"),
                    marketName = c.optString("market_name", null),
                    priceSource = c.optString("price_source", null),
                    riskPenaltyPct = c.optDoubleOrNull("risk_penalty_pct"),
                    predictedYieldQtlHa = c.optDoubleOrNull("predicted_yield_qtl_ha"),
                    maturityDays = if (c.has("maturity_days") && !c.isNull("maturity_days")) c.optInt("maturity_days") else null,
                    paretoScore = c.optDoubleOrNull("pareto_score"),
                    soilFitness = c.optDoubleOrNull("soil_fitness"),
                    rejectionReason = c.optString("rejection_reason", null)
                )
            }
        } ?: emptyList()

        val mandiJson = json.optJSONObject("live_mandi_data")
        val mandiData = mandiJson?.let {
            val records = it.optJSONArray("records")?.let { arr ->
                (0 until arr.length()).map { i ->
                    val r = arr.getJSONObject(i)
                    MandiRecord(
                        commodity = r.optString("commodity", ""),
                        variety = r.optString("variety", null),
                        minPrice = r.optDouble("min_price", 0.0),
                        modalPrice = r.optDouble("modal_price", 0.0),
                        maxPrice = r.optDouble("max_price", 0.0),
                        market = r.optString("market", ""),
                        arrivalDate = r.optString("arrival_date", null)
                    )
                }
            } ?: emptyList()
            MandiData(
                district = it.optString("district", ""),
                totalCommodities = it.optInt("total_commodities", 0),
                records = records
            )
        }

        val forecastDays = json.optJSONObject("imd_5day_forecast")
            ?.optJSONArray("forecast_days")
            ?.let { arr ->
                (0 until arr.length()).map { i ->
                    val d = arr.getJSONObject(i)
                    ForecastDay(
                        dayName = d.optString("day_name", ""),
                        tMaxC = d.optDoubleOrNull("t_max_c"),
                        tMinC = d.optDoubleOrNull("t_min_c"),
                        rainProbPercent = d.optDoubleOrNull("rain_prob_percent"),
                        rainVolumeMm = d.optDoubleOrNull("rain_volume_mm")
                    )
                }
            } ?: emptyList()

        val aws = json.optJSONObject("aws_current_conditions")

        return AdvisoryResult(
            profitabilityMatrix = matrix,
            mandiData = mandiData,
            forecastDays = forecastDays,
            awsStation = aws?.optString("station", null),
            awsCurrTemp = aws?.optDoubleOrNull("curr_temp"),
            raw = json
        )
    }

    /** POST /api/force-refresh {region_state, region_district} -- kicks the backend into
     *  re-pulling IMD/Mandi data for a newly-selected region (fire-and-forget on the web app;
     *  exposed here so RegionScreen can await it before navigating on). */
    suspend fun forceRefresh(regionState: String, regionDistrict: String): Unit = withContext(Dispatchers.IO) {
        val body = JSONObject().apply {
            put("region_state", regionState)
            put("region_district", regionDistrict)
        }.toString().toRequestBody(jsonMedia)
        val request = Request.Builder()
            .url("$baseUrl/api/force-refresh")
            .post(body)
            .build()
        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) throw IOException("force-refresh failed: HTTP ${response.code}")
        }
    }

    /** GET /api/status -- native/health flags for the market + weather connector cards on
     *  SetupScreen (mirrors extracted.js's renderBackendStatus()). */
    suspend fun getStatus(): BackendStatus = withContext(Dispatchers.IO) {
        val request = Request.Builder().url("$baseUrl/api/status").get().build()
        client.newCall(request).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful || text.isBlank()) {
                throw IOException("status fetch failed: HTTP ${response.code}")
            }
            val json = JSONObject(text)
            BackendStatus(
                mandiApiConfigured = json.optBoolean("mandi_api_configured", false),
                mandiLivePricesLoaded = json.optInt("mandi_live_prices_loaded", 0),
                mandiCacheAgeSeconds = if (json.has("mandi_cache_age_seconds") && !json.isNull("mandi_cache_age_seconds")) json.optLong("mandi_cache_age_seconds") else null,
                imdCacheAvailable = json.optBoolean("imd_cache_available", false),
                imdTokenValid = json.optBoolean("imd_token_valid", false)
            )
        }
    }

    // ---- device (optional secondary status source; see class doc comment) -----------------

    /** GET /api/device/status -- best-guess shape; not actually used by Core_UI.html's own
     *  fetch calls (the browser holds the real BLE link itself, exactly like this app's
     *  AstraBleManager does), kept only as an optional secondary status source. */
    suspend fun getDeviceStatus(): DeviceStatus = withContext(Dispatchers.IO) {
        val request = Request.Builder().url("$baseUrl/api/device/status").get().build()
        client.newCall(request).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful || text.isBlank()) {
                throw IOException("device/status failed: HTTP ${response.code}")
            }
            parseDeviceStatus(JSONObject(text))
        }
    }

    /** POST /api/device/connect {device_name} -- best-guess shape, see getDeviceStatus() doc. */
    suspend fun postDeviceConnect(deviceName: String): DeviceStatus = withContext(Dispatchers.IO) {
        val body = JSONObject().apply { put("device_name", deviceName) }.toString().toRequestBody(jsonMedia)
        val request = Request.Builder().url("$baseUrl/api/device/connect").post(body).build()
        client.newCall(request).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IOException("device/connect failed: HTTP ${response.code}")
            parseDeviceStatus(if (text.isNotBlank()) JSONObject(text) else JSONObject())
        }
    }

    private fun parseDeviceStatus(json: JSONObject): DeviceStatus = DeviceStatus(
        connected = json.optBoolean("connected", false),
        bleAvailable = json.optBoolean("ble_available", true),
        lastError = json.optString("last_error", null),
        lastReadingAgeSeconds = json.optDoubleOrNull("last_reading_age_seconds")
    )

    // ---- market data (best-guess shapes -- see class doc comment) -------------------------

    /** GET /api/v1/market/mandi-prices?state=..&district=.. */
    suspend fun getMandiPrices(state: String, district: String): List<MarketMandiPrice> =
        withContext(Dispatchers.IO) {
            val url = ("$baseUrl/api/v1/market/mandi-prices".toHttpUrlOrNull()
                ?: throw IOException("bad base URL"))
                .newBuilder()
                .addQueryParameter("state", state)
                .addQueryParameter("district", district)
                .build()
            val request = Request.Builder().url(url).get().build()
            client.newCall(request).execute().use { response ->
                val text = response.body?.string().orEmpty()
                if (!response.isSuccessful || text.isBlank()) return@withContext emptyList()
                val arr = JSONObject(text).optJSONArray("records") ?: JSONArray()
                (0 until arr.length()).map { i ->
                    val r = arr.getJSONObject(i)
                    MarketMandiPrice(
                        commodity = r.optString("commodity", ""),
                        variety = r.optString("variety", null),
                        market = r.optString("market", ""),
                        minPrice = r.optDouble("min_price", 0.0),
                        modalPrice = r.optDouble("modal_price", 0.0),
                        maxPrice = r.optDouble("max_price", 0.0)
                    )
                }
            }
        }

    /** GET /api/market/crop-profitability?crop=.. */
    suspend fun getCropProfitability(cropKey: String): CropProfitability? = withContext(Dispatchers.IO) {
        val url = ("$baseUrl/api/market/crop-profitability".toHttpUrlOrNull() ?: throw IOException("bad base URL"))
            .newBuilder()
            .addQueryParameter("crop", cropKey)
            .build()
        val request = Request.Builder().url(url).get().build()
        client.newCall(request).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful || text.isBlank()) return@withContext null
            val json = JSONObject(text)
            CropProfitability(
                cropKey = json.optString("crop_key", cropKey),
                profitRsPerHa = json.optDoubleOrNull("profit_rs_per_ha"),
                mandiPriceRsQtl = json.optDoubleOrNull("mandi_price_rs_qtl")
            )
        }
    }

    /** GET /api/v1/market/crop-optimization?crop=.. */
    suspend fun getCropOptimization(cropKey: String): CropOptimization? = withContext(Dispatchers.IO) {
        val url = ("$baseUrl/api/v1/market/crop-optimization".toHttpUrlOrNull() ?: throw IOException("bad base URL"))
            .newBuilder()
            .addQueryParameter("crop", cropKey)
            .build()
        val request = Request.Builder().url(url).get().build()
        client.newCall(request).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful || text.isBlank()) return@withContext null
            val json = JSONObject(text)
            CropOptimization(
                cropKey = json.optString("crop_key", cropKey),
                recommendedAction = json.optString("recommended_action", null),
                notes = json.optString("notes", null)
            )
        }
    }

    /** GET /api/v1/vernacular/languages, falling back to GET /api/languages -- best-guess
     *  shapes; Core_UI.html actually keeps this list hardcoded client-side (see
     *  ui/data -- LanguageData.kt ports the same list), so this is only wired in as an
     *  optional network refresh of that list. */
    suspend fun getLanguages(): List<LanguageOption> = withContext(Dispatchers.IO) {
        for (path in listOf("/api/v1/vernacular/languages", "/api/languages")) {
            try {
                val request = Request.Builder().url("$baseUrl$path").get().build()
                client.newCall(request).execute().use { response ->
                    val text = response.body?.string().orEmpty()
                    if (response.isSuccessful && text.isNotBlank()) {
                        val arr = JSONArray(text)
                        return@withContext (0 until arr.length()).map { i ->
                            val l = arr.getJSONObject(i)
                            LanguageOption(
                                code = l.optString("code", "en"),
                                label = l.optString("label", "English"),
                                dir = l.optString("dir", "ltr")
                            )
                        }
                    }
                }
            } catch (e: Exception) {
                // try the next path
            }
        }
        emptyList()
    }
}

private fun JSONObject.optDoubleOrNull(key: String): Double? =
    if (has(key) && !isNull(key)) optDouble(key) else null
