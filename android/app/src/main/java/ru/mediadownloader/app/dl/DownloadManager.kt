package ru.mediadownloader.app.dl

import android.content.Context
import android.content.Intent
import androidx.core.content.ContextCompat
import com.yausername.youtubedl_android.YoutubeDL
import com.yausername.youtubedl_android.YoutubeDLRequest
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import ru.mediadownloader.app.data.DownloadJob
import ru.mediadownloader.app.data.DownloadState
import ru.mediadownloader.app.data.HistoryItem
import ru.mediadownloader.app.data.HistoryStore
import ru.mediadownloader.app.data.Kind
import ru.mediadownloader.app.data.Status
import ru.mediadownloader.app.formatBytes
import ru.mediadownloader.app.sanitizeFileName
import java.io.File

object DownloadManager {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val gate = Semaphore(2)
    private val jobs = HashMap<String, Job>()
    private val cancelled = HashSet<String>()
    private lateinit var app: Context

    private val _states = MutableStateFlow<List<DownloadState>>(emptyList())
    val states: StateFlow<List<DownloadState>> = _states

    fun init(ctx: Context) { app = ctx.applicationContext }

    private fun tmpRoot(): File = (app.getExternalFilesDir("tmp") ?: File(app.filesDir, "tmp")).also { it.mkdirs() }

    private fun upd(id: String, f: (DownloadState) -> DownloadState) {
        _states.update { list -> list.map { if (it.job.id == id) f(it) else it } }
    }

    fun enqueue(job: DownloadJob) {
        _states.update { it.filter { s -> s.job.id != job.id } + DownloadState(job)}
        ContextCompat.startForegroundService(app, Intent(app, DownloadService::class.java))
        jobs[job.id] = scope.launch {
            gate.withPermit { run(job) }
        }
    }

    fun retry(id: String) {
        val st = _states.value.firstOrNull { it.job.id == id } ?: return
        if (st.status != Status.FAILED) return
        enqueue(st.job)
    }

    fun dismiss(id: String) { _states.update { l -> l.filter { it.job.id != id } } }

    fun cancel(id: String) {
        cancelled.add(id)
        runCatching { YoutubeDL.getInstance().destroyProcessById(id) }
        jobs[id]?.cancel()
        // задачи в очереди (ещё не стартовали) сразу убираем
        val st = _states.value.firstOrNull { it.job.id == id }
        if (st?.status == Status.QUEUED) dismiss(id)
    }

    private val SPEED_RE = Regex("""at\s+([\d.,]+)\s*([KMGT]?i?B)/s""")
    private val DEST_RE = Regex("""\[download]\s+Destination:""")

    private fun speedRu(line: String): String? {
        val m = SPEED_RE.find(line) ?: return null
        val unit = when (m.groupValues[2]) {
            "B" -> "Б"; "KiB" -> "КиБ"; "MiB" -> "МиБ"; "GiB" -> "ГиБ"; "KB" -> "КБ"; "MB" -> "МБ"; "GB" -> "ГБ"
            else -> m.groupValues[2]
        }
        return "${m.groupValues[1]} $unit/с"
    }

