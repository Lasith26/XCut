package com.tationx.xcut

import android.content.ContentValues
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import android.util.Base64
import android.webkit.JavascriptInterface
import androidx.core.content.FileProvider
import com.arthenica.ffmpegkit.FFmpegKit
import com.arthenica.ffmpegkit.FFmpegSession
import com.arthenica.ffmpegkit.FFprobeKit
import com.arthenica.ffmpegkit.ReturnCode
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.Locale
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicReference
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.roundToInt

class AndroidXCutBridge(
    private val activity: MainActivity,
    private val server: LocalMediaServer,
    private val port: Int
) {
    companion object {
        const val APP_VERSION = "1.0.3"
        const val GITHUB_REPO = "Lasith26/XCut"
        const val RELEASES_URL = "https://github.com/$GITHUB_REPO/releases"
        const val LATEST_RELEASE_API = "https://api.github.com/repos/$GITHUB_REPO/releases/latest"
    }

    private val workPool = Executors.newFixedThreadPool(2)
    private val bgMediaPool = Executors.newFixedThreadPool(2)

    private val filesDir = activity.filesDir
    private val mediaDir = File(filesDir, "xcut_media").apply { mkdirs() }
    private val tempDir = File(activity.cacheDir, "xcut_tmp").apply { mkdirs() }
    private val configFile = File(filesDir, "config.json")
    private val autosaveFile = File(filesDir, "autosave.xcut")

    private val exportStateRef = AtomicReference(
        JSONObject()
            .put("active", false)
            .put("progress", 0)
            .put("currentSec", 0.0)
            .put("speed", "--")
            .put("message", "Idle")
            .put("done", false)
            .put("error", "")
            .put("outPath", "")
    )
    @Volatile
    private var currentExportSession: FFmpegSession? = null

    private val updStateRef = AtomicReference(
        JSONObject()
            .put("active", false)
            .put("progress", 0)
            .put("message", "Idle")
            .put("done", false)
            .put("error", "")
            .put("filePath", "")
    )

    @JavascriptInterface
    fun callAsync(reqId: String, method: String, argsJson: String) {
        workPool.execute {
            val resultJson = try {
                val args = if (argsJson.isBlank()) JSONArray() else JSONArray(argsJson)
                val res = dispatch(method, args)
                JSONObject().put("ok", true).put("data", res).toString()
            } catch (e: Exception) {
                JSONObject().put("ok", false).put("error", e.message ?: e.toString()).toString()
            }
            val js = "window.__onAndroidBridgeResult && window.__onAndroidBridgeResult(${JSONObject.quote(reqId)}, $resultJson);"
            activity.runOnUiThread {
                activity.webView.evaluateJavascript(js, null)
            }
        }
    }

    private fun evalUi(js: String) {
        activity.runOnUiThread {
            activity.webView.evaluateJavascript(js, null)
        }
    }

    private fun dispatch(method: String, args: JSONArray): Any {
        return when (method) {
            "init_state" -> initState()
            "save_config" -> saveConfig(args.optJSONObject(0) ?: JSONObject())
            "pick_videos" -> pickVideos()
            "pick_audio" -> pickAudio()
            "delete_media" -> deleteMedia(args.optJSONArray(0) ?: JSONArray())
            "refresh_media_visuals" -> refreshMediaVisuals(args.optJSONArray(0))
            "save_project" -> saveProject(
                args.optJSONObject(0) ?: JSONObject(),
                args.optString(1, ""),
                args.optBoolean(2, false)
            )
            "open_project" -> openProject()
            "autosave_project" -> autosaveProject(args.optJSONObject(0) ?: JSONObject())
            "check_autosave" -> checkAutosave()
            "restore_autosave" -> restoreAutosave()
            "clear_autosave" -> clearAutosave()
            "toggle_fullscreen" -> {
                activity.toggleFullscreen()
                JSONObject().put("ok", true)
            }
            "choose_export_path" -> chooseExportPath(args.optString(0, "XCut_Export.mp4"))
            "export_video" -> startExport(
                args.optJSONObject(0) ?: JSONObject(),
                args.optString(1, "")
            )
            "get_export_status" -> exportStateRef.get()
            "cancel_export" -> cancelExport()
            "open_folder" -> openExportedVideo(args.optString(0, ""))
            "check_for_updates" -> checkForUpdates()
            "open_releases_page" -> openReleasesPage(args.optString(0, ""))
            "download_and_install_update" -> downloadAndInstallUpdate(
                args.optString(0, ""),
                args.optString(1, "XCut-Android.apk")
            )
            "get_update_download_status" -> updStateRef.get()
            "detect_beats" -> JSONObject().put("error", "BPM Beat Scan uses Desktop librosa; use manual markers on Android.")
            "auto_captions" -> JSONObject().put("error", "Offline Whisper AI Captions require Desktop XCut.")
            "generate_ai_voice" -> generateAiVoice(
                args.optString(0, ""),
                args.optString(1, ""),
                args.optString(2, "pNInz6obpgDQGcFmaJgB")
            )
            "ai_suggest_shorts" -> aiSuggestShorts(
                args.optString(0, ""),
                args.optString(1, ""),
                args.optString(2, "gemini-2.5-flash")
            )
            "get_discord_status", "configure_discord_rpc", "update_discord_presence" ->
                JSONObject().put("enabled", false).put("state", "unsupported").put("detail", "Desktop only")
            else -> JSONObject().put("error", "Unsupported on Android: $method")
        }
    }

    private fun loadConfig(): JSONObject {
        val cfg = JSONObject()
            .put("gemini_key", "")
            .put("gemini_model", "gemini-2.5-flash")
            .put("eleven_key", "")
            .put("eleven_voice_id", "pNInz6obpgDQGcFmaJgB")
            .put("eleven_model", "eleven_multilingual_v2")
            .put("discord_rpc_enabled", false)
            .put("discord_client_id", "")
            .put("autosave_enabled", true)
        if (configFile.exists()) {
            try {
                val saved = JSONObject(configFile.readText())
                saved.keys().forEach { k -> cfg.put(k, saved.get(k)) }
            } catch (_: Exception) {
            }
        }
        return cfg
    }

    private fun saveConfig(upd: JSONObject): JSONObject {
        val merged = loadConfig()
        upd.keys().forEach { k -> merged.put(k, upd.get(k)) }
        configFile.writeText(merged.toString(2))
        return JSONObject().put("ok", true)
    }

    private fun initState(): JSONObject {
        return JSONObject()
            .put("version", APP_VERSION)
            .put("platform", "android")
            .put("releasesUrl", RELEASES_URL)
            .put("nvenc", false)
            .put("hevcNvenc", false)
            .put("hwDecode", "mediacodec")
            .put("config", loadConfig())
            .put("port", port)
            .put("discord", JSONObject().put("enabled", false).put("state", "unsupported").put("detail", "Desktop only"))
    }

    private fun pickVideos(): JSONObject {
        val uris = activity.pickMultipleFiles(arrayOf("video/*", "image/gif"))
        return registerUris(uris, "video")
    }

    private fun pickAudio(): JSONObject {
        val uris = activity.pickMultipleFiles(arrayOf("audio/*"))
        return registerUris(uris, "audio")
    }

    private fun registerUris(uris: List<Uri>, kind: String): JSONObject {
        val items = JSONArray()
        val errors = JSONArray()
        for (u in uris) {
            try {
                val mid = UUID.randomUUID().toString().replace("-", "").take(12)
                val local = activity.copyUriToFile(u, mediaDir, "${mid}_")
                val entry = registerLocalFile(local, kind, mid)
                items.put(entryToJson(entry))
            } catch (e: Exception) {
                errors.put(e.message ?: "Import failed")
            }
        }
        return JSONObject().put("items", items).put("errors", errors)
    }

    private fun registerLocalFile(file: File, kind: String, forcedId: String? = null): MediaEntry {
        val mid = forcedId ?: UUID.randomUUID().toString().replace("-", "").take(12)
        val infoSession = FFprobeKit.getMediaInformation(file.absolutePath)
        val mi = infoSession.mediaInformation
        val duration = max(0.2, mi?.duration?.toDoubleOrNull() ?: 5.0)
        var width = 0
        var height = 0
        var hasAudio = kind == "audio"
        mi?.streams?.forEach { st ->
            if (st.type == "video" && width == 0) {
                width = (st.width ?: 1280L).toInt()
                height = (st.height ?: 720L).toInt()
            } else if (st.type == "audio") {
                hasAudio = true
            }
        }

        var thumbPath: String? = null
        if (kind == "video") {
            val tp = File(tempDir, "${mid}_thumb.jpg")
            val ss = min(1.0, max(0.0, duration * 0.15))
            val cmd = String.format(
                Locale.US,
                "-y -ss %.2f -i \"%s\" -frames:v 1 -vf scale=320:-2 -q:v 6 \"%s\"",
                ss, file.absolutePath, tp.absolutePath
            )
            val r = FFmpegKit.execute(cmd)
            if (ReturnCode.isSuccess(r.returnCode) && tp.exists()) {
                thumbPath = tp.absolutePath
            }
        }

        val entry = MediaEntry(
            id = mid,
            kind = kind,
            name = file.name.removePrefix("${mid}_"),
            path = file.absolutePath,
            duration = (duration * 1000.0).roundToInt() / 1000.0,
            width = width,
            height = height,
            hasAudio = hasAudio,
            thumbPath = thumbPath
        )
        server.mediaFiles[mid] = entry

        if (hasAudio) scheduleWaveform(entry)
        if (kind == "video") scheduleFilmstrip(entry)

        return entry
    }

    private fun entryToJson(e: MediaEntry): JSONObject {
        val placeholderWave = JSONArray().apply { repeat(48) { put(0.18) } }
        return JSONObject()
            .put("id", e.id)
            .put("kind", e.kind)
            .put("name", e.name)
            .put("path", e.path)
            .put("duration", e.duration)
            .put("width", e.width)
            .put("height", e.height)
            .put("hasAudio", e.hasAudio)
            .put("url", "http://127.0.0.1:$port/media/${e.id}")
            .put("thumbUrl", if (e.thumbPath != null) "http://127.0.0.1:$port/thumb/${e.id}" else "")
            .put("stripUrl", e.stripUrl)
            .put("stripCount", e.stripCount)
            .put("wave", placeholderWave)
            .put("waveB64", e.waveB64)
    }

    private fun scheduleWaveform(entry: MediaEntry) {
        bgMediaPool.execute {
            val pcmFile = File(tempDir, "${entry.id}.pcm")
            try {
                val bins = max(320, min(3200, (entry.duration * 18.0).roundToInt()))
                val cmd = "-y -t 1200 -i \"${entry.path}\" -vn -ac 1 -ar 4000 -f s16le \"${pcmFile.absolutePath}\""
                val sess = FFmpegKit.execute(cmd)
                if (!ReturnCode.isSuccess(sess.returnCode) || !pcmFile.exists() || pcmFile.length() < 4) return@execute

                val rawBytes = pcmFile.readBytes()
                val shortCount = rawBytes.size / 2
                if (shortCount < bins) return@execute

                val bb = ByteBuffer.wrap(rawBytes).order(ByteOrder.LITTLE_ENDIAN)
                val peaks = FloatArray(bins)
                val step = shortCount.toDouble() / bins
                var maxPeak = 1f
                for (b in 0 until bins) {
                    val s0 = (b * step).toInt()
                    val s1 = max(s0 + 1, min(shortCount, ((b + 1) * step).toInt()))
                    var pk = 0f
                    for (i in s0 until s1) {
                        val v = abs(bb.getShort(i * 2).toFloat())
                        if (v > pk) pk = v
                    }
                    peaks[b] = pk
                    if (pk > maxPeak) maxPeak = pk
                }
                val outBytes = ByteArray(bins)
                val denom = max(1f, maxPeak)
                for (b in 0 until bins) {
                    val norm = (peaks[b] / denom).coerceIn(0f, 1f).toDouble().pow(0.72)
                    outBytes[b] = max(8, min(255, (norm * 255.0).roundToInt())).toByte()
                }
                val b64 = Base64.encodeToString(outBytes, Base64.NO_WRAP)
                entry.waveB64 = b64
                evalUi("window.__onMediaWaveform && window.__onMediaWaveform(${JSONObject.quote(entry.id)}, ${JSONObject.quote(b64)});")
            } catch (_: Exception) {
            } finally {
                pcmFile.delete()
            }
        }
    }

    private fun scheduleFilmstrip(entry: MediaEntry) {
        bgMediaPool.execute {
            val count = if (entry.duration >= 30.0) 20 else 12
            val sp = File(tempDir, "${entry.id}_strip.jpg")
            val fpsVal = (count + 0.6) / max(0.4, entry.duration)
            val vf = String.format(
                Locale.US,
                "fps=%.5f,scale=96:54:force_original_aspect_ratio=increase,crop=96:54,tile=%dx1",
                fpsVal, count
            )
            val cmd = "-y -skip_frame nokey -i \"${entry.path}\" -frames:v 1 -vf \"$vf\" -q:v 6 \"${sp.absolutePath}\""
            val res = FFmpegKit.execute(cmd)
            if (ReturnCode.isSuccess(res.returnCode) && sp.exists() && sp.length() > 200) {
                val url = "http://127.0.0.1:$port/filmstrip/${entry.id}"
                entry.stripPath = sp.absolutePath
                entry.stripUrl = url
                entry.stripCount = count
                evalUi("window.__onMediaFilmstrip && window.__onMediaFilmstrip(${JSONObject.quote(entry.id)}, ${JSONObject.quote(url)}, $count);")
            }
        }
    }

    private fun deleteMedia(ids: JSONArray): JSONObject {
        val removed = JSONArray()
        for (i in 0 until ids.length()) {
            val mid = ids.optString(i)
            val entry = server.mediaFiles.remove(mid)
            if (entry != null) {
                removed.put(mid)
                entry.thumbPath?.let { File(it).delete() }
                entry.stripPath?.let { File(it).delete() }
                File(entry.path).delete()
            }
        }
        return JSONObject().put("removed", removed)
    }

    private fun refreshMediaVisuals(ids: JSONArray?): JSONObject {
        val out = JSONObject()
        val filter = if (ids != null) (0 until ids.length()).map { ids.optString(it) }.toSet() else null
        server.mediaFiles.forEach { (mid, info) ->
            if (filter == null || mid in filter) {
                out.put(
                    mid,
                    JSONObject()
                        .put("stripUrl", info.stripUrl)
                        .put("stripCount", info.stripCount)
                        .put("waveB64", info.waveB64)
                )
            }
        }
        return out
    }

    private fun saveProject(project: JSONObject, currentPath: String, saveAs: Boolean): JSONObject {
        var targetUriStr = currentPath.trim()
        if (targetUriStr.isEmpty() || saveAs) {
            val pname = project.optString("name", "xcut_project").replace(Regex("[^A-Za-z0-9_-]"), "_") + ".xcut"
            val created = activity.createSingleDocument(pname) ?: return JSONObject().put("cancelled", true)
            targetUriStr = created.toString()
        }
        val uri = Uri.parse(targetUriStr)
        activity.contentResolver.openOutputStream(uri, "wt")?.use { out ->
            out.write(project.toString(2).toByteArray(Charsets.UTF_8))
        } ?: error("Unable to write project file")
        val name = activity.queryDisplayName(uri) ?: "project.xcut"
        return JSONObject().put("ok", true).put("path", targetUriStr).put("name", name)
    }

    private fun openProject(): JSONObject {
        val uri = activity.openSingleDocument(arrayOf("*/*")) ?: return JSONObject().put("cancelled", true)
        val raw = activity.contentResolver.openInputStream(uri)?.bufferedReader()?.use { it.readText() }
            ?: error("Unable to read project")
        val data = JSONObject(raw)
        val (mediaItems, missing) = reloadMediaFromProject(data)
        return JSONObject()
            .put("ok", true)
            .put("path", uri.toString())
            .put("fileName", activity.queryDisplayName(uri) ?: "project.xcut")
            .put("project", data)
            .put("media", mediaItems)
            .put("missing", missing)
    }

    private fun reloadMediaFromProject(data: JSONObject): Pair<JSONArray, JSONArray> {
        val items = JSONArray()
        val missing = JSONArray()
        val mArr = data.optJSONArray("media") ?: JSONArray()
        for (i in 0 until mArr.length()) {
            val m = mArr.optJSONObject(i) ?: continue
            val fpath = m.optString("path", "")
            val f = File(fpath)
            if (fpath.isNotEmpty() && f.exists()) {
                val entry = registerLocalFile(f, m.optString("kind", "video"), m.optString("id"))
                items.put(entryToJson(entry))
            } else {
                missing.put(m.optString("name", fpath))
            }
        }
        return items to missing
    }

    private fun autosaveProject(project: JSONObject): JSONObject {
        project.put("_autosavedAt", System.currentTimeMillis() / 1000.0)
        val tmp = File(filesDir, "autosave.tmp")
        tmp.writeText(project.toString(2))
        tmp.renameTo(autosaveFile)
        return JSONObject().put("ok", true).put("savedAt", "AutoSaved")
    }

    private fun checkAutosave(): JSONObject {
        if (!autosaveFile.exists()) return JSONObject().put("exists", false)
        return try {
            val data = JSONObject(autosaveFile.readText())
            val has = (data.optJSONArray("clips")?.length() ?: 0) > 0 ||
                (data.optJSONArray("audios")?.length() ?: 0) > 0 ||
                (data.optJSONArray("texts")?.length() ?: 0) > 0
            if (!has) return JSONObject().put("exists", false)
            JSONObject()
                .put("exists", true)
                .put("name", data.optString("name", "Untitled"))
                .put("savedTime", "Last session")
                .put("clipCount", data.optJSONArray("clips")?.length() ?: 0)
        } catch (_: Exception) {
            JSONObject().put("exists", false)
        }
    }

    private fun restoreAutosave(): JSONObject {
        if (!autosaveFile.exists()) return JSONObject().put("error", "No autosave found")
        val data = JSONObject(autosaveFile.readText())
        val (mediaItems, missing) = reloadMediaFromProject(data)
        return JSONObject()
            .put("ok", true)
            .put("path", "")
            .put("fileName", "autosave.xcut")
            .put("project", data)
            .put("media", mediaItems)
            .put("missing", missing)
    }

    private fun clearAutosave(): JSONObject {
        if (autosaveFile.exists()) autosaveFile.delete()
        return JSONObject().put("ok", true)
    }

    private fun chooseExportPath(suggestedName: String): JSONObject {
        val clean = suggestedName.replace(Regex("[^A-Za-z0-9._-]"), "_")
        val out = File(tempDir, if (clean.endsWith(".mp4")) clean else "$clean.mp4")
        return JSONObject().put("path", out.absolutePath)
    }

    private fun cancelExport(): JSONObject {
        currentExportSession?.let { FFmpegKit.cancel(it.sessionId) }
        exportStateRef.set(
            exportStateRef.get().put("active", false).put("message", "Cancelled").put("error", "Cancelled by user")
        )
        return JSONObject().put("ok", true)
    }

    private fun startExport(proj: JSONObject, outPath: String): JSONObject {
        val cur = exportStateRef.get()
        if (cur.optBoolean("active")) return JSONObject().put("error", "Export already running")
        val finalName = File(outPath.ifBlank { "XCut_Export.mp4" }).name
        val workOut = File(tempDir, "render_${System.currentTimeMillis()}.mp4")
        exportStateRef.set(
            JSONObject()
                .put("active", true)
                .put("progress", 0)
                .put("currentSec", 0.0)
                .put("speed", "--")
                .put("message", "Preparing FFmpeg render...")
                .put("done", false)
                .put("error", "")
                .put("outPath", workOut.absolutePath)
        )
        workPool.execute { runExportWorker(proj, workOut, finalName) }
        return JSONObject().put("ok", true)
    }

    private fun runExportWorker(proj: JSONObject, workOut: File, galleryFileName: String) {
        try {
            val ratio = proj.optString("ratio", "9:16")
            val res = proj.optString("res", "1080p")
            val fps = max(24, min(60, proj.optInt("fps", 30)))
            val bitrateMbps = max(2, min(60, proj.optInt("bitrateMbps", 18)))
            val isVert = ratio == "9:16"
            val (w, h) = when (res) {
                "4k" -> if (isVert) 2160 to 3840 else 3840 to 2160
                "1440p" -> if (isVert) 1440 to 2560 else 2560 to 1440
                else -> if (isVert) 1080 to 1920 else 1920 to 1080
            }

            val clipsArr = proj.optJSONArray("clips") ?: JSONArray()
            val audiosArr = proj.optJSONArray("audios") ?: JSONArray()
            val tracks = proj.optJSONObject("tracks")
            val vTracks = tracks?.optJSONArray("video")
            val baseTid = if (vTracks != null && vTracks.length() > 0) vTracks.getJSONObject(0).getString("id") else "v1"

            val baseClips = mutableListOf<JSONObject>()
            for (i in 0 until clipsArr.length()) {
                val c = clipsArr.getJSONObject(i)
                if (c.optString("trackId", baseTid) == baseTid) baseClips.add(c)
            }
            baseClips.sortBy { it.optDouble("tlStart", 0.0) }

            val linkedIds = mutableSetOf<String>()
            val bgms = mutableListOf<JSONObject>()
            val voices = mutableListOf<JSONObject>()
            for (i in 0 until audiosArr.length()) {
                val a = audiosArr.getJSONObject(i)
                val lid = a.optString("linkedClipId", "")
                if (lid.isNotEmpty()) {
                    linkedIds.add(lid)
                    bgms.add(a)
                } else if (a.optString("role", "bgm") == "voice") {
                    voices.add(a)
                } else {
                    bgms.add(a)
                }
            }

            val cmdParts = mutableListOf("-y")
            var inpIdx = 0
            val baseInputs = mutableListOf<Triple<Int, JSONObject, MediaEntry>>()
            for (c in baseClips) {
                val info = server.mediaFiles[c.optString("mediaId")] ?: error("Missing media")
                cmdParts += listOf("-i", "\"${info.path}\"")
                baseInputs += Triple(inpIdx++, c, info)
            }
            val bgmInputs = mutableListOf<Triple<Int, JSONObject, MediaEntry>>()
            for (a in bgms) {
                val info = server.mediaFiles[a.optString("mediaId")] ?: continue
                if (!info.hasAudio) continue
                cmdParts += listOf("-i", "\"${info.path}\"")
                bgmInputs += Triple(inpIdx++, a, info)
            }

            val fc = mutableListOf<String>()
            var vCurr: String? = null
            var aCurr: String? = null
            var totalDur = 0.0

            baseInputs.forEachIndexed { idx, (inp, c, info) ->
                val st = max(0.0, c.optDouble("start", 0.0))
                val en = min(info.duration, c.optDouble("end", info.duration))
                val sp = max(0.25, min(4.0, c.optDouble("speed", 1.0)))
                val outDur = max(0.2, (en - st) / sp)
                val tlSt = max(0.0, c.optDouble("tlStart", 0.0))

                fc += String.format(
                    Locale.US,
                    "[%d:v]trim=start=%.3f:end=%.3f,setpts=(PTS-STARTPTS)/%.4f,fps=%d,scale=%d:%d:force_original_aspect_ratio=decrease,pad=%d:%d:(ow-iw)/2:(oh-ih)/2:black,setsar=1,format=yuv420p[v%d]",
                    inp, st, en, sp, fps, w, h, w, h, idx
                )
                if (info.hasAudio && c.optString("id") !in linkedIds) {
                    fc += String.format(
                        Locale.US,
                        "[%d:a]atrim=start=%.3f:end=%.3f,asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo[a%d]",
                        inp, st, en, idx
                    )
                } else {
                    fc += String.format(Locale.US, "anullsrc=r=48000:cl=stereo:d=%.3f[a%d]", outDur, idx)
                }

                val gap = tlSt - totalDur
                if (gap > 0.06) {
                    fc += String.format(Locale.US, "color=c=black:s=%dx%d:r=%d:d=%.3f,format=yuv420p[gv%d]", w, h, fps, gap, idx)
                    fc += String.format(Locale.US, "anullsrc=r=48000:cl=stereo:d=%.3f[ga%d]", gap, idx)
                    if (vCurr == null) {
                        vCurr = "[gv$idx]"
                        aCurr = "[ga$idx]"
                    } else {
                        fc += "${vCurr}${aCurr}[gv$idx][ga$idx]concat=n=2:v=1:a=1[cvg$idx][cag$idx]"
                        vCurr = "[cvg$idx]"
                        aCurr = "[cag$idx]"
                    }
                    totalDur += gap
                }
                if (vCurr == null) {
                    vCurr = "[v$idx]"
                    aCurr = "[a$idx]"
                } else {
                    fc += "${vCurr}${aCurr}[v$idx][a$idx]concat=n=2:v=1:a=1[cv$idx][ca$idx]"
                    vCurr = "[cv$idx]"
                    aCurr = "[ca$idx]"
                }
                totalDur += outDur
            }

            if (vCurr == null) {
                totalDur = 2.0
                fc += "color=c=black:s=${w}x${h}:r=$fps:d=2.0,format=yuv420p[vb]"
                fc += "anullsrc=r=48000:cl=stereo:d=2.0[ab]"
                vCurr = "[vb]"
                aCurr = "[ab]"
            }

            val mixParts = mutableListOf(aCurr!!)
            bgmInputs.forEachIndexed { j, (inp, a, info) ->
                val ast = max(0.0, a.optDouble("srcStart", 0.0))
                val aen = min(info.duration, a.optDouble("srcEnd", info.duration))
                val delayMs = (max(0.0, a.optDouble("tlStart", 0.0)) * 1000.0).roundToInt()
                val vol = max(0.0, min(2.0, a.optDouble("volume", 1.0)))
                fc += String.format(
                    Locale.US,
                    "[%d:a]atrim=start=%.3f:end=%.3f,asetpts=PTS-STARTPTS,volume=%.2f,aresample=48000,aformat=channel_layouts=stereo,adelay=%d|%d,apad=whole_dur=%.3f,atrim=0:%.3f[bgm%d]",
                    inp, ast, aen, vol, delayMs, delayMs, totalDur, totalDur, j
                )
                mixParts += "[bgm$j]"
            }
            val aFinal = if (mixParts.size == 1) {
                fc += "${mixParts[0]}atrim=0:${String.format(Locale.US, "%.3f", totalDur)}[aout]"
                "[aout]"
            } else {
                fc += "${mixParts.joinToString("")}amix=inputs=${mixParts.size}:duration=first:normalize=0[aout]"
                "[aout]"
            }

            val encCheck = FFmpegKit.execute("-hide_banner -encoders")
            val encOut = encCheck.allLogsAsString ?: ""
            val vCodec = when {
                "h264_mediacodec" in encOut -> "h264_mediacodec"
                "libx264" in encOut -> "libx264"
                else -> "mpeg4"
            }

            cmdParts += listOf(
                "-filter_complex", "\"${fc.joinToString(";")}\"",
                "-map", "\"$vCurr\"",
                "-map", "\"$aFinal\"",
                "-c:v", vCodec,
                "-b:v", "${bitrateMbps}M",
                "-pix_fmt", "yuv420p",
                "-c:a", "aac",
                "-b:a", "192k",
                "-movflags", "+faststart",
                "\"${workOut.absolutePath}\""
            )

            val doneLock = Object()
            var finishedOk = false
            var errText = ""
            val sess = FFmpegKit.executeAsync(
                cmdParts.joinToString(" "),
                { session ->
                    synchronized(doneLock) {
                        finishedOk = ReturnCode.isSuccess(session.returnCode)
                        if (!finishedOk) errText = (session.allLogsAsString ?: "FFmpeg failed").takeLast(400)
                        doneLock.notifyAll()
                    }
                },
                { _ -> },
                { stats ->
                    val sec = stats.time / 1000.0
                    val pct = min(99, max(0, ((sec / max(0.2, totalDur)) * 100.0).roundToInt()))
                    exportStateRef.set(
                        exportStateRef.get()
                            .put("progress", pct)
                            .put("currentSec", sec)
                            .put("speed", String.format(Locale.US, "%.1fx", stats.speed))
                            .put("message", "Rendering on Android ($pct%)...")
                    )
                }
            )
            currentExportSession = sess
            synchronized(doneLock) { doneLock.wait() }
            currentExportSession = null

            if (!finishedOk || !workOut.exists()) {
                exportStateRef.set(
                    exportStateRef.get().put("active", false).put("error", errText).put("message", "Export failed")
                )
                return
            }

            val savedPath = saveMp4ToGallery(workOut, galleryFileName)
            exportStateRef.set(
                JSONObject()
                    .put("active", false)
                    .put("progress", 100)
                    .put("currentSec", totalDur)
                    .put("speed", "Done")
                    .put("message", "Saved to Movies/XCut/$galleryFileName")
                    .put("done", true)
                    .put("error", "")
                    .put("outPath", savedPath)
            )
        } catch (e: Exception) {
            exportStateRef.set(
                exportStateRef.get().put("active", false).put("error", e.message ?: "Export error").put("message", "Export failed")
            )
        }
    }

    private fun saveMp4ToGallery(srcFile: File, fileName: String): String {
        val cleanName = if (fileName.endsWith(".mp4")) fileName else "$fileName.mp4"
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val cv = ContentValues().apply {
                put(MediaStore.Video.Media.DISPLAY_NAME, cleanName)
                put(MediaStore.Video.Media.MIME_TYPE, "video/mp4")
                put(MediaStore.Video.Media.RELATIVE_PATH, "${Environment.DIRECTORY_MOVIES}/XCut")
                put(MediaStore.Video.Media.IS_PENDING, 1)
            }
            val resolver = activity.contentResolver
            val uri = resolver.insert(MediaStore.Video.Media.EXTERNAL_CONTENT_URI, cv)
            if (uri != null) {
                resolver.openOutputStream(uri)?.use { out ->
                    srcFile.inputStream().use { inp -> inp.copyTo(out) }
                }
                cv.clear()
                cv.put(MediaStore.Video.Media.IS_PENDING, 0)
                resolver.update(uri, cv, null, null)
                return uri.toString()
            }
        }
        val outDir = File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_MOVIES), "XCut")
        outDir.mkdirs()
        val dst = File(outDir, cleanName)
        srcFile.copyTo(dst, overwrite = true)
        return dst.absolutePath
    }

    private fun openExportedVideo(pathOrUri: String): JSONObject {
        if (pathOrUri.isBlank()) return JSONObject().put("ok", true)
        val uri = if (pathOrUri.startsWith("content://")) {
            Uri.parse(pathOrUri)
        } else {
            FileProvider.getUriForFile(activity, "${activity.packageName}.fileprovider", File(pathOrUri))
        }
        val intent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, "video/mp4")
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        activity.startActivity(Intent.createChooser(intent, "Open Exported Video"))
        return JSONObject().put("ok", true)
    }

    private fun parseVersion(ver: String): List<Int> {
        return Regex("\\d+").findAll(ver).mapNotNull { it.value.toIntOrNull() }.toList().ifEmpty { listOf(0) }
    }

    private fun isNewerVersion(latest: String, current: String): Boolean {
        val a = parseVersion(latest)
        val b = parseVersion(current)
        val n = max(a.size, b.size)
        for (i in 0 until n) {
            val av = a.getOrElse(i) { 0 }
            val bv = b.getOrElse(i) { 0 }
            if (av != bv) return av > bv
        }
        return false
    }

    private fun checkForUpdates(): JSONObject {
        val conn = (URL(LATEST_RELEASE_API).openConnection() as HttpURLConnection).apply {
            connectTimeout = 6000
            readTimeout = 6000
            setRequestProperty("Accept", "application/vnd.github+json")
            setRequestProperty("User-Agent", "XCut-Android/$APP_VERSION")
        }
        val code = conn.responseCode
        if (code == 404) {
            return JSONObject()
                .put("ok", true)
                .put("currentVersion", APP_VERSION)
                .put("latestVersion", APP_VERSION)
                .put("hasUpdate", false)
                .put("noReleases", true)
                .put("htmlUrl", RELEASES_URL)
        }
        if (code != 200) {
            return JSONObject()
                .put("ok", false)
                .put("currentVersion", APP_VERSION)
                .put("hasUpdate", false)
                .put("htmlUrl", RELEASES_URL)
                .put("error", "GitHub returned HTTP $code")
        }
        val data = JSONObject(conn.inputStream.bufferedReader().use { it.readText() })
        val tag = data.optString("tag_name", "").trim()
        val latest = tag.trimStart('v', 'V').ifBlank { APP_VERSION }
        val assets = data.optJSONArray("assets") ?: JSONArray()
        var apkAsset: JSONObject? = null
        for (i in 0 until assets.length()) {
            val a = assets.getJSONObject(i)
            if (a.optString("name").lowercase().endsWith(".apk")) {
                apkAsset = a
                break
            }
        }
        return JSONObject()
            .put("ok", true)
            .put("currentVersion", APP_VERSION)
            .put("latestVersion", latest)
            .put("tagName", tag)
            .put("hasUpdate", isNewerVersion(latest, APP_VERSION))
            .put("noReleases", false)
            .put("releaseName", data.optString("name", tag))
            .put("publishedAt", data.optString("published_at", "").take(10))
            .put("notes", data.optString("body", "").trim())
            .put("htmlUrl", data.optString("html_url", RELEASES_URL))
            .put("downloadUrl", apkAsset?.optString("browser_download_url", "") ?: "")
            .put("assetName", apkAsset?.optString("name", "XCut-Android.apk") ?: "")
    }

    private fun openReleasesPage(url: String): JSONObject {
        val target = url.trim().ifBlank { RELEASES_URL }
        activity.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(target)))
        return JSONObject().put("ok", true)
    }

    private fun downloadAndInstallUpdate(url: String, assetName: String): JSONObject {
        if (!url.startsWith("https://github.com/") &&
            !url.startsWith("https://objects.githubusercontent.com/") &&
            !url.startsWith("https://release-assets.githubusercontent.com/")
        ) {
            return JSONObject().put("error", "Invalid update download URL")
        }
        val safeName = File(assetName.ifBlank { "XCut-Android.apk" }).name
        updStateRef.set(
            JSONObject().put("active", true).put("progress", 0).put("message", "Downloading $safeName...").put("done", false).put("error", "")
        )
        workPool.execute {
            val dest = File(activity.cacheDir, safeName)
            try {
                val conn = (URL(url).openConnection() as HttpURLConnection).apply {
                    connectTimeout = 15000
                    readTimeout = 20000
                    setRequestProperty("User-Agent", "XCut-Android/$APP_VERSION")
                }
                val total = conn.contentLengthLong.coerceAtLeast(0L)
                var downloaded = 0L
                conn.inputStream.use { inp ->
                    dest.outputStream().use { out ->
                        val buf = ByteArray(32768)
                        while (true) {
                            val n = inp.read(buf)
                            if (n <= 0) break
                            out.write(buf, 0, n)
                            downloaded += n
                            val pct = if (total > 0) min(99, ((downloaded * 100) / total).toInt()) else 0
                            updStateRef.set(
                                updStateRef.get().put("progress", pct).put("message", "Downloading... ${downloaded / (1024 * 1024)} MB")
                            )
                        }
                    }
                }
                updStateRef.set(
                    JSONObject().put("active", false).put("progress", 100).put("message", "Launching APK installer...").put("done", true).put("error", "").put("filePath", dest.absolutePath)
                )
                val apkUri = FileProvider.getUriForFile(activity, "${activity.packageName}.fileprovider", dest)
                val intent = Intent(Intent.ACTION_VIEW).apply {
                    setDataAndType(apkUri, "application/vnd.android.package-archive")
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_GRANT_READ_URI_PERMISSION)
                }
                activity.startActivity(intent)
            } catch (e: Exception) {
                updStateRef.set(
                    JSONObject().put("active", false).put("progress", 0).put("message", "Download failed").put("done", false).put("error", e.message ?: "Download error")
                )
            }
        }
        return JSONObject().put("ok", true)
    }

    private fun generateAiVoice(text: String, key: String, voiceId: String): JSONObject {
        if (key.isBlank() || text.isBlank()) return JSONObject().put("error", "Enter ElevenLabs API key & text")
        val url = URL("https://api.elevenlabs.io/v1/text-to-speech/$voiceId")
        val conn = (url.openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            doOutput = true
            setRequestProperty("xi-api-key", key)
            setRequestProperty("Content-Type", "application/json")
        }
        val body = JSONObject().put("text", text).put("model_id", "eleven_multilingual_v2").toString()
        conn.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }
        if (conn.responseCode != 200) return JSONObject().put("error", "ElevenLabs HTTP ${conn.responseCode}")
        val mid = UUID.randomUUID().toString().replace("-", "").take(12)
        val out = File(mediaDir, "${mid}_ai_voice.mp3")
        conn.inputStream.use { inp -> out.outputStream().use { inp.copyTo(it) } }
        val entry = registerLocalFile(out, "audio", mid)
        return JSONObject().put("ok", true).put("item", entryToJson(entry))
    }

    private fun aiSuggestShorts(mediaId: String, key: String, model: String): JSONObject {
        return JSONObject().put("error", "Gemini Video Clip Analyzer is available on Desktop XCut.")
    }
}
