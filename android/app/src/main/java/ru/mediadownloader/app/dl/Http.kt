package ru.mediadownloader.app.dl

import android.webkit.MimeTypeMap
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import ru.mediadownloader.app.data.DirectInfo
import ru.mediadownloader.app.sanitizeFileName
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLDecoder

object Http {
    const val UA = "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"

    private fun open(url: String, connectTimeout: Int = 10_000, readTimeout: Int = 20_000): HttpURLConnection {
        var current = url
        repeat(10) {
            val c = URL(current).openConnection() as HttpURLConnection
            c.instanceFollowRedirects = false
            c.connectTimeout = connectTimeout
            c.readTimeout = readTimeout
            c.setRequestProperty("User-Agent", UA)
            c.setRequestProperty("Accept", "*/*")
            c.setRequestProperty("Accept-Encoding", "identity")
            val code = c.responseCode
            if (code in intArrayOf(301, 302, 303, 307, 308)) {
                val loc = c.getHeaderField("Location")
                c.disconnect()
                if (loc.isNullOrBlank()) throw java.io.IOException("Redirect without Location")
                current = URL(URL(current), loc).toString()
            } else return c
        }
        throw java.io.IOException("Слишком много перенаправлений")
    }

    private fun mimeFromExt(name: String): String? {
        val ext = name.substringAfterLast('.', "").lowercase()
        if (ext.isEmpty()) return null
        return when (ext) {
            "mkv" -> "video/x-matroska"
            "opus" -> "audio/ogg"
            "m4a" -> "audio/mp4"
            "webm" -> "video/webm"
            else -> MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext)
        }
    }

    fun mimeOf(name: String): String = mimeFromExt(name) ?: "application/octet-stream"

    private fun fileNameOf(c: HttpURLConnection, url: String): String {
        val cd = c.getHeaderField("Content-Disposition")
        if (cd != null) {
            Regex("""filename\*\s*=\s*[^']*'[^']*'([^;]+)""", RegexOption.IGNORE_CASE).find(cd)?.let {
                runCatching { return sanitizeFileName(URLDecoder.decode(it.groupValues[1].trim().trim('"'), "UTF-8")) }
            }
            Regex("""filename\s*=\s*"?([^";]+)"?""", RegexOption.IGNORE_CASE).find(cd)?.let {
                val raw = it.groupValues[1].trim()
                // заголовки приходят как ISO-8859-1, пробуем починить UTF-8
                val fixed = runCatching { String(raw.toByteArray(Charsets.ISO_8859_1), Charsets.UTF_8) }.getOrDefault(raw)
                return sanitizeFileName(if (fixed.contains('\uFFFD')) raw else fixed)
            }
        }
        val path = runCatching { URL(c.url.toString()).path }.getOrDefault("")
        var seg = path.substringAfterLast('/').let { runCatching { URLDecoder.decode(it, "UTF-8") }.getOrDefault(it) }
        if (seg.isBlank()) seg = runCatching { URL(url).host }.getOrDefault("file")
        if (!seg.contains('.')) {
            val ext = c.contentType?.substringBefore(';')?.trim()?.let { MimeTypeMap.getSingleton().getExtensionFromMimeType(it) }
            if (ext != null) seg += ".$ext"
        }
        return sanitizeFileName(seg)
    }

    private val NOT_DIRECT_TYPES = listOf(
        "text/", "application/json", "application/xml", "application/xhtml", "application/javascript",
        "application/x-mpegurl", "application/vnd.apple.mpegurl", "application/dash+xml", "application/vnd.ms-sstr",
    )
    private val MANIFEST_EXT = listOf(".m3u8", ".mpd", ".f4m", ".ism")

    /** Возвращает DirectInfo, если ссылка ведёт на сам файл (не HTML-страницу / манифест). */
    fun probeDirect(url: String): DirectInfo? {
        if (!url.startsWith("http", ignoreCase = true)) return null
        val c = try { open(url, 8_000, 12_000) } catch (e: Exception) { return null }
        try {
            if (c.responseCode !in 200..299) return null
            val type = (c.contentType ?: "").substringBefore(';').trim().lowercase()
            val path = runCatching { URL(c.url.toString()).path.lowercase() }.getOrDefault("")
            if (MANIFEST_EXT.any { path.endsWith(it) }) return null
            val attachment = c.getHeaderField("Content-Disposition")?.contains("attachment", true) == true
            if (type.isEmpty() && !attachment) return null
            if (NOT_DIRECT_TYPES.any { type.startsWith(it) }) {
                // text/plain с вложением — всё же файл
                if (!(attachment && !type.startsWith("text/html"))) return null
            }
            val name = fileNameOf(c, url)
            val mime = if (type.isEmpty() || type == "application/octet-stream" || type == "binary/octet-stream")
                mimeFromExt(name) ?: "application/octet-stream" else type
            return DirectInfo(c.url.toString(), name, mime, c.contentLengthLong)
        } finally {
            c.disconnect()
        }
    }

    /** Прямая загрузка файла с прогрессом. onProgress(percent 0..100 или -1, скорость Б/с, eta сек) */
    suspend fun download(
        info: DirectInfo,
        dest: File,
        onProgress: (percent: Float, bytes: Long, speedBps: Long, etaSec: Long) -> Unit,
    ) {
        val c = open(info.url, 15_000, 30_000)
        try {
            if (c.responseCode !in 200..299) throw java.io.IOException("HTTP ${c.responseCode}")
            val total = c.contentLengthLong.takeIf { it > 0 } ?: info.size
            var done = 0L
            var lastT = System.nanoTime()
            var lastB = 0L
            var speed = 0.0
            c.inputStream.use { input ->
                FileOutputStream(dest).use { out ->
                    val buf = ByteArray(64 * 1024)
                    while (true) {
                        currentCoroutineContext().ensureActive()
                        val n = input.read(buf)
                        if (n < 0) break
                        out.write(buf, 0, n)
                        done += n
                        val now = System.nanoTime()
                        if (now - lastT >= 500_000_000L) {
                            val inst = (done - lastB) * 1e9 / (now - lastT)
                            speed = if (speed == 0.0) inst else speed * 0.6 + inst * 0.4
                            lastT = now; lastB = done
                            val pct = if (total > 0) done * 100f / total else -1f
                            val eta = if (total > 0 && speed > 1) ((total - done) / speed).toLong() else -1L
                            onProgress(pct, done, speed.toLong(), eta)
                        }
                    }
                }
            }
            onProgress(100f, done, speed.toLong(), 0)
        } finally {
            c.disconnect()
        }
    }
}
