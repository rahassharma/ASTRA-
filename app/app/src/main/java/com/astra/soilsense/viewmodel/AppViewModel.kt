package com.astra.soilsense.viewmodel

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.astra.soilsense.R
import com.astra.soilsense.ble.AstraBleManager
import com.astra.soilsense.ble.BleConnectionState
import com.astra.soilsense.data.AdvisoryResult
import com.astra.soilsense.data.AnalysisStatus
import com.astra.soilsense.data.BackendApiClient
import com.astra.soilsense.data.BackendStatus
import com.astra.soilsense.data.NoSessionYetException
import com.astra.soilsense.data.SensorReading
import com.astra.soilsense.data.SessionStore
import com.astra.soilsense.data.SupabaseAuthClient
import com.astra.soilsense.data.WateringDecision
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/**
 * Everything the UI needs, wired natively:
 *  - AstraBleManager reads real sensor values straight off the Arduino's GATT characteristics
 *    (no WebView, no navigator.bluetooth -- direct android.bluetooth.BluetoothGatt, exactly
 *    like Core_UI.html's browser tab holds its own Web Bluetooth link rather than the server).
 *  - Every reading is forwarded over HTTP to astra_backend.py running on Render -- the SAME
 *    backend the web app's fetchWithFallback() calls -- which is the actual source of truth
 *    for the watering decision, the initial soil analysis progress, and the crop/market/
 *    weather advisory. This mirrors Core_UI.html's own architecture: the phone here plays the
 *    same role the browser tab plays there (local BLE bridge + thin HTTP client), while all
 *    the real decision/analysis/market logic stays server-side on Render.
 *  - Auth goes to Supabase's REST endpoints directly, same as before.
 *  - WateringDecisionEngine.kt (native on-device port) is intentionally NOT the primary path
 *    any more -- it's kept in the repo as a fallback/offline reference implementation, but the
 *    live loop below polls the Render backend's own /api/watering/decision instead, since the
 *    backend is the actual source of truth (IMD/mandi data, multi-session history, etc. all
 *    live there, not on the phone).
 */
class AppViewModel(application: Application) : AndroidViewModel(application) {

    // Kept as an explicit field (constructor parameters without val/var are only visible
    // during construction, not from member functions/getters like backendBaseUrl below).
    private val appContext: Application = application

    private val sessionStore = SessionStore(application)
    private val authClient = SupabaseAuthClient()
    private val bleManager = AstraBleManager(application)

    private val backendBaseUrl: String
        get() = appContext.getString(R.string.backend_base_url).trimEnd('/')

    private val backendClient: BackendApiClient
        get() = BackendApiClient(backendBaseUrl)

    val bleConnectionState: StateFlow<BleConnectionState> = bleManager.connectionState
    val latestReading: StateFlow<SensorReading?> = bleManager.latestReading
    val relayState: StateFlow<Boolean> = bleManager.relayState

    private val _loggedIn = MutableStateFlow(sessionStore.loggedIn)
    val loggedIn: StateFlow<Boolean> = _loggedIn.asStateFlow()

    private val _userEmail = MutableStateFlow(sessionStore.userEmail)
    val userEmail: StateFlow<String> = _userEmail.asStateFlow()

    private val _authError = MutableStateFlow<String?>(null)
    val authError: StateFlow<String?> = _authError.asStateFlow()

    private val _authBusy = MutableStateFlow(false)
    val authBusy: StateFlow<Boolean> = _authBusy.asStateFlow()

    private val _wateringDecision = MutableStateFlow<WateringDecision?>(null)
    val wateringDecision: StateFlow<WateringDecision?> = _wateringDecision.asStateFlow()

    // ---- onboarding flow state (startup -> setup -> placement -> region -> analysis ->
    //      recommendations), mirroring Core_UI.html's state.onboardingComplete/state.region/etc ----

