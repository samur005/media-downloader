package ru.mediadownloader.app.data

enum class Kind { VIDEO, AUDIO, FILE }

/** Один выбираемый вариант загрузки (качество видео / аудиоформат / файл). */
data class QualityOption(
    val id: String,
    val kind: Kind,
    val label: String,
    val detail: String,
    /** селектор формата yt-dlp (-f) */
    val format: String? = null,
    /** целевой аудиоформат: mp3 / m4a / opus */
    val audioFormat: String? = null,
    /** сколько потоков будет скачано (видео+аудио = 2) — для общего прогресса */
    val streams: Int = 1,
)

data class DirectInfo(
    val url: String,
    val fileName: String,
    val mime: String,
    val size: Long,
)

data class MediaMeta(
    val url: String,
    val title: String,
    val uploader: String?,
    val site: String?,
    val durationSec: Int,
    val thumbnail: String?,
    val video: List<QualityOption>,
    val audio: List<QualityOption>,
    val direct: DirectInfo?,
)

data class DownloadJob(
    val id: String,
    val url: String,
    val title: String,
    val uploader: String?,
    val thumbnail: String?,
    val option: QualityOption,
    val direct: DirectInfo?,
)

enum class Status { QUEUED, RUNNING, PROCESSING, SAVING, FAILED }

data class DownloadState(
    val job: DownloadJob,
    val status: Status = Status.QUEUED,
    val percent: Float = 0f,
    val speed: String = "",
    val etaSec: Long = -1,
    val stage: String = "В очереди",
    val error: String? = null,
) {
    val active get() = status != Status.FAILED
}

data class HistoryItem(
    val id: String,
    val title: String,
    val uploader: String?,
    val thumbnail: String?,
    val kind: Kind,
    val label: String,
    val uri: String,
    val fileName: String,
    val mime: String,
    val size: Long,
    val time: Long,
    val sourceUrl: String,
)
