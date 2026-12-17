package com.tationx.xcut

import android.annotation.SuppressLint
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.provider.OpenableColumns
import android.view.View
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.webkit.ConsoleMessage
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.addCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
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
    private var isFullscreen = false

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

        webView = WebView(this)
        setContentView(webView)

        webView.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            mediaPlaybackRequiresUserGesture = false
            allowFileAccess = true
            mixedContentMode = WebSettings.MIXED_CONTENT_ALWAYS_ALLOW
            useWideViewPort = true
            loadWithOverviewMode = true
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
            if (isFullscreen) toggleFullscreen()
            else moveTaskToBack(true)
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
        runOnUiThread {
            isFullscreen = !isFullscreen
            if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.R) {
                val ctrl = window.insetsController ?: return@runOnUiThread
                if (isFullscreen) {
                    ctrl.hide(WindowInsets.Type.statusBars() or WindowInsets.Type.navigationBars())
                    ctrl.systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                } else {
                    ctrl.show(WindowInsets.Type.statusBars() or WindowInsets.Type.navigationBars())
                }
            } else {
                @Suppress("DEPRECATION")
                window.decorView.systemUiVisibility = if (isFullscreen) {
                    View.SYSTEM_UI_FLAG_FULLSCREEN or View.SYSTEM_UI_FLAG_HIDE_NAVIGATION or View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                } else {
                    View.SYSTEM_UI_FLAG_VISIBLE
                }
            }
        }
    }

    override fun onDestroy() {
        server.stop()
        super.onDestroy()
    }
}
