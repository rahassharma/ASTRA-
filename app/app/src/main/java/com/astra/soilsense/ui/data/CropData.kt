package com.astra.soilsense.ui.data

/**
 * Native port of Core_UI.html's `crops` JS object -- the local crop-suitability database
 * used to enrich/back-fill whatever the backend's profitability_matrix (from
 * POST /api/compute-full-advisory) returns, and to drive a simple offline fallback ranking
 * when the backend has no data yet. Field names mirror the web app's crop entries exactly
 * (soilTemp/moisture/ec are [min, max] viable ranges).
 */
data class CropInfo(
    val category: String,
    val soilTempRange: ClosedFloatingPointRange<Double>,
    val moistureRange: ClosedFloatingPointRange<Double>,
    val ecRange: ClosedFloatingPointRange<Double>,
    val profit: Int,
    val waterFactor: Double,
    val maturityDays: Int,
    val note: String
)

// EC range ceiling is a literature placeholder derived from the FAO/Maas-Hoffman crop
// salt-tolerance survey (ECe threshold in dS/m x 1000), matching the web app's convention.
// It is not a probe-calibrated field value -- see project research note on EC thresholds.
val crops: Map<String, CropInfo> = linkedMapOf(
    "Wheat" to CropInfo("Cereal", 10.0..30.0, 40.0..60.0, 400.0..6000.0, 72, 1.0, 120, "Reliable grain crop with moderate water need."),
    "Rice" to CropInfo("Cereal", 20.0..35.0, 60.0..95.0, 400.0..3000.0, 78, 1.45, 135, "Suitable where water is secure and salts are lower."),
    "Maize" to CropInfo("Cereal", 18.0..32.0, 45.0..65.0, 400.0..1700.0, 76, 1.05, 105, "Balanced choice for moderate water and decent returns."),
    "Cotton" to CropInfo("Fiber", 24.0..35.0, 35.0..55.0, 400.0..7700.0, 74, 0.85, 170, "Fits warmer and drier patterns when salinity is managed."),
    "Potato" to CropInfo("Vegetable", 15.0..24.0, 55.0..75.0, 400.0..1700.0, 81, 1.12, 110, "High-value crop if moisture remains stable."),
    "Tomato" to CropInfo("Vegetable", 18.0..28.0, 55.0..75.0, 400.0..2500.0, 84, 1.18, 95, "High return crop with stronger management requirement."),
    "Sugarcane" to CropInfo("Cash Crop", 24.0..34.0, 60.0..85.0, 400.0..1700.0, 73, 1.55, 320, "Long-duration crop with heavy water demand."),
    "Bajra" to CropInfo("Millet", 24.0..35.0, 25.0..45.0, 400.0..7000.0, 70, 0.65, 85, "Strong drought-fit option for dry zones."),
    "Jowar" to CropInfo("Millet", 22.0..34.0, 30.0..50.0, 400.0..6800.0, 69, 0.72, 100, "Useful in warm zones with moderate salinity."),
    "Mustard" to CropInfo("Oilseed", 12.0..28.0, 35.0..55.0, 400.0..9700.0, 77, 0.82, 120, "Good return oilseed when moisture is controlled."),
    "Chickpea" to CropInfo("Pulse", 15.0..28.0, 30.0..50.0, 400.0..2000.0, 75, 0.74, 115, "Pulse crop that prefers moderate moisture and lower input load."),
    "PigeonPea" to CropInfo("Pulse", 20.0..34.0, 35.0..55.0, 400.0..2000.0, 74, 0.78, 160, "Longer pulse crop with stable demand."),
    "Groundnut" to CropInfo("Oilseed", 20.0..33.0, 40.0..60.0, 400.0..3200.0, 76, 0.92, 120, "Good market crop with moderate water need."),
    "Soybean" to CropInfo("Oilseed", 20.0..32.0, 45.0..65.0, 400.0..5000.0, 73, 0.94, 105, "Balanced oilseed crop with broad suitability."),
    "Onion" to CropInfo("Vegetable", 15.0..30.0, 50.0..70.0, 400.0..1200.0, 85, 1.08, 135, "Profitable but market-sensitive crop."),
    "Garlic" to CropInfo("Vegetable", 14.0..28.0, 50.0..70.0, 400.0..3900.0, 86, 1.0, 150, "High-value crop where disease pressure is controlled."),
    "Chilli" to CropInfo("Spice", 20.0..32.0, 45.0..65.0, 400.0..1500.0, 88, 1.02, 155, "Premium spice crop with strong return potential."),
    "Turmeric" to CropInfo("Spice", 22.0..32.0, 55.0..75.0, 400.0..2000.0, 83, 1.18, 240, "Long-duration spice crop with strong upside."),
    "Cumin" to CropInfo("Spice", 15.0..28.0, 30.0..45.0, 400.0..2000.0, 82, 0.7, 115, "High-value low-water spice for suitable dry conditions."),
    "Coriander" to CropInfo("Spice", 16.0..28.0, 35.0..55.0, 400.0..2000.0, 77, 0.82, 100, "Good value spice with moderate duration."),
    "Banana" to CropInfo("Fruit", 22.0..34.0, 60.0..85.0, 400.0..1800.0, 80, 1.5, 330, "High biomass crop needing good water security."),
    "Barley" to CropInfo("Cereal", 10.0..28.0, 35.0..55.0, 400.0..8000.0, 68, 0.82, 110, "Salt-tolerant cereal compared with many others."),
    "Moong" to CropInfo("Pulse", 20.0..32.0, 35.0..55.0, 400.0..1800.0, 79, 0.76, 75, "Short-duration pulse with useful cash turnover."),
    "Urad" to CropInfo("Pulse", 20.0..32.0, 35.0..55.0, 400.0..1800.0, 78, 0.78, 90, "Short pulse crop with moderate water need.")
)

/**
 * Offline fallback suitability score (0-100) for one crop against a live reading, used only
 * when the backend hasn't returned a profitability_matrix yet -- mirrors the spirit of
 * Core_UI.html's local scoreCrop() heuristic (distance-from-viable-range scoring) without
 * reproducing its exact private weighting, since the backend's own Pareto-balanced matrix
 * (soil_fitness x price_fitness) is the real source of truth once available.
 */
fun offlineSuitabilityScore(
    crop: CropInfo,
    moisturePct: Double?,
    soilTempC: Double?,
    ec: Double?
): Int {
    fun rangeFit(value: Double?, range: ClosedFloatingPointRange<Double>): Double {
        if (value == null) return 0.6 // unknown reading: neutral-ish score
        if (value in range) return 1.0
        val span = (range.endInclusive - range.start).coerceAtLeast(1.0)
        val distance = if (value < range.start) range.start - value else value - range.endInclusive
        return (1.0 - (distance / span)).coerceIn(0.0, 1.0)
    }
    val moistureFit = rangeFit(moisturePct, crop.moistureRange)
    val tempFit = rangeFit(soilTempC, crop.soilTempRange)
    val ecFit = rangeFit(ec, crop.ecRange)
    val agronomicFit = (moistureFit * 0.45 + tempFit * 0.35 + ecFit * 0.2)
    val priceFit = (crop.profit / 100.0).coerceIn(0.0, 1.0)
    val pareto = Math.sqrt(agronomicFit * priceFit)
    return (pareto * 100).toInt().coerceIn(0, 100)
}
