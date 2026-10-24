package ru.mediadownloader.app.dl

import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import ru.mediadownloader.app.data.Kind
import java.io.File

/** Сохраняет файл в публичные папки: Movies / Music / Download через MediaStore (Android 8–14). */
object MediaSaver {
    const val SUBDIR = "MediaDownloader"

    fun save(ctx: Context, src: File, displayName: String, mime: String, kind: Kind): Uri {
        val (collection, dirName) = collectionFor(kind)
        val values = ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME, displayName)
            put(MediaStore.MediaColumns.MIME_TYPE, mime)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                put(MediaStore.MediaColumns.RELATIVE_PATH, "$dirName/$SUBDIR")
                put(MediaStore.MediaColumns.IS_PENDING, 1)
            } else {
                @Suppress("DEPRECATION")
                val dir = File(Environment.getExternalStoragePublicDirectory(dirName), SUBDIR).also { it.mkdirs() }
                put("_data", uniqueFile(dir, displayName).absolutePath)
            }
        }
        val resolver = ctx.contentResolver
        val uri = resolver.insert(collection, values) ?: throw java.io.IOException("Не удалось создать запись в MediaStore")
        try {
            resolver.openOutputStream(uri, "w")!!.use { out -> src.inputStream().use { it.copyTo(out, 256 * 1024) } }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                resolver.update(uri, ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) }, null, null)
            }
        } catch (e: Exception) {
            runCatching { resolver.delete(uri, null, null) }
            throw e
        }
        return uri
    }

    @Suppress("DEPRECATION")
    private fun collectionFor(kind: Kind): Pair<Uri, String> = when (kind) {
        Kind.VIDEO -> MediaStore.Video.Media.EXTERNAL_CONTENT_URI to Environment.DIRECTORY_MOVIES
        Kind.AUDIO -> MediaStore.Audio.Media.EXTERNAL_CONTENT_URI to Environment.DIRECTORY_MUSIC
        Kind.FILE -> (if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) MediaStore.Downloads.EXTERNAL_CONTENT_URI
        else MediaStore.Files.getContentUri("external")) to Environment.DIRECTORY_DOWNLOADS
    }

    private fun uniqueFile(dir: File, name: String): File {
        var f = File(dir, name)
        if (!f.exists()) return f
        val base = name.substringBeforeLast('.', name)
        val ext = name.substringAfterLast('.', "").let { if (it.isEmpty()) "" else ".$it" }
        var i = 1
        while (f.exists()) { f = File(dir, "$base ($i)$ext"); i++ }
        return f
    }

    /** Удаляет файл из MediaStore. true, если удалено. */
    fun delete(ctx: Context, uri: Uri): Boolean = try {
        ctx.contentResolver.delete(uri, null, null) > 0
    } catch (e: Exception) { false }

    fun exists(ctx: Context, uri: Uri): Boolean = try {
        ctx.contentResolver.query(uri, arrayOf(MediaStore.MediaColumns._ID), null, null, null)?.use { it.count > 0 } ?: false
    } catch (e: Exception) { false }
}
