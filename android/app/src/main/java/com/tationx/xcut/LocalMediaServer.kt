package com.tationx.xcut

import android.content.Context
import java.io.BufferedInputStream
import java.io.BufferedOutputStream
import java.io.BufferedReader
import java.io.File
import java.io.InputStreamReader
import java.io.RandomAccessFile
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors

data class MediaEntry(
    val id: String,
    val kind: String,
    val name: String,
    val path: String,
    val duration: Double,
    val width: Int,
    val height: Int,
    val hasAudio: Boolean,
    var thumbPath: String? = null,
    var stripPath: String? = null,
    var stripUrl: String = "",
    var stripCount: Int = 0,
    var waveB64: String = ""
)

class LocalMediaServer(private val context: Context) {
    val mediaFiles = ConcurrentHashMap<String, MediaEntry>()
    private var serverSocket: ServerSocket? = null
    private val pool: ExecutorService = Executors.newCachedThreadPool()

    @Volatile
    var port: Int = 0
        private set

    fun start(): Int {
        val ss = ServerSocket(0, 50, InetAddress.getByName("127.0.0.1"))
        serverSocket = ss
        port = ss.localPort
        Thread({
            while (!ss.isClosed) {
                try {
                    val sock = ss.accept()
                    pool.execute { handleClient(sock) }
                } catch (_: Exception) {
                    if (ss.isClosed) break
                }
            }
        }, "XCut-HTTP").apply { isDaemon = true }.start()
        return port
    }

    fun stop() {
        try {
            serverSocket?.close()
        } catch (_: Exception) {
        }
        pool.shutdownNow()
    }

    private fun handleClient(sock: Socket) {
        sock.use { s ->
            val reader = BufferedReader(InputStreamReader(s.getInputStream()))
            val reqLine = reader.readLine() ?: return
            val parts = reqLine.split(" ")
            if (parts.size < 2) return
            val method = parts[0].uppercase()
            val rawTarget = parts[1].substringBefore("?")

            val headers = mutableMapOf<String, String>()
            while (true) {
                val line = reader.readLine() ?: break
                if (line.isEmpty()) break
                val colon = line.indexOf(':')
                if (colon > 0) {
                    headers[line.substring(0, colon).trim().lowercase()] =
                        line.substring(colon + 1).trim()
                }
            }

            val out = BufferedOutputStream(s.getOutputStream())
            when {
                rawTarget == "/" || rawTarget == "/index.html" -> {
                    val bytes = context.assets.open("xcut_ui.html").use { it.readBytes() }
                    writeSimpleResponse(out, 200, "OK", "text/html; charset=utf-8", bytes, method == "HEAD")
                }
                rawTarget == "/logo.png" -> {
                    val bytes = context.assets.open("logo.png").use { it.readBytes() }
                    writeSimpleResponse(out, 200, "OK", "image/png", bytes, method == "HEAD")
                }
                rawTarget.startsWith("/thumb/") || rawTarget.startsWith("/filmstrip/") -> {
                    val isStrip = rawTarget.startsWith("/filmstrip/")
                    val mid = rawTarget.removePrefix(if (isStrip) "/filmstrip/" else "/thumb/")
                    val entry = mediaFiles[mid]
                    val fpath = if (isStrip) entry?.stripPath else entry?.thumbPath
                    val f = if (fpath != null) File(fpath) else null
                    if (f == null || !f.exists()) {
                        writeSimpleResponse(out, 404, "Not Found", "text/plain", ByteArray(0), method == "HEAD")
                        return
                    }
                    val bytes = f.readBytes()
                    writeSimpleResponse(out, 200, "OK", "image/jpeg", bytes, method == "HEAD")
                }
                rawTarget.startsWith("/media/") -> {
                    val mid = rawTarget.removePrefix("/media/")
                    val entry = mediaFiles[mid]
                    val f = if (entry != null) File(entry.path) else null
                    if (f == null || !f.exists()) {
                        writeSimpleResponse(out, 404, "Not Found", "text/plain", ByteArray(0), method == "HEAD")
                        return
                    }
                    serveRangeFile(out, f, headers["range"], method == "HEAD")
                }
                else -> {
                    writeSimpleResponse(out, 404, "Not Found", "text/plain", ByteArray(0), method == "HEAD")
                }
            }
            out.flush()
        }
    }

