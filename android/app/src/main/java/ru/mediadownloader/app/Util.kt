package ru.mediadownloader.app

import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

fun formatBytes(b: Long): String {
    if (b <= 0) return "—"
    val units = arrayOf("Б", "КБ", "МБ", "ГБ", "ТБ")
    var v = b.toDouble()
    var i = 0
    while (v >= 1024 && i < units.size - 1) { v /= 1024; i++ }
    return if (i == 0) "${b} Б" else String.format(Locale("ru"), if (v >= 100) "%.0f %s" else "%.1f %s", v, units[i])
}

fun formatDuration(sec: Int): String {
    if (sec <= 0) return ""
    val h = sec / 3600; val m = (sec % 3600) / 60; val s = sec % 60
    return if (h > 0) String.format(Locale.US, "%d:%02d:%02d", h, m, s) else String.format(Locale.US, "%d:%02d", m, s)
}

fun formatEta(sec: Long): String {
    if (sec < 0) return "—"
    val h = sec / 3600; val m = (sec % 3600) / 60; val s = sec % 60
    return if (h > 0) String.format(Locale.US, "%d:%02d:%02d", h, m, s) else String.format(Locale.US, "%02d:%02d", m, s)
}

fun formatDate(ms: Long): String = SimpleDateFormat("d MMM yyyy, HH:mm", Locale("ru")).format(Date(ms))

fun sanitizeFileName(name: String): String =
    name.replace(Regex("[\\\\/:*?\"<>|\\p{Cntrl}]"), "_").trim().trim('.').ifBlank { "file" }.take(150)

private val URL_RE = Regex("""https?://[^\s<>"']+""", RegexOption.IGNORE_CASE)

/** Достаёт ссылку из произвольного текста (в т.ч. из «Поделиться»). */
fun extractUrl(text: String): String? {
    val t = text.trim()
    URL_RE.find(t)?.let { return it.value.trimEnd('.', ',', ')', ';') }
    // «example.com/video» без схемы
    if (!t.contains(' ') && t.contains('.') && !t.startsWith(".") && t.length > 3) return "https://$t"
    return null
}
