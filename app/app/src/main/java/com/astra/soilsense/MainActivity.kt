package com.astra.soilsense

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.ViewGroup
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.ComponentActivity
import androidx.activity.addCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.ContextCompat
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import com.astra.soilsense.ble.AstraBleManager
import com.astra.soilsense.ble.AstraWebBleBridge
import com.astra.soilsense.ble.BLE_POLYFILL_JS

/**
 * The whole app is Core_UI.html itself, loaded live from Render in a full-screen WebView --
 * every page (login, setup, placement, region, analysis, recommendations, dashboard, device,
 * help), every bit of copy, every bit of data, and the account-circle/Supabase auth flow are
 * the exact same code already running in the browser. Nothing here re-implements any of that.
 *
 * The one thing a plain WebView cannot do that the browser could is Web Bluetooth
 * (navigator.bluetooth) -- Android's WebView component simply doesn't implement it. This class
 * wires AstraBleManager (real android.bluetooth.BluetoothGatt) underneath a small JS polyfill
 * (see BlePolyfill.kt / AstraWebBleBridge.kt) so Core_UI.html's own "Connect Sensor" code works
 * completely unmodified, thinking it's talking to a real browser the whole time.
 */
class MainActivity : ComponentActivity() {

    private val coreOrigin by lazy { getString(R.string.backend_base_url).trimEnd('/') }
    private lateinit var webView: WebView
    private lateinit var bleManager: AstraBleManager
    private lateinit var bleBridge: AstraWebBleBridge

    private val requiredBlePermissions: Array<String>
        get() = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            arrayOf(Manifest.permission.BLUETOOTH_SCAN, Manifest.permission.BLUETOOTH_CONNECT)
        } else {
            arrayOf(Manifest.permission.ACCESS_FINE_LOCATION)
        }

    private fun hasBlePermissions(): Boolean = requiredBlePermissions.all {
        ContextCompat.checkSelfPermission(this, it) == PackageManager.PERMISSION_GRANTED
    }

    private var pendingPermissionCallback: ((Boolean) -> Unit)? = null

    private val permissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { results ->
        val granted = results.values.all { it }
        val callback = pendingPermissionCallback
        pendingPermissionCallback = null
        callback?.invoke(granted)
    }

    /** Passed into AstraWebBleBridge so gattConnect() can request runtime permission the first
     *  time the web page's own "Connect Sensor" button is tapped, exactly like the old native
     *  screens did -- just triggered from JS instead of a Compose onClick now. */
    private fun ensureBlePermissionThenConnect(onDone: (Boolean) -> Unit) {
        if (hasBlePermissions()) {
            onDone(true)
        } else {
            pendingPermissionCallback = onDone
            permissionLauncher.launch(requiredBlePermissions)
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        bleManager = AstraBleManager(application)

        webView = WebView(this).apply {
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true // Core_UI.html persists state.* to localStorage
            settings.databaseEnabled = true
            settings.mediaPlaybackRequiresUserGesture = false

            // Without these two, WebView ignores Core_UI.html's own
            // <meta name="viewport" content="width=device-width, ...">  entirely and renders
            // the page as if it were an ~980px-wide desktop layout, then shrinks the whole
            // thing to fit the screen -- which is what made every phone-width CSS media query
            // in Core_UI.html look like it was doing nothing, even after fixing them, since the
            // WebView was never actually treating the viewport as phone-width to begin with.
            settings.useWideViewPort = true
            settings.loadWithOverviewMode = true

            // While iterating on Core_UI.html/Render quickly, never let the WebView serve a
            // stale disk-cached copy of the page after a redeploy.
            settings.cacheMode = android.webkit.WebSettings.LOAD_NO_CACHE

            webChromeClient = WebChromeClient()
            webViewClient = object : WebViewClient() {
                override fun shouldOverrideUrlLoading(
                    view: WebView,
                    request: WebResourceRequest
                ): Boolean {
                    val url = request.url.toString()
                    return if (url.startsWith("mailto:") || url.startsWith("tel:")) {
                        try {
                            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
                        } catch (e: Exception) {
                            // No app installed to handle it -- nothing else to do.
                        }
                        true
                    } else {
                        // The native BLE bridge belongs to Core OS only.
                        val local = request.url.scheme == "https" && request.url.host == Uri.parse(coreOrigin).host &&
                            request.url.port in listOf(-1, 443)
                        if (!local && request.isForMainFrame && request.url.scheme == "https") {
                            runCatching { startActivity(Intent(Intent.ACTION_VIEW, request.url)) }
                        }
                        !local
                    }
                }
            }
        }

        bleBridge = AstraWebBleBridge(webView, bleManager, ::ensureBlePermissionThenConnect)
        webView.addJavascriptInterface(bleBridge, "AstraBleBridge")
        installBlePolyfill()

        setContentView(webView)
        webView.loadUrl(getString(R.string.backend_base_url))

        onBackPressedDispatcher.addCallback(this) {
            if (webView.canGoBack()) webView.goBack() else finish()
        }
    }

    /** Injects navigator.bluetooth BEFORE any of Core_UI.html's own <script> runs, using
     *  androidx.webkit's documented "run before page scripts" API -- this timing is what lets
     *  the unmodified web app's BLE code find a working navigator.bluetooth the first time it
     *  checks for one, instead of racing the page's own script execution. */
    private fun installBlePolyfill() {
        if (WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
            WebViewCompat.addDocumentStartJavaScript(webView, BLE_POLYFILL_JS, setOf(coreOrigin))
        }
        // If unsupported (very old WebView build), Core_UI.html's own webBluetoothSupported()
        // check will correctly report BLE as unavailable rather than crashing.
    }

    override fun onDestroy() {
        bleBridge.teardown()
        bleManager.disconnect()
        super.onDestroy()
    }
}
