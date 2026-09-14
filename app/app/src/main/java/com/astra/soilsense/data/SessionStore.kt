package com.astra.soilsense.data

import android.content.Context
import android.content.SharedPreferences

/**
 * Native replacement for the localStorage-backed state object in Core_UI.html
 * (STORAGE_KEY / state.integrations.supabase*). Same idea, same fields, just backed by
 * SharedPreferences instead of a browser's storage API.
 */
class SessionStore(context: Context) {

    private val prefs: SharedPreferences =
        context.getSharedPreferences("astra_session", Context.MODE_PRIVATE)

    var loggedIn: Boolean
        get() = prefs.getBoolean(KEY_LOGGED_IN, false)
        set(value) = prefs.edit().putBoolean(KEY_LOGGED_IN, value).apply()

    var userId: String
        get() = prefs.getString(KEY_USER_ID, "") ?: ""
        set(value) = prefs.edit().putString(KEY_USER_ID, value).apply()

    var userEmail: String
        get() = prefs.getString(KEY_USER_EMAIL, "") ?: ""
        set(value) = prefs.edit().putString(KEY_USER_EMAIL, value).apply()

    var accessToken: String
        get() = prefs.getString(KEY_ACCESS_TOKEN, "") ?: ""
        set(value) = prefs.edit().putString(KEY_ACCESS_TOKEN, value).apply()

    /** True once the farmer has been through startup -> setup -> placement -> region ->
     *  analysis -> a confirmed crop, mirroring Core_UI.html's state.onboardingComplete
     *  (see confirmSelectedCrop() in extracted.js). Drives MainActivity's NavHost: while
     *  false, the one-time onboarding flow is shown instead of the main bottom-nav shell. */
    var onboardingComplete: Boolean
        get() = prefs.getBoolean(KEY_ONBOARDING_COMPLETE, false)
        set(value) = prefs.edit().putBoolean(KEY_ONBOARDING_COMPLETE, value).apply()

    var regionState: String
        get() = prefs.getString(KEY_REGION_STATE, "") ?: ""
        set(value) = prefs.edit().putString(KEY_REGION_STATE, value).apply()

    var regionDistrict: String
        get() = prefs.getString(KEY_REGION_DISTRICT, "") ?: ""
        set(value) = prefs.edit().putString(KEY_REGION_DISTRICT, value).apply()

    var selectedCrop: String
        get() = prefs.getString(KEY_SELECTED_CROP, "") ?: ""
        set(value) = prefs.edit().putString(KEY_SELECTED_CROP, value).apply()

    var fieldAreaHa: Float
        get() = prefs.getFloat(KEY_FIELD_AREA_HA, 1.0f)
        set(value) = prefs.edit().putFloat(KEY_FIELD_AREA_HA, value).apply()

    var analysisTargetDays: Int
        get() = prefs.getInt(KEY_ANALYSIS_TARGET_DAYS, 5)
        set(value) = prefs.edit().putInt(KEY_ANALYSIS_TARGET_DAYS, value).apply()

    fun saveSession(session: SupabaseSession) {
        loggedIn = true
        userId = session.userId
        userEmail = session.userEmail ?: ""
        accessToken = session.accessToken
    }

    fun clear() {
        prefs.edit().clear().apply()
    }

    companion object {
        private const val KEY_LOGGED_IN = "logged_in"
        private const val KEY_USER_ID = "user_id"
        private const val KEY_USER_EMAIL = "user_email"
        private const val KEY_ACCESS_TOKEN = "access_token"
        private const val KEY_ONBOARDING_COMPLETE = "onboarding_complete"
        private const val KEY_REGION_STATE = "region_state"
        private const val KEY_REGION_DISTRICT = "region_district"
        private const val KEY_SELECTED_CROP = "selected_crop"
        private const val KEY_FIELD_AREA_HA = "field_area_ha"
        private const val KEY_ANALYSIS_TARGET_DAYS = "analysis_target_days"
    }
}
