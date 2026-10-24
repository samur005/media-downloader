package ru.mediadownloader.app.ui

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.CenterAlignedTopAppBar
import androidx.compose.material3.Scaffold
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import coil.compose.AsyncImage
import ru.mediadownloader.app.MainViewModel
import ru.mediadownloader.app.SearchState
import ru.mediadownloader.app.data.MediaMeta
import ru.mediadownloader.app.data.QualityOption
import ru.mediadownloader.app.dl.Engine
import ru.mediadownloader.app.dl.EngineState
import ru.mediadownloader.app.formatDuration

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun DownloadScreen(vm: MainViewModel, onStart: () -> Unit) {
    val engine by Engine.state.collectAsState()
    val focus = LocalFocusManager.current
    val clipboard = LocalClipboardManager.current
    Scaffold(topBar = { CenterAlignedTopAppBar(title = { Text("Загрузчик медиа", fontWeight = FontWeight.SemiBold) }) }) { pad ->
        Box(Modifier.fillMaxSize().padding(pad)) {
            LazyColumn(
                contentPadding = PaddingValues(16.dp, 8.dp, 16.dp, 110.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                when (val e = engine) {
                    EngineState.Loading -> item {
                        Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer)) {
                            Column(Modifier.padding(16.dp)) {
                                Text("Подготовка движка yt-dlp…", style = MaterialTheme.typography.titleSmall)
                                Text("Первый запуск занимает несколько секунд — распаковываются Python и ffmpeg.",
                                    style = MaterialTheme.typography.bodySmall)
                                Spacer(Modifier.height(8.dp))
                                LinearProgressIndicator(Modifier.fillMaxWidth())
                            }
                        }
                    }
                    is EngineState.Failed -> item {
                        Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)) {
                            Column(Modifier.padding(16.dp)) {
                                Text("Не удалось запустить движок", style = MaterialTheme.typography.titleSmall)
                                Text(e.message.take(300), style = MaterialTheme.typography.bodySmall)
                                Spacer(Modifier.height(8.dp))
                                OutlinedButton(onClick = { Engine.start() }) { Text("Повторить") }
                            }
                        }
                    }
                    EngineState.Ready -> {}
                }
                item {
                    OutlinedTextField(
                        value = vm.url, onValueChange = { vm.url = it },
                        modifier = Modifier.fillMaxWidth(),
                        label = { Text("Ссылка на видео, аудио или файл") },
                        singleLine = true, shape = RoundedCornerShape(16.dp),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Search),
                        keyboardActions = KeyboardActions(onSearch = { focus.clearFocus(); vm.search() }),
                        trailingIcon = {
                            if (vm.url.isNotEmpty()) IconButton(onClick = { vm.clear() }) { Icon(Icons.Filled.Close, "Очистить") }
                            else IconButton(onClick = { clipboard.getText()?.text?.let { vm.url = it } }) { Icon(AppIcons.Paste, "Вставить") }
                        },
                    )
                }
                item {
                    Button(
                        onClick = { focus.clearFocus(); vm.search() },
                        enabled = vm.url.isNotBlank() && vm.search !is SearchState.Loading,
                        modifier = Modifier.fillMaxWidth().height(52.dp),
                    ) {
                        Icon(Icons.Filled.Search, null)
                        Spacer(Modifier.width(8.dp))
                        Text("Найти", style = MaterialTheme.typography.titleMedium)
                    }
                }
                when (val s = vm.search) {
                    SearchState.Idle -> item {
                        Text(
                            "Вставьте ссылку или поделитесь ей из браузера/другого приложения через «Поделиться» → «Загрузчик медиа». " +
                                "Поддерживаются YouTube и сотни других сайтов, а также прямые ссылки на файлы.",
                            style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.padding(top = 8.dp),
                        )
                    }
                    SearchState.Loading -> item {
                        Row(Modifier.fillMaxWidth().padding(24.dp), horizontalArrangement = Arrangement.Center, verticalAlignment = Alignment.CenterVertically) {
                            CircularProgressIndicator(Modifier.size(28.dp), strokeWidth = 3.dp)
                            Spacer(Modifier.width(16.dp))
                            Text("Получаем информацию…")
                        }
                    }
                    is SearchState.Error -> item {
                        Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)) {
                            Row(Modifier.padding(16.dp), verticalAlignment = Alignment.Top) {
                                Icon(Icons.Filled.Warning, null, tint = MaterialTheme.colorScheme.error)
                                Spacer(Modifier.width(12.dp))
                                Text(s.message, color = MaterialTheme.colorScheme.onErrorContainer)
                            }
                        }
                    }
                    is SearchState.Result -> {
                        item { MetaCard(s.meta) }
                        if (s.meta.video.isNotEmpty()) {
                            item { SectionTitle(if (s.meta.direct != null) "Файл" else "Видео", if (s.meta.direct != null) AppIcons.File else AppIcons.Video) }
                            items(s.meta.video, key = { it.id }) { o -> OptionRow(o, vm.selected?.id == o.id) { vm.selected = o } }
                        }
                        if (s.meta.audio.isNotEmpty()) {
                            item { SectionTitle("Только аудио", AppIcons.Music) }
                            items(s.meta.audio, key = { it.id }) { o -> OptionRow(o, vm.selected?.id == o.id) { vm.selected = o } }
                        }
                    }
                }
            }
            AnimatedVisibility(vm.selected != null, modifier = Modifier.align(Alignment.BottomEnd).padding(16.dp)) {
                ExtendedFloatingActionButton(
                    onClick = onStart,
                    icon = { Icon(AppIcons.Download, null) },
                    text = { Text(vm.selected?.let { "Скачать · ${it.label}" } ?: "Скачать") },
                )
            }
        }
    }
}

