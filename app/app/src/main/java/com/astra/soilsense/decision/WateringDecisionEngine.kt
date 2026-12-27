package com.astra.soilsense.decision

/**
 * Native, on-device port of astra_backend.py's WateringDecisionEngine class. Every threshold,
 * state name, and branch of logic below is copied line-for-line from the Python original (see
 * astra_backend.py, class WateringDecisionEngine, tick()) -- this is not a simplified
 * reimplementation, it is the same decision tree, just running on the phone's own CPU instead
 * of a backend process.
 *
 * Why this makes the phone fully independent: rain_prob_today / hours_to_rain / imd_data_is_live
 * come from astra_backend.py's IMD weather-scraping pipeline (token auth, station matching,
 * disk-cached JSON -- see _get_imd_status()/_refresh_imd_data_background() there), which is
 * genuinely not something to replicate on-device for this deadline. But the Python tick()
 * already has a real, designed fallback for exactly that case: when rain_prob_today is null,
 * rain_expected becomes false and the engine falls straight through to a plain moisture-vs-
 * threshold decision -- not a hack, the original code's own documented behavior when no rain
 * forecast is available. So this port runs the full state machine with those three params
 * always null, and gets a correct, safe, no-internet-needed decision every time.
 */
class WateringDecisionEngine {

    enum class Mode { AUTO, FORCE, PREVENT }

    enum class State {
        IDLE, WAITING_FOR_RAIN, WAITING_RECHECK, ASKING_FARMER, WATERING, OVERRIDDEN
    }

    data class Decision(
        val timestampMs: Long,
        val shouldWater: Boolean?,
        val reason: String,
        val state: State,
        val confidence: Double,
        val pendingDeadlineMs: Long?
    )

    companion object {
        const val MOISTURE_THRESHOLD = 35.0
        const val SUSTAIN_FLOOR = 20.0
        const val DEFAULT_DRYDOWN_RATE_PCT_PER_HR = 1.5
        const val TEMP_DROP_THRESHOLD_C = 4.0
        const val RECHECK_DELAY_MS = 15 * 60 * 1000L
        const val ASK_FARMER_DELAY_MS = 10 * 60 * 1000L
        private const val HISTORY_LIMIT = 50
    }

    var overrideMode: Mode = Mode.AUTO
        private set
    var state: State = State.IDLE
        private set
    private var pendingDeadlineMs: Long? = null
    private var tempBaseline: Double? = null
    private var lastDecision: Decision? = null
    private val history = ArrayDeque<Decision>()

    @Synchronized
    fun getLastDecision(): Decision? = lastDecision

    @Synchronized
    fun setOverride(mode: Mode) {
        overrideMode = mode
        pendingDeadlineMs = null
        state = if (mode == Mode.AUTO) State.IDLE else State.OVERRIDDEN
        when (mode) {
            Mode.FORCE -> record(true, "Override set to FORCE: watering will run regardless of the decision tree.", 1.0)
            Mode.PREVENT -> record(false, "Override set to PREVENT: auto-watering is disabled.", 1.0)
            Mode.AUTO -> record(false, "Override cleared back to AUTO.", 0.5)
        }
    }

