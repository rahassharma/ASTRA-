package com.astra.soilsense.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit

/**
 * Talks to Supabase Auth's REST endpoints directly -- the exact same two calls
 * Core_UI.html's handleSignIn()/handleSignUp() make (see supabaseAuthRequest() there),
 * just issued from Kotlin/OkHttp instead of the browser's fetch(). Same project, same
 * credentials, so an account created from the web app or this app works in either.
 */
class SupabaseAuthClient {

    companion object {
        // Same project as Core_UI.html's SUPABASE_URL / SUPABASE_ANON_KEY constants.
        private const val SUPABASE_URL = "https://bwempleyqjylhkcxjqfv.supabase.co"
        private const val SUPABASE_ANON_KEY = "sb_publishable_4LQ44yN5qMORxVc6T97_iw_c2qGLc-u"
    }

    private val client = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .build()

    private val jsonMedia = "application/json".toMediaType()

    suspend fun signIn(email: String, password: String): SupabaseSession =
        authRequest("/auth/v1/token?grant_type=password", email, password)

    suspend fun signUp(email: String, password: String): SupabaseSession =
        authRequest("/auth/v1/signup", email, password)

    private suspend fun authRequest(path: String, email: String, password: String): SupabaseSession =
        withContext(Dispatchers.IO) {
            val body = JSONObject().apply {
                put("email", email)
                put("password", password)
            }.toString().toRequestBody(jsonMedia)

            val request = Request.Builder()
                .url("$SUPABASE_URL$path")
                .addHeader("apikey", SUPABASE_ANON_KEY)
                .addHeader("Content-Type", "application/json")
                .post(body)
                .build()

            client.newCall(request).execute().use { response ->
                val text = response.body?.string().orEmpty()
                val json = if (text.isNotBlank()) JSONObject(text) else JSONObject()

                if (!response.isSuccessful) {
                    val message = json.optString("error_description", null)
                        ?: json.optString("msg", null)
                        ?: json.optString("error", null)
                        ?: "Request failed (HTTP ${response.code})"
                    throw IOException(message)
                }

                val accessToken = json.optString("access_token", "")
                if (accessToken.isEmpty()) {
                    // "Confirm email" is on: account created, but no session yet.
                    throw NoSessionYetException(
                        "Account created. Check your email to confirm it, then sign in."
                    )
                }
                val user = json.optJSONObject("user")
                SupabaseSession(
                    accessToken = accessToken,
                    refreshToken = json.optString("refresh_token", null),
                    userId = user?.optString("id", "") ?: "",
                    userEmail = user?.optString("email", null)
                )
            }
        }
}

/** Thrown by signUp() specifically when Supabase withheld a session (email confirmation on). */
class NoSessionYetException(message: String) : Exception(message)
