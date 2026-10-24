package ru.mediadownloader.app.data

import android.content.Context
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

object HistoryStore {
    private lateinit var file: File
    private val _items = MutableStateFlow<List<HistoryItem>>(emptyList())
    val items: StateFlow<List<HistoryItem>> = _items

    @Synchronized
    fun init(ctx: Context) {
        if (::file.isInitialized) return
        file = File(ctx.filesDir, "history.json")
        _items.value = load()
    }

    private fun load(): List<HistoryItem> = try {
        if (!file.exists()) emptyList() else {
            val arr = JSONArray(file.readText())
            (0 until arr.length()).mapNotNull { i ->
                val o = arr.getJSONObject(i)
                runCatching {
                    HistoryItem(
                        id = o.getString("id"),
                        title = o.getString("title"),
                        uploader = o.optString("uploader").ifBlank { null },
                        thumbnail = o.optString("thumbnail").ifBlank { null },
                        kind = Kind.valueOf(o.getString("kind")),
                        label = o.optString("label"),
                        uri = o.getString("uri"),
                        fileName = o.optString("fileName"),
                        mime = o.optString("mime", "*/*"),
                        size = o.optLong("size"),
                        time = o.optLong("time"),
                        sourceUrl = o.optString("sourceUrl"),
                    )
                }.getOrNull()
            }
        }
    } catch (e: Exception) {
        emptyList()
    }

    @Synchronized
    private fun persist(list: List<HistoryItem>) {
        val arr = JSONArray()
        list.forEach {
            arr.put(JSONObject().apply {
                put("id", it.id); put("title", it.title); put("uploader", it.uploader ?: "")
                put("thumbnail", it.thumbnail ?: ""); put("kind", it.kind.name); put("label", it.label)
                put("uri", it.uri); put("fileName", it.fileName); put("mime", it.mime)
                put("size", it.size); put("time", it.time); put("sourceUrl", it.sourceUrl)
            })
        }
        runCatching { file.writeText(arr.toString()) }
    }

    @Synchronized
    fun add(item: HistoryItem) {
        val list = listOf(item) + _items.value.filter { it.id != item.id }
        _items.value = list
        persist(list)
    }

    @Synchronized
    fun remove(id: String) {
        val list = _items.value.filter { it.id != id }
        _items.value = list
        persist(list)
    }
}