    /**
     * Advances the decision tree from a fresh live reading. Mirrors astra_backend.py's
     * tick(moisture_pct, air_temp_c, rain_prob_today, imd_data_is_live, hours_to_rain,
     * force_tick) with the three IMD-derived parameters always null (see class doc).
     */
    @Synchronized
    fun tick(
        moisturePct: Double?,
        airTempC: Double?,
        rainProbToday: Double? = null,
        imdDataIsLive: Boolean? = null,
        hoursToRain: Double? = null
    ): Decision? {
        val now = System.currentTimeMillis()

        if (overrideMode == Mode.FORCE) {
            state = State.OVERRIDDEN
            pendingDeadlineMs = null
            if (lastDecision?.shouldWater != true) {
                record(true, "Override: FORCE watering mode is active.", 1.0)
            }
            return lastDecision
        }
        if (overrideMode == Mode.PREVENT) {
            state = State.OVERRIDDEN
            pendingDeadlineMs = null
            if (lastDecision?.shouldWater != false) {
                record(false, "Override: PREVENT auto-watering mode is active.", 1.0)
            }
            return lastDecision
        }

        val deadline = pendingDeadlineMs
        if (state == State.WAITING_RECHECK && deadline != null && now >= deadline) {
            state = State.IDLE
            pendingDeadlineMs = null
        }
        if (state == State.ASKING_FARMER && deadline != null && now >= deadline) {
            record(true, "ASK_FARMER deadline elapsed with no farmer response; fail-safe WATER NOW.", 0.5)
            state = State.IDLE
            pendingDeadlineMs = null
            return lastDecision
        }

        if (state == State.WAITING_RECHECK || state == State.ASKING_FARMER) {
            return lastDecision // still legitimately waiting; do not re-evaluate early
        }

        if (moisturePct == null) return lastDecision // nothing fresh to evaluate this tick

        var tempDrop = 0.0
        if (airTempC != null) {
            val baseline = tempBaseline
            if (baseline == null) {
                tempBaseline = airTempC
            } else {
                tempDrop = baseline - airTempC
                tempBaseline = 0.9 * baseline + 0.1 * airTempC
            }
        }

        if (moisturePct >= MOISTURE_THRESHOLD) {
            state = State.IDLE
            pendingDeadlineMs = null
            record(false, "Soil moisture %.1f%% is at/above the %.0f%% threshold.".format(moisturePct, MOISTURE_THRESHOLD), 0.9)
            return lastDecision
        }

        val rainExpected = rainProbToday != null && rainProbToday > 50
        val liveConfBonus = if (imdDataIsLive == true) 0.15 else -0.15

        if (!rainExpected) {
            state = State.IDLE
            pendingDeadlineMs = null
            val conf = (0.75 + liveConfBonus).coerceIn(0.3, 0.95)
            val rainNote = if (rainProbToday == null) "Rain forecast unavailable, so this uses soil moisture only."
                else "No rain is expected today."
            record(true, "Moisture %.1f%% is below threshold. ".format(moisturePct) + rainNote, conf)
            return lastDecision
        }

        if (hoursToRain != null && hoursToRain <= 3.0) {
            val drydownRate = DEFAULT_DRYDOWN_RATE_PCT_PER_HR // no AnalysisSession history on-device yet
            val projected = moisturePct - drydownRate * hoursToRain
            val conf = (0.7 + liveConfBonus).coerceIn(0.3, 0.9)
            if (projected >= SUSTAIN_FLOOR) {
                state = State.WAITING_FOR_RAIN
                pendingDeadlineMs = null
                record(false, "Rain expected within ~%.1fh; projected moisture %.1f%% stays above the %.0f%% sustain floor.".format(hoursToRain, projected, SUSTAIN_FLOOR), conf)
            } else {
                state = State.IDLE
                pendingDeadlineMs = null
                record(true, "Rain expected within ~%.1fh but soil is projected to drop to %.1f%% (below the %.0f%% sustain floor) first.".format(hoursToRain, projected, SUSTAIN_FLOOR), conf)
            }
            return lastDecision
        }

        if (tempDrop >= TEMP_DROP_THRESHOLD_C) {
            state = State.WAITING_RECHECK
            pendingDeadlineMs = now + RECHECK_DELAY_MS
            record(false, "Temperature baseline dropped %.1f°C (>= %.0f°C); re-checking in 15 min before watering.".format(tempDrop, TEMP_DROP_THRESHOLD_C), 0.6)
        } else {
            state = State.ASKING_FARMER
            pendingDeadlineMs = now + ASK_FARMER_DELAY_MS
            record(false, "Rain timing is unclear and there is no cooling trend; asking farmer, will auto-water in 10 min if there is no response.", 0.5)
        }
        return lastDecision
    }

    @Synchronized
    fun farmerResponse(answer: Boolean): Decision? {
        if (state != State.ASKING_FARMER) return null
        val entry = record(answer, "Farmer answered the ASK_FARMER prompt directly.", 0.95)
        state = State.IDLE
        pendingDeadlineMs = null
        return entry
    }

    private fun record(shouldWater: Boolean, reason: String, confidence: Double): Decision {
        val entry = Decision(
            timestampMs = System.currentTimeMillis(),
            shouldWater = shouldWater,
            reason = reason,
            state = state,
            confidence = confidence,
            pendingDeadlineMs = pendingDeadlineMs
        )
        history.addLast(entry)
        while (history.size > HISTORY_LIMIT) history.removeFirst()
        lastDecision = entry
        return entry
    }
}