    private val _onboardingComplete = MutableStateFlow(sessionStore.onboardingComplete)
    val onboardingComplete: StateFlow<Boolean> = _onboardingComplete.asStateFlow()

    private val _deviceName = MutableStateFlow("")
    val deviceName: StateFlow<String> = _deviceName.asStateFlow()

    private val _analysisTargetDays = MutableStateFlow(sessionStore.analysisTargetDays)
    val analysisTargetDays: StateFlow<Int> = _analysisTargetDays.asStateFlow()

    private val _fieldAreaHa = MutableStateFlow(sessionStore.fieldAreaHa)
    val fieldAreaHa: StateFlow<Float> = _fieldAreaHa.asStateFlow()

    private val _regionState = MutableStateFlow(sessionStore.regionState)
    val regionState: StateFlow<String> = _regionState.asStateFlow()

    private val _regionDistrict = MutableStateFlow(sessionStore.regionDistrict)
    val regionDistrict: StateFlow<String> = _regionDistrict.asStateFlow()

    private val _selectedCrop = MutableStateFlow(sessionStore.selectedCrop.ifBlank { null })
    val selectedCrop: StateFlow<String?> = _selectedCrop.asStateFlow()

    private val _analysisRunning = MutableStateFlow(false)
    val analysisRunning: StateFlow<Boolean> = _analysisRunning.asStateFlow()

    private val _analysisStatus = MutableStateFlow<AnalysisStatus?>(null)
    val analysisStatus: StateFlow<AnalysisStatus?> = _analysisStatus.asStateFlow()

    private val _analysisError = MutableStateFlow<String?>(null)
    val analysisError: StateFlow<String?> = _analysisError.asStateFlow()

    private val _advisory = MutableStateFlow<AdvisoryResult?>(null)
    val advisory: StateFlow<AdvisoryResult?> = _advisory.asStateFlow()

    private val _advisoryLoading = MutableStateFlow(false)
    val advisoryLoading: StateFlow<Boolean> = _advisoryLoading.asStateFlow()

    private val _backendStatus = MutableStateFlow<BackendStatus?>(null)
    val backendStatus: StateFlow<BackendStatus?> = _backendStatus.asStateFlow()

    private val _regionSaving = MutableStateFlow(false)
    val regionSaving: StateFlow<Boolean> = _regionSaving.asStateFlow()

    private var decisionLoopStarted = false
    private var analysisPollLoopStarted = false
    private var lastPostedReading: SensorReading? = null

    // ---- auth --------------------------------------------------------------------------

    fun signIn(email: String, password: String) = runAuth {
        val session = authClient.signIn(email, password)
        sessionStore.saveSession(session)
        _loggedIn.value = true
        _userEmail.value = session.userEmail ?: ""
    }

    fun signUp(email: String, password: String) = runAuth {
        try {
            val session = authClient.signUp(email, password)
            sessionStore.saveSession(session)
            _loggedIn.value = true
            _userEmail.value = session.userEmail ?: ""
        } catch (e: NoSessionYetException) {
            _authError.value = e.message
        }
    }

    private fun runAuth(block: suspend () -> Unit) {
        _authError.value = null
        _authBusy.value = true
        viewModelScope.launch {
            try {
                block()
            } catch (e: Exception) {
                _authError.value = e.message ?: "Something went wrong."
            } finally {
                _authBusy.value = false
            }
        }
    }

    fun logout() {
        sessionStore.clear()
        _loggedIn.value = false
        _userEmail.value = ""
        _onboardingComplete.value = false
        _selectedCrop.value = null
        bleManager.disconnect()
    }

    // ---- BLE device connection ----------------------------------------------------------

    fun connectToDevice() {
        bleManager.startScanAndConnect()
    }

    fun disconnectFromDevice() {
        bleManager.disconnect()
    }

    fun setDeviceName(name: String) {
        _deviceName.value = name
    }

    fun manualRelayToggle(on: Boolean) {
        bleManager.writeRelay(on)
    }

