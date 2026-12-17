package com.tationx.xcut

import android.annotation.SuppressLint
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.provider.OpenableColumns
import android.view.ViewGroup
import android.webkit.ConsoleMessage
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import androidx.activity.addCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import java.io.File
import java.util.concurrent.CompletableFuture

class MainActivity : AppCompatActivity() {

    lateinit var webView: WebView
        private set
    private lateinit var server: LocalMediaServer
    private lateinit var bridge: AndroidXCutBridge

    private var pendingMultiPick: CompletableFuture<List<Uri>>? = null
    private var pendingOpenDoc: CompletableFuture<Uri?>? = null
    private var pendingCreateDoc: CompletableFuture<Uri?>? = null

    private val pickMultipleLauncher =
        registerForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
            pendingMultiPick?.complete(uris ?: emptyList())
            pendingMultiPick = null
        }

    private val openDocLauncher =
        registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
            pendingOpenDoc?.complete(uri)
            pendingOpenDoc = null
        }

    private val createDocLauncher =
        registerForActivityResult(ActivityResultContracts.CreateDocument("application/json")) { uri ->
            pendingCreateDoc?.complete(uri)
            pendingCreateDoc = null
        }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        server = LocalMediaServer(applicationContext)
        val port = server.start()

        val root = FrameLayout(this).apply {
            setBackgroundColor(Color.parseColor("#0F0F11"))
        }
        webView = WebView(this).apply {
            setBackgroundColor(Color.parseColor("#0F0F11"))
            layoutParams = FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
        }
        root.addView(webView)
        setContentView(root)

        WindowCompat.getInsetsController(window, root)?.apply {
            isAppearanceLightStatusBars = false
            isAppearanceLightNavigationBars = false
        }
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout()
            )
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            insets
        }

        webView.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            mediaPlaybackRequiresUserGesture = false
            allowFileAccess = true
            mixedContentMode = WebSettings.MIXED_CONTENT_ALWAYS_ALLOW
            useWideViewPort = true
            loadWithOverviewMode = false
            textZoom = 100
            setSupportZoom(false)
            builtInZoomControls = false
            displayZoomControls = false
        }

        bridge = AndroidXCutBridge(this, server, port)
        webView.addJavascriptInterface(bridge, "__xcutAndroid")

        webView.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean {
                val u = request?.url ?: return false
                if (u.host == "127.0.0.1" || u.host == "localhost") return false
                startActivity(Intent(Intent.ACTION_VIEW, u))
                return true
            }
        }
        webView.webChromeClient = object : WebChromeClient() {
            override fun onConsoleMessage(msg: ConsoleMessage?): Boolean = true
        }

        onBackPressedDispatcher.addCallback(this) {
            webView.evaluateJavascript("window.__handleAndroidBack && window.__handleAndroidBack()") { res ->
                if (res != "true") moveTaskToBack(true)
            }
        }

        webView.loadUrl("http://127.0.0.1:$port/")
    }

    fun pickMultipleFiles(mimeTypes: Array<String>): List<Uri> {
        val fut = CompletableFuture<List<Uri>>()
        pendingMultiPick = fut
        runOnUiThread { pickMultipleLauncher.launch(mimeTypes) }
        return try {
            fut.get()
        } catch (_: Exception) {
            emptyList()
        }
    }

    fun openSingleDocument(mimeTypes: Array<String>): Uri? {
        val fut = CompletableFuture<Uri?>()
        pendingOpenDoc = fut
        runOnUiThread { openDocLauncher.launch(mimeTypes) }
        return try {
            fut.get()
        } catch (_: Exception) {
            null
        }
    }

    fun createSingleDocument(suggestedName: String): Uri? {
        val fut = CompletableFuture<Uri?>()
        pendingCreateDoc = fut
        runOnUiThread { createDocLauncher.launch(suggestedName) }
        return try {
            fut.get()
        } catch (_: Exception) {
            null
        }
    }

    fun copyUriToFile(uri: Uri, destDir: File, prefix: String = ""): File {
        destDir.mkdirs()
        val dispName = queryDisplayName(uri) ?: "${prefix}${System.currentTimeMillis()}.bin"
        val cleanName = dispName.replace(Regex("[^A-Za-z0-9._-]"), "_")
        val dest = File(destDir, "${prefix}$cleanName")
        contentResolver.openInputStream(uri)?.use { inp ->
            dest.outputStream().use { out -> inp.copyTo(out) }
        } ?: error("Cannot read selected file URI")
        return dest
    }

    fun queryDisplayName(uri: Uri): String? {
        contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
            if (c.moveToFirst()) {
                val idx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                if (idx >= 0) return c.getString(idx)
            }
        }
        return uri.lastPathSegment?.substringAfterLast('/')
    }

    fun toggleFullscreen() {
        // Keep Android windowed with normal system status/navigation bars visible.
    }

    override fun onDestroy() {
        server.stop()
        super.onDestroy()
    }
}