private fun androidx.compose.foundation.lazy.LazyListScope.items(
    list: List<QualityOption>, key: (QualityOption) -> Any, content: @Composable (QualityOption) -> Unit,
) = items(list.size, key = { key(list[it]) }) { content(list[it]) }

@Composable
private fun SectionTitle(text: String, icon: androidx.compose.ui.graphics.vector.ImageVector) {
    Row(Modifier.padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, null, tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(20.dp))
        Spacer(Modifier.width(8.dp))
        Text(text, style = MaterialTheme.typography.titleMedium, color = MaterialTheme.colorScheme.primary)
    }
}

@Composable
private fun MetaCard(m: MediaMeta) {
    Card(shape = RoundedCornerShape(20.dp), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerHigh)) {
        Column {
            Box(Modifier.fillMaxWidth().aspectRatio(16f / 9f).background(MaterialTheme.colorScheme.surfaceVariant)) {
                if (m.thumbnail != null) {
                    AsyncImage(model = m.thumbnail, contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
                } else {
                    Icon(if (m.direct != null) AppIcons.File else AppIcons.Video, null, Modifier.size(56.dp).align(Alignment.Center),
                        tint = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                val dur = formatDuration(m.durationSec)
                if (dur.isNotEmpty()) {
                    Surface(
                        modifier = Modifier.align(Alignment.BottomEnd).padding(8.dp),
                        shape = RoundedCornerShape(8.dp), color = Color.Black.copy(alpha = 0.75f),
                    ) { Text(dur, color = Color.White, style = MaterialTheme.typography.labelMedium, modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp)) }
                }
            }
            Column(Modifier.padding(16.dp)) {
                Text(m.title, style = MaterialTheme.typography.titleMedium, maxLines = 3, overflow = TextOverflow.Ellipsis)
                val sub = listOfNotNull(m.uploader, m.site).joinToString(" · ")
                if (sub.isNotEmpty()) Text(sub, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}

@Composable
private fun OptionRow(o: QualityOption, selected: Boolean, onClick: () -> Unit) {
    Surface(
        shape = RoundedCornerShape(16.dp),
        color = if (selected) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surfaceContainerLow,
        modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(16.dp)).clickable(onClick = onClick),
    ) {
        Row(Modifier.padding(horizontal = 8.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            RadioButton(selected = selected, onClick = onClick)
            Column(Modifier.weight(1f)) {
                Text(o.label, style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.SemiBold)
                Text(o.detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}