    // ---- watering decision: live loop now talks to the Render backend, not the on-device
    //      WateringDecisionEngine (see class doc comment) ----------------------------------

    /** mode is "auto", "force", or "prevent" -- posted straight to the backend's
     *  /api/watering/override, same vocabulary as the web app's setWateringOverride(). */
    fun setWateringOverride(mode: String) {
        viewModelScope.launch {
            try {
                backendClient.setWateringOverride(mode)
                _wateringDecision.value = backendClient.getWateringDecision()
            } catch (e: Exception) {
                // Backend unreachable -- leave the last known decision on screen rather than
                // clearing it, same "fail soft" behavior as extracted.js's try/catch here.
            }
        }
    }

    fun respondToFarmerPrompt(answer: Boolean) {
        viewModelScope.launch {
            try {
                backendClient.farmerResponse(answer)
                _wateringDecision.value = backendClient.getWateringDecision()
            } catch (e: Exception) { /* ignore, same as web app */ }
        }
    }

    /** Starts the live sense -> upload -> decide loop: every new BLE reading is POSTed to
     *  /api/sensor-reading, and /api/watering/decision is polled on a fixed cadence (8s,
     *  matching Core_UI.html's WATERING_POLL_MS) regardless of whether a fresh reading just
     *  came in, so a pending WAITING_RECHECK/ASKING_FARMER deadline still resolves on time.
     *  The BLE write of the resulting relay decision happens in the reading-driven branch
     *  below, mirroring writeRelayIfNeeded() in extracted.js. Safe to call more than once. */
    fun startSyncLoopIfNeeded() {
        if (decisionLoopStarted) return
        decisionLoopStarted = true

        viewModelScope.launch {
            while (true) {
                val reading = latestReading.value
                if (reading != null && reading != lastPostedReading) {
                    lastPostedReading = reading
                    try {
                        backendClient.postSensorReading(reading)
                    } catch (e: Exception) {
                        // Backend unreachable this tick -- reading stays queued as
                        // lastPostedReading only once it truly succeeds is not required here;
                        // next tick will just retry with whatever the latest reading is then.
                    }
                }
                try {
                    val decision = backendClient.getWateringDecision()
                    _wateringDecision.value = decision
                    if (decision.shouldWater != null && bleConnectionState.value == BleConnectionState.READY) {
                        // Mirror the engine's decision onto the physical relay over BLE --
                        // the phone is the only thing that can reach BOTH the Arduino (BLE)
                        // and the Render backend (cellular/WiFi), same as writeRelayIfNeeded().
                        if (relayState.value != decision.shouldWater) {
                            bleManager.writeRelay(decision.shouldWater)
                        }
                    }
                } catch (e: Exception) {
                    // Backend unreachable -- keep the last known decision on screen.
                }
                delay(8000)
            }
        }
    }

    // ---- setup / region ------------------------------------------------------------------

    fun setAnalysisTargetDays(days: Int) {
        _analysisTargetDays.value = days
        sessionStore.analysisTargetDays = days
    }

    fun setFieldAreaHa(ha: Float) {
        _fieldAreaHa.value = ha
        sessionStore.fieldAreaHa = ha
    }

    fun setRegion(state: String, district: String) {
        _regionState.value = state
        _regionDistrict.value = district
        sessionStore.regionState = state
        sessionStore.regionDistrict = district
    }

    /** Saves the chosen region and kicks the backend into refreshing IMD/Mandi data for it
     *  (POST /api/force-refresh), same as region.save_start's handler in extracted.js. Does
     *  not block navigation on failure -- the backend will just refresh lazily later. */
    fun saveRegionAndRefresh(state: String, district: String, onDone: () -> Unit) {
        setRegion(state, district)
        _regionSaving.value = true
        viewModelScope.launch {
            try {
                backendClient.forceRefresh(state, district)
            } catch (e: Exception) {
                // Non-fatal -- proceed to analysis regardless, same as the web app's
                // .catch(e => console.warn(...)) on this call.
            } finally {
                _regionSaving.value = false
                onDone()
            }
        }
    }

