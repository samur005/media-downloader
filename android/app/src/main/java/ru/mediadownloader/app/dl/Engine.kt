package ru.mediadownloader.app.dl

import android.content.Context
import com.yausername.ffmpeg.FFmpeg
import com.yausername.youtubedl_android.YoutubeDL
import com.yausername.youtubedl_android.YoutubeDLRequest
import com.yausername.youtubedl_android.mapper.VideoFormat
import com.yausername.youtubedl_android.mapper.VideoInfo
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import ru.mediadownloader.app.data.Kind
import ru.mediadownloader.app.data.MediaMeta
import ru.mediadownloader.app.data.QualityOption
import ru.mediadownloader.app.formatBytes
import kotlin.math.roundToLong

sealed interface EngineState {
    data object Loading : EngineState
    data object Ready : EngineState
    data class Failed(val message: String) : EngineState
}

object Engine {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val _state = MutableStateFlow<EngineState>(EngineState.Loading)
    val state: StateFlow<EngineState> = _state
    private val _version = MutableStateFlow<String?>(null)
    val version: StateFlow<String?> = _version
    private lateinit var app: Context

    fun init(ctx: Context) {
        app = ctx.applicationContext
        start()
    }

    fun start() {
        _state.value = EngineState.Loading
        scope.launch {
            try {
                YoutubeDL.getInstance().init(app)
                FFmpeg.getInstance().init(app)
                refreshVersion()
                _state.value = EngineState.Ready
            } catch (e: Throwable) {
                _state.value = EngineState.Failed(e.message ?: e.toString())
            }
        }
    }

    fun refreshVersion() {
        _version.value = runCatching { YoutubeDL.getInstance().versionName(app) ?: YoutubeDL.getInstance().version(app) }.getOrNull()
    }

    suspend fun awaitReady() {
        val s = _state.first { it !is EngineState.Loading }
        if (s is EngineState.Failed) throw IllegalStateException("Движок не запущен: ${s.message}")
    }

    /** Обновление yt-dlp внутри приложения. Возвращает сообщение для пользователя. */
    fun updateYtDlp(nightly: Boolean): String {
        val channel = if (nightly) YoutubeDL.UpdateChannel.NIGHTLY else YoutubeDL.UpdateChannel.STABLE
        val st = YoutubeDL.getInstance().updateYoutubeDL(app, channel)
        refreshVersion()
        return when (st) {
            YoutubeDL.UpdateStatus.DONE -> "yt-dlp обновлён до версии ${_version.value ?: ""}"
            YoutubeDL.UpdateStatus.ALREADY_UP_TO_DATE -> "Уже установлена последняя версия ${_version.value ?: ""}"
            else -> "Готово"
        }
    }

    fun commonOptions(req: YoutubeDLRequest): YoutubeDLRequest = req.apply {
        addOption("--no-playlist")
        addOption("--socket-timeout", 30)
        addOption("--retries", 10)
        addOption("--fragment-retries", 10)
        addOption("--no-mtime")
    }

    fun fetchInfo(url: String): VideoInfo {
        val req = YoutubeDLRequest(url)
        commonOptions(req)
        req.addOption("--playlist-items", "1")
        return YoutubeDL.getInstance().getInfo(req)
    }

    private val STD = intArrayOf(144, 240, 360, 480, 720, 1080, 1440, 2160, 4320)

    private fun bucket(h: Int): Int = STD.firstOrNull { h <= it * 1.05 } ?: 4320

    private fun hasVideo(f: VideoFormat) = f.height > 0 && (f.vcodec == null || f.vcodec != "none")
    private fun hasAudio(f: VideoFormat) = f.acodec != null && f.acodec != "none"
    private fun sizeOf(f: VideoFormat): Long = if (f.fileSize > 0) f.fileSize else f.fileSizeApproximate

