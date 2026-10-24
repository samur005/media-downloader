package ru.mediadownloader.app.ui

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.widget.Toast
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Share
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CenterAlignedTopAppBar
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import coil.compose.AsyncImage
import ru.mediadownloader.app.MainViewModel
import ru.mediadownloader.app.data.DownloadState
import ru.mediadownloader.app.data.HistoryItem
import ru.mediadownloader.app.data.HistoryStore
import ru.mediadownloader.app.data.Kind
import ru.mediadownloader.app.data.Status
import ru.mediadownloader.app.dl.DownloadManager
import ru.mediadownloader.app.formatBytes
import ru.mediadownloader.app.formatDate
import ru.mediadownloader.app.formatEta

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun DownloadsScreen(vm: MainViewModel) {
    val states by DownloadManager.states.collectAsState()
    val history by HistoryStore.items.collectAsState()
    val missing by vm.missing.collectAsState()
    var confirm by remember { mutableStateOf<HistoryItem?>(null) }
    val ctx = LocalContext.current
    LaunchedEffect(history.size) { vm.refreshMissing(history) }

    Scaffold(topBar = { CenterAlignedTopAppBar(title = { Text("Загрузки", fontWeight = FontWeight.SemiBold) }) }) { pad ->
        if (states.isEmpty() && history.isEmpty()) {
            Box(Modifier.fillMaxSize().padding(pad), contentAlignment = Alignment.Center) {
                Column(horizontalAlignment = Alignment.CenterHorizontally) {
                    Icon(AppIcons.History, null, Modifier.size(64.dp), tint = MaterialTheme.colorScheme.outline)
                    Spacer(Modifier.height(12.dp))
                    Text("Пока пусто", style = MaterialTheme.typography.titleMedium)
                    Text("Скачанные файлы появятся здесь", color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
        } else LazyColumn(
            Modifier.padding(pad), contentPadding = PaddingValues(16.dp, 8.dp, 16.dp, 24.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            if (states.isNotEmpty()) {
                item { Text("Активные", style = MaterialTheme.typography.titleMedium, color = MaterialTheme.colorScheme.primary) }
                items(states, key = { "s" + it.job.id }) { ActiveCard(it) }
            }
            if (history.isNotEmpty()) {
                item { Text("История", style = MaterialTheme.typography.titleMedium, color = MaterialTheme.colorScheme.primary, modifier = Modifier.padding(top = 8.dp)) }
                items(history, key = { "h" + it.id }) { HistoryCard(it, it.id in missing, ctx, onDelete = { confirm = it }) }
            }
        }
    }
    confirm?.let { item ->
        AlertDialog(
            onDismissRequest = { confirm = null },
            title = { Text("Удалить файл?") },
            text = { Text("«${item.title}» будет удалён с устройства и из истории.") },
            confirmButton = { TextButton(onClick = { vm.deleteHistory(item); confirm = null }) { Text("Удалить") } },
            dismissButton = { TextButton(onClick = { confirm = null }) { Text("Отмена") } },
        )
    }
}

@Composable
private fun Thumb(url: String?, kind: Kind, size: Int = 64) {
    Box(
        Modifier.size(size.dp).clip(RoundedCornerShape(12.dp)).background(MaterialTheme.colorScheme.surfaceVariant),
        contentAlignment = Alignment.Center,
    ) {
        if (url != null) AsyncImage(url, null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
        else Icon(when (kind) { Kind.VIDEO -> AppIcons.Video; Kind.AUDIO -> AppIcons.Music; Kind.FILE -> AppIcons.File }, null,
            tint = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

@Composable
private fun ActiveCard(st: DownloadState) {
    Card(shape = RoundedCornerShape(16.dp), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerHigh)) {
        Column(Modifier.padding(12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Thumb(st.job.thumbnail, st.job.option.kind, 56)
                Spacer(Modifier.width(12.dp))
                Column(Modifier.weight(1f)) {
                    Text(st.job.title, maxLines = 2, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.titleSmall)
                    Text(st.job.option.label, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                if (st.status == Status.FAILED) {
                    IconButton(onClick = { DownloadManager.retry(st.job.id) }) { Icon(Icons.Filled.Refresh, "Повторить") }
                    IconButton(onClick = { DownloadManager.dismiss(st.job.id) }) { Icon(Icons.Filled.Close, "Убрать") }
                } else {
                    IconButton(onClick = { DownloadManager.cancel(st.job.id) }) { Icon(Icons.Filled.Close, "Отменить") }
                }
            }
            Spacer(Modifier.height(8.dp))
            when (st.status) {
                Status.FAILED -> Text(st.error ?: "Ошибка", color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
                Status.RUNNING -> {
                    if (st.percent > 0f) LinearProgressIndicator(progress = { st.percent / 100f }, modifier = Modifier.fillMaxWidth())
                    else LinearProgressIndicator(Modifier.fillMaxWidth())
                    Spacer(Modifier.height(4.dp))
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text("${st.percent.toInt()}%" + if (st.speed.isNotEmpty()) " · ${st.speed}" else "", style = MaterialTheme.typography.bodySmall)
                        Text(if (st.etaSec >= 0) "ост. ${formatEta(st.etaSec)}" else "", style = MaterialTheme.typography.bodySmall)
                    }
                    Text(st.stage, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                else -> {
                    LinearProgressIndicator(Modifier.fillMaxWidth())
                    Spacer(Modifier.height(4.dp))
                    Text(st.stage, style = MaterialTheme.typography.bodySmall)
                }
            }
        }
    }
}

@Composable
private fun HistoryCard(item: HistoryItem, missing: Boolean, ctx: Context, onDelete: () -> Unit) {
    Card(shape = RoundedCornerShape(16.dp), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
        Column(Modifier.padding(12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Thumb(item.thumbnail, item.kind)
                Spacer(Modifier.width(12.dp))
                Column(Modifier.weight(1f)) {
                    Text(item.title, maxLines = 2, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.titleSmall)
                    Text(listOfNotNull(item.label, formatBytes(item.size), formatDate(item.time)).joinToString(" · "),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    if (missing) Text("Файл не найден на устройстве", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                }
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                IconButton(onClick = { openItem(ctx, item) }, enabled = !missing) { Icon(Icons.Filled.PlayArrow, "Открыть") }
                IconButton(onClick = { shareItem(ctx, item) }, enabled = !missing) { Icon(Icons.Filled.Share, "Поделиться") }
                IconButton(onClick = onDelete) { Icon(Icons.Filled.Delete, "Удалить", tint = MaterialTheme.colorScheme.error) }
            }
        }
    }
}

private fun openItem(ctx: Context, item: HistoryItem) {
    val i = Intent(Intent.ACTION_VIEW).setDataAndType(Uri.parse(item.uri), item.mime)
        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
    try { ctx.startActivity(i) } catch (e: ActivityNotFoundException) {
        Toast.makeText(ctx, "Нет приложения для открытия этого файла", Toast.LENGTH_SHORT).show()
    } catch (e: Exception) {
        Toast.makeText(ctx, "Не удалось открыть файл", Toast.LENGTH_SHORT).show()
    }
}

private fun shareItem(ctx: Context, item: HistoryItem) {
    val send = Intent(Intent.ACTION_SEND).setType(item.mime).putExtra(Intent.EXTRA_STREAM, Uri.parse(item.uri))
        .putExtra(Intent.EXTRA_SUBJECT, item.title).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    try {
        ctx.startActivity(Intent.createChooser(send, "Поделиться файлом").addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    } catch (e: Exception) {
        Toast.makeText(ctx, "Не удалось поделиться файлом", Toast.LENGTH_SHORT).show()
    }
}