    fun refreshBackendStatus() {
        viewModelScope.launch {
            try {
                _backendStatus.value = backendClient.getStatus()
            } catch (e: Exception) {
                _backendStatus.value = null
            }
        }
    }

    // ---- initial soil analysis -------------------------------------------------------------

    fun startAnalysis() {
        _analysisRunning.value = true
        _analysisError.value = null
        viewModelScope.launch {
            try {
                backendClient.startAnalysis(_analysisTargetDays.value)
            } catch (e: Exception) {
                _analysisError.value = e.message ?: "Could not start analysis on the backend."
            }
            startAnalysisPollLoopIfNeeded()
        }
    }

    fun stopAnalysis() {
        _analysisRunning.value = false
    }

    /** "Collect Today's Sample" -- one manual extra reading right now, on top of whatever
     *  automatic sampling the backend runs server-side once analysis has started. */
    fun collectSampleNow() {
        val reading = latestReading.value ?: return
        viewModelScope.launch {
            try {
                backendClient.postSensorReading(reading)
                refreshAnalysisStatus()
            } catch (e: Exception) {
                _analysisError.value = "Could not upload a manual sample right now."
            }
        }
    }

    private fun refreshAnalysisStatus() {
        viewModelScope.launch {
            try {
                _analysisStatus.value = backendClient.getAnalysisStatus(_analysisTargetDays.value)
            } catch (e: Exception) {
                // keep last known status
            }
        }
    }

    private fun startAnalysisPollLoopIfNeeded() {
        if (analysisPollLoopStarted) return
        analysisPollLoopStarted = true
        viewModelScope.launch {
            while (true) {
                if (_analysisRunning.value) {
                    refreshAnalysisStatus()
                }
                delay(30_000)
            }
        }
    }

    fun isAnalysisReady(): Boolean {
        val status = _analysisStatus.value ?: return false
        return status.daysDone >= _analysisTargetDays.value
    }

    // ---- recommendations -------------------------------------------------------------------

    fun fetchRecommendations() {
        val reading = latestReading.value
        _advisoryLoading.value = true
        viewModelScope.launch {
            try {
                _advisory.value = backendClient.computeFullAdvisory(
                    rawMoisture = reading?.moisturePct?.toDouble() ?: 0.0,
                    soilTemp = reading?.soilTempC?.toDouble() ?: 0.0,
                    airTemp = reading?.airTempC?.toDouble() ?: 0.0,
                    humidity = reading?.humidityPct?.toDouble() ?: 0.0,
                    ecUscm = reading?.ecValue?.toDouble() ?: 0.0,
                    lightLux = reading?.lightLux?.toDouble() ?: 0.0,
                    language = "en",
                    cropType = _selectedCrop.value?.lowercase() ?: "wheat",
                    landSizeHa = _fieldAreaHa.value.toDouble(),
                    regionState = _regionState.value,
                    regionDistrict = _regionDistrict.value
                )
            } catch (e: Exception) {
                // Backend offline or not running -- same silent fallback as
                // fetchBackendData()'s catch in extracted.js; screens fall back to the
                // local CropData.kt heuristic when advisory is null.
            } finally {
                _advisoryLoading.value = false
            }
        }
    }

    fun selectCrop(name: String) {
        _selectedCrop.value = name
        sessionStore.selectedCrop = name
    }

    /** Confirms the selected crop and marks onboarding complete, same as
     *  confirmSelectedCrop() in extracted.js -- switches MainActivity's NavHost over to the
     *  main bottom-nav shell (Dashboard/Analysis/Recommendations/Device/Help). */
    fun confirmCrop(onDone: () -> Unit) {
        if (_selectedCrop.value.isNullOrBlank()) return
        _onboardingComplete.value = true
        sessionStore.onboardingComplete = true
        onDone()
    }
}
