package ru.mediadownloader.app

import android.app.Application
import android.net.Uri
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import ru.mediadownloader.app.data.DirectInfo
import ru.mediadownloader.app.data.DownloadJob
import ru.mediadownloader.app.data.HistoryItem
import ru.mediadownloader.app.data.Kind
import ru.mediadownloader.app.data.MediaMeta
import ru.mediadownloader.app.data.QualityOption
import ru.mediadownloader.app.dl.DownloadManager
import ru.mediadownloader.app.dl.Engine
import ru.mediadownloader.app.dl.Http
import ru.mediadownloader.app.dl.MediaSaver
import java.util.UUID

sealed interface SearchState {
    data object Idle : SearchState
    data object Loading : SearchState
    data class Error(val message: String) : SearchState
    data class Result(val meta: MediaMeta) : SearchState
}

class MainViewModel(app: Application) : AndroidViewModel(app) {
    var url by mutableStateOf("")
    var search by mutableStateOf<SearchState>(SearchState.Idle)
        private set
    var selected by mutableStateOf<QualityOption?>(null)
    var updating by mutableStateOf(false)
        private set
    var updateMessage by mutableStateOf<String?>(null)
        private set
    var nightly by mutableStateOf(false)
    var message by mutableStateOf<String?>(null)

    private val _missing = MutableStateFlow<Set<String>>(emptySet())
    val missing: StateFlow<Set<String>> = _missing

    private var searchJob: Job? = null
    private var gen = 0

    fun onShared(text: String?) {
        val u = text?.let { extractUrl(it) } ?: return
        url = u
        search()
    }

    fun search() {
        val u = extractUrl(url)
        if (u == null) {
            search = SearchState.Error("Введите корректную ссылку (http:// или https://)")
            return
        }
        url = u
        val my = ++gen
        search = SearchState.Loading
        selected = null
        searchJob?.cancel()
        searchJob = viewModelScope.launch {
            val res: SearchState = withContext(Dispatchers.IO) {
                try {
                    val direct = Http.probeDirect(u)
                    if (direct != null) {
                        SearchState.Result(directMeta(u, direct))
                    } else {
                        Engine.awaitReady()
                        val info = Engine.fetchInfo(u)
                        val meta = Engine.buildMeta(u, info)
                        if (meta.video.isEmpty() && meta.audio.isEmpty()) SearchState.Error("Не найдено доступных форматов для скачивания")
                        else SearchState.Result(meta)
                    }
                } catch (e: Throwable) {
                    SearchState.Error(Engine.friendlyError(e))
                }
            }
            if (my != gen) return@launch
            search = res
            if (res is SearchState.Result) {
                val m = res.meta
                selected = when {
                    m.direct != null -> m.video.firstOrNull()
                    else -> m.video.firstOrNull { it.id == "v1080" } ?: m.video.firstOrNull() ?: m.audio.firstOrNull()
                }
            }
        }
    }

    private fun directMeta(url: String, d: DirectInfo): MediaMeta {
        val kind = Kind.FILE
        val opt = QualityOption("file", kind, "Файл", "${d.mime} · ${formatBytes(d.size)}")
        return MediaMeta(url = url, title = d.fileName, uploader = runCatching { Uri.parse(url).host }.getOrNull(),
            site = "Прямая ссылка", durationSec = 0, thumbnail = null, video = listOf(opt), audio = emptyList(), direct = d)
    }

    fun clear() {
        gen++
        searchJob?.cancel()
        url = ""
        search = SearchState.Idle
        selected = null
    }

    fun startDownload() {
        val s = search as? SearchState.Result ?: return
        val opt = selected ?: return
        val m = s.meta
        val suffix = when (opt.kind) { Kind.AUDIO -> " [${opt.label}]"; else -> "" }
        DownloadManager.enqueue(
            DownloadJob(UUID.randomUUID().toString(), m.url, m.title + suffix, m.uploader, m.thumbnail, opt, m.direct)
        )
        message = "Загрузка добавлена"
    }

    fun updateYtDlp() {
        if (updating) return
        updating = true
        updateMessage = null
        viewModelScope.launch {
            val msg = withContext(Dispatchers.IO) {
                try {
                    Engine.awaitReady()
                    Engine.updateYtDlp(nightly)
                } catch (e: Throwable) {
                    "Не удалось обновить: " + (e.message?.lines()?.lastOrNull { it.isNotBlank() } ?: e.toString()).take(200)
                }
            }
            updateMessage = msg
            updating = false
        }
    }

    fun refreshMissing(items: List<HistoryItem>) {
        viewModelScope.launch(Dispatchers.IO) {
            val ctx = getApplication<Application>()
            _missing.value = items.filter { !MediaSaver.exists(ctx, Uri.parse(it.uri)) }.map { it.id }.toSet()
        }
    }

    fun deleteHistory(item: HistoryItem) {
        viewModelScope.launch(Dispatchers.IO) {
            val ctx = getApplication<Application>()
            val ok = MediaSaver.delete(ctx, Uri.parse(item.uri))
            val gone = ok || !MediaSaver.exists(ctx, Uri.parse(item.uri))
            ru.mediadownloader.app.data.HistoryStore.remove(item.id)
            withContext(Dispatchers.Main) {
                message = if (gone) "Файл удалён" else "Файл не удалось удалить из памяти (удалён из списка)"
            }
        }
    }
}