    private suspend fun run(job: DownloadJob) {
        val dir = File(tmpRoot(), job.id).also { it.deleteRecursively(); it.mkdirs() }
        try {
            upd(job.id) { it.copy(status = Status.RUNNING, stage = "Подключение…", percent = 0f) }
            val produced: File
            val name: String
            val mime: String
            if (job.direct != null) {
                val d = job.direct
                val dest = File(dir, sanitizeFileName(d.fileName))
                Http.download(d, dest) { pct, bytes, speed, eta ->
                    upd(job.id) {
                        it.copy(percent = if (pct < 0) 0f else pct, etaSec = eta,
                            speed = if (speed > 0) formatBytes(speed) + "/с" else "",
                            stage = if (pct < 0) "Скачано ${formatBytes(bytes)}" else "Загрузка")
                    }
                }
                produced = dest; name = dest.name; mime = d.mime
            } else {
                Engine.awaitReady()
                val req = YoutubeDLRequest(job.url)
                Engine.commonOptions(req)
                req.addOption("--newline")
                val opt = job.option
                val outTmpl = if (opt.kind == Kind.VIDEO) "%(title).120B.%(ext)s"
                    else "%(artist,uploader,channel|Unknown).80B - %(track,title).120B.%(ext)s"
                req.addOption("-o", dir.absolutePath + "/" + outTmpl)
                req.addOption("--windows-filenames")
                req.addOption("--playlist-items", "1")
                if (opt.kind == Kind.VIDEO) {
                    req.addOption("-S", "res,vcodec:h264,acodec:m4a")
                    req.addOption("-f", opt.format ?: "bv*+ba/b")
                    req.addOption("--merge-output-format", "mp4/mkv")
                } else {
                    req.addOption("-f", opt.format ?: "ba/b")
                    req.addOption("-x")
                    req.addOption("--audio-format", opt.audioFormat ?: "mp3")
                    req.addOption("--audio-quality", "0")
                    // ID3-теги: исполнитель/название/альбом + обложка
                    req.addOption("--embed-metadata")
                    req.addOption("--parse-metadata", "%(artist,uploader,channel)s:%(meta_artist)s")
                    req.addOption("--parse-metadata", "%(track,title)s:%(meta_title)s")
                    req.addOption("--parse-metadata", "%(album,playlist_title|)s:%(meta_album)s")
                    req.addOption("--embed-thumbnail")
                    req.addOption("--convert-thumbnails", "jpg")
                }
                var streamIdx = 0
                val streams = opt.streams.coerceAtLeast(1)
                YoutubeDL.getInstance().execute(req, job.id) { progress, eta, line ->
                    if (DEST_RE.containsMatchIn(line)) streamIdx++
                    val l = line
                    when {
                        l.startsWith("[Merger]") || l.contains("Merging formats") -> upd(job.id) { it.copy(status = Status.PROCESSING, stage = "Объединение видео и звука…", percent = 100f, speed = "", etaSec = -1) }
                        l.startsWith("[ExtractAudio]") || l.startsWith("[VideoConvertor]") || l.startsWith("[FixupM4a]") || l.startsWith("[Fixup") -> upd(job.id) { it.copy(status = Status.PROCESSING, stage = "Конвертация…", percent = 100f, speed = "", etaSec = -1) }
                        progress >= 0 -> {
                            val idx = (streamIdx - 1).coerceIn(0, streams - 1)
                            val overall = ((idx + progress / 100f) / streams * 100f).coerceIn(0f, 100f)
                            val sp = speedRu(l)
                            upd(job.id) {
                                it.copy(status = Status.RUNNING, percent = overall, etaSec = if (streams == 1) eta else -1,
                                    speed = sp ?: it.speed,
                                    stage = if (streams > 1) "Загрузка (поток ${idx + 1} из $streams)" else "Загрузка")
                            }
                        }
                    }
                }
                val files = dir.listFiles()?.filter { it.isFile && !it.name.endsWith(".part") && !it.name.endsWith(".ytdl") && !it.name.endsWith(".temp") && !it.name.endsWith(".jpg") && !it.name.endsWith(".webp") }
                    ?.sortedByDescending { it.length() } ?: emptyList()
                produced = files.firstOrNull() ?: throw IllegalStateException("Файл не был создан (yt-dlp ничего не скачал)")
                name = produced.name
                mime = Http.mimeOf(name)
            }
            upd(job.id) { it.copy(status = Status.SAVING, stage = "Сохранение в память устройства…", percent = 100f, speed = "", etaSec = -1) }
            val kind = when {
                job.option.kind != Kind.FILE -> job.option.kind
                mime.startsWith("video/") -> Kind.VIDEO
                mime.startsWith("audio/") -> Kind.AUDIO
                else -> Kind.FILE
            }
            val uri = MediaSaver.save(app, produced, name, mime, kind)
            val item = HistoryItem(
                id = job.id, title = job.title, uploader = job.uploader, thumbnail = job.thumbnail, kind = job.option.kind,
                label = job.option.label, uri = uri.toString(), fileName = name, mime = mime, size = produced.length(),
                time = System.currentTimeMillis(), sourceUrl = job.url,
            )
            HistoryStore.add(item)
            dismiss(job.id)
            Notifs.done(app, item)
        } catch (e: CancellationException) {
            dismiss(job.id)
        } catch (e: Throwable) {
            if (cancelled.contains(job.id) || e is YoutubeDL.CanceledException) {
                dismiss(job.id)
            } else {
                val msg = Engine.friendlyError(e)
                upd(job.id) { it.copy(status = Status.FAILED, error = msg, stage = "Ошибка") }
                _states.value.firstOrNull { it.job.id == job.id }?.let { Notifs.failed(app, it) }
            }
        } finally {
            cancelled.remove(job.id)
            jobs.remove(job.id)
            runCatching { dir.deleteRecursively() }
        }
    }
}