    private fun writeSimpleResponse(
        out: BufferedOutputStream,
        code: Int,
        msg: String,
        ctype: String,
        data: ByteArray,
        headOnly: Boolean
    ) {
        val hdr = buildString {
            append("HTTP/1.1 $code $msg\r\n")
            append("Content-Type: $ctype\r\n")
            append("Content-Length: ${data.size}\r\n")
            append("Access-Control-Allow-Origin: *\r\n")
            append("Connection: close\r\n\r\n")
        }
        out.write(hdr.toByteArray(Charsets.UTF_8))
        if (!headOnly && data.isNotEmpty()) {
            out.write(data)
        }
    }

    private fun guessMime(name: String): String {
        val ext = name.substringAfterLast('.', "").lowercase()
        return when (ext) {
            "mp4", "m4v" -> "video/mp4"
            "mov" -> "video/quicktime"
            "mkv" -> "video/x-matroska"
            "webm" -> "video/webm"
            "mp3" -> "audio/mpeg"
            "wav" -> "audio/wav"
            "m4a", "aac" -> "audio/mp4"
            "ogg", "opus" -> "audio/ogg"
            "flac" -> "audio/flac"
            else -> "application/octet-stream"
        }
    }

    private fun serveRangeFile(
        out: BufferedOutputStream,
        file: File,
        rangeHeader: String?,
        headOnly: Boolean
    ) {
        val size = file.length()
        var start = 0L
        var end = size - 1
        var status = 200
        var statusMsg = "OK"

        if (!rangeHeader.isNullOrBlank() && rangeHeader.startsWith("bytes=")) {
            val spec = rangeHeader.removePrefix("bytes=").split(",")[0].trim()
            val dash = spec.indexOf('-')
            if (dash >= 0) {
                val sStr = spec.substring(0, dash).trim()
                val eStr = spec.substring(dash + 1).trim()
                if (sStr.isNotEmpty()) start = sStr.toLongOrNull()?.coerceAtLeast(0L) ?: 0L
                if (eStr.isNotEmpty()) end = eStr.toLongOrNull()?.coerceAtMost(size - 1) ?: (size - 1)
                if (sStr.isEmpty() && eStr.isNotEmpty()) {
                    val suffix = eStr.toLongOrNull() ?: 0L
                    start = (size - suffix).coerceAtLeast(0L)
                    end = size - 1
                }
                if (start > end || start >= size) {
                    out.write("HTTP/1.1 416 Range Not Satisfiable\r\nContent-Range: bytes */$size\r\nConnection: close\r\n\r\n".toByteArray())
                    return
                }
                status = 206
                statusMsg = "Partial Content"
            }
        }

        val length = (end - start + 1).coerceAtLeast(0L)
        val hdr = buildString {
            append("HTTP/1.1 $status $statusMsg\r\n")
            append("Content-Type: ${guessMime(file.name)}\r\n")
            append("Accept-Ranges: bytes\r\n")
            append("Content-Length: $length\r\n")
            if (status == 206) {
                append("Content-Range: bytes $start-$end/$size\r\n")
            }
            append("Access-Control-Allow-Origin: *\r\n")
            append("Connection: close\r\n\r\n")
        }
        out.write(hdr.toByteArray(Charsets.UTF_8))
        if (headOnly || length <= 0L) return

        RandomAccessFile(file, "r").use { raf ->
            raf.seek(start)
            val buf = ByteArray(65536)
            var rem = length
            while (rem > 0L) {
                val n = raf.read(buf, 0, minOf(buf.size.toLong(), rem).toInt())
                if (n <= 0) break
                out.write(buf, 0, n)
                rem -= n
            }
        }
    }
}