    fun buildMeta(url: String, info: VideoInfo): MediaMeta {
        val formats = info.formats ?: arrayListOf()
        val duration = info.duration
        fun estimate(f: VideoFormat): Long {
            val s = sizeOf(f)
            if (s > 0) return s
            val br = if (f.tbr > 0) f.tbr else f.abr
            return if (br > 0 && duration > 0) (br * 1000.0 / 8 * duration).roundToLong() else 0
        }

        val bestAudio = formats.filter { !hasVideo(it) && hasAudio(it) }.maxWithOrNull(compareBy({ it.abr }, { it.tbr }))
        val audioSize = bestAudio?.let { estimate(it) } ?: 0L

        val video = formats.filter { hasVideo(it) }.groupBy { bucket(it.height) }.toSortedMap(compareByDescending { it }).map { (b, list) ->
            val maxH = list.maxOf { it.height }
            val best = list.maxWithOrNull(compareBy({ it.height }, { it.tbr }, { it.fps }))!!
            val needAudio = !hasAudio(best)
            val size = estimate(best) + if (needAudio) audioSize else 0
            val fps = if (best.fps > 30) " · ${best.fps} к/с" else ""
            val res = if (best.width > 0) "${best.width}×${best.height}" else "${best.height}p"
            val detail = buildString {
                append(res).append(fps)
                if (size > 0) append(" · ≈").append(formatBytes(size))
                append(" · MP4")
            }
            QualityOption(
                id = "v$b", kind = Kind.VIDEO, label = "${b}p" + if (b >= 2160) " (4K)" else "",
                detail = detail,
                format = "bv*[height<=$maxH]+ba/b[height<=$maxH]/bv*+ba/b",
                streams = if (needAudio) 2 else 1,
            )
        }.toMutableList()
        val noHeights = video.isEmpty()
        if (noHeights && (formats.isEmpty() || bestAudio == null)) {
            video += QualityOption("vbest", Kind.VIDEO, "Лучшее доступное", "Автовыбор лучшего видео + звука · MP4/MKV",
                format = "bv*+ba/b", streams = 2)
        }

        val audioDur = duration
        fun audioEst(kbps: Int) = if (audioDur > 0) " · ≈" + formatBytes((kbps * 1000.0 / 8 * audioDur).roundToLong()) else ""
        val abr = bestAudio?.let { if (it.abr > 0) it.abr else it.tbr } ?: 0
        val audio = listOf(
            QualityOption("a_mp3", Kind.AUDIO, "MP3", "Конвертация, лучшее качество (VBR)" + audioEst(245),
                format = "ba/b", audioFormat = "mp3"),
            QualityOption("a_m4a", Kind.AUDIO, "M4A (AAC)", "Без потерь качества, если есть исходный M4A" + (if (abr > 0) audioEst(abr) else ""),
                format = "ba[ext=m4a]/ba/b", audioFormat = "m4a"),
            QualityOption("a_opus", Kind.AUDIO, "OPUS", "Лучшее соотношение качество/размер" + (if (abr > 0) audioEst(abr) else ""),
                format = "ba[acodec=opus]/ba/b", audioFormat = "opus"),
        )
        val title = info.title?.takeIf { it.isNotBlank() } ?: info.fulltitle?.takeIf { it.isNotBlank() } ?: info.id ?: url
        val site = info.extractorKey?.takeIf { it.isNotBlank() } ?: info.extractor
        return MediaMeta(
            url = url, title = title, uploader = info.uploader?.takeIf { it.isNotBlank() },
            site = site, durationSec = duration, thumbnail = info.thumbnail?.takeIf { it.isNotBlank() },
            video = video, audio = audio, direct = null,
        )
    }

    fun friendlyError(t: Throwable): String {
        val raw = (t.message ?: t.toString())
        val errLine = raw.lines().lastOrNull { it.contains("ERROR", true) } ?: raw.lines().lastOrNull { it.isNotBlank() } ?: raw
        val l = raw.lowercase()
        val hint = when {
            "unsupported url" in l -> "Ссылка не поддерживается: на странице не найдено видео или аудио."
            "drm" in l -> "Контент защищён DRM — скачать его невозможно."
            "sign in to confirm" in l || "not a bot" in l || "cookies" in l && ("sign in" in l || "login" in l) ->
                "Сайт требует вход в аккаунт или подтверждение, что вы не бот (нужны cookies) — это приложение пока так не умеет."
            "private video" in l || "this video is private" in l -> "Видео приватное."
            "video unavailable" in l || "not available" in l -> "Видео недоступно (удалено, ограничено по региону или возрасту)."
            "age" in l && "restricted" in l -> "Видео с возрастным ограничением — требуется вход в аккаунт."
            "http error 403" in l -> "Сайт отказал в доступе (HTTP 403). Попробуйте обновить yt-dlp."
            "http error 404" in l -> "Страница не найдена (HTTP 404)."
            "http error 429" in l -> "Слишком много запросов (HTTP 429). Попробуйте позже."
            "unable to download webpage" in l || "urlopen error" in l || "name or service not known" in l ||
                "temporary failure" in l || "network is unreachable" in l || "timed out" in l || "unknownhost" in l ->
                "Нет соединения с сайтом. Проверьте интернет."
            "no space left" in l -> "Недостаточно места на устройстве."
            else -> null
        }
        val tail = errLine.replace(Regex("^ERROR:\\s*", RegexOption.IGNORE_CASE), "").trim().take(300)
        return if (hint != null) hint else "Ошибка: $tail"
    }
}
