package ru.mediadownloader.app.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CenterAlignedTopAppBar
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import ru.mediadownloader.app.MainViewModel
import ru.mediadownloader.app.dl.Engine
import ru.mediadownloader.app.dl.EngineState

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(vm: MainViewModel) {
    val version by Engine.version.collectAsState()
    val engine by Engine.state.collectAsState()
    Scaffold(topBar = { CenterAlignedTopAppBar(title = { Text("Настройки", fontWeight = FontWeight.SemiBold) }) }) { pad ->
        Column(
            Modifier.padding(pad).verticalScroll(rememberScrollState()).padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Card(shape = RoundedCornerShape(20.dp), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerHigh)) {
                Column(Modifier.padding(16.dp)) {
                    Text("Движок yt-dlp", style = MaterialTheme.typography.titleMedium)
                    Spacer(Modifier.height(4.dp))
                    Text(
                        when (engine) {
                            EngineState.Loading -> "Запуск…"
                            is EngineState.Failed -> "Не запущен"
                            EngineState.Ready -> "Версия: ${version ?: "неизвестна"}"
                        },
                        style = MaterialTheme.typography.bodyMedium,
                    )
                    Text(
                        "Сайты часто меняются — если загрузка перестала работать, обновите yt-dlp.",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    Spacer(Modifier.height(12.dp))
                    Row {
                        FilterChip(selected = !vm.nightly, onClick = { vm.nightly = false }, label = { Text("Стабильная") })
                        Spacer(Modifier.width(8.dp))
                        FilterChip(selected = vm.nightly, onClick = { vm.nightly = true }, label = { Text("Nightly") })
                    }
                    Spacer(Modifier.height(12.dp))
                    Button(onClick = { vm.updateYtDlp() }, enabled = !vm.updating && engine == EngineState.Ready, modifier = Modifier.fillMaxWidth()) {
                        Text(if (vm.updating) "Обновление…" else "Обновить yt-dlp")
                    }
                    if (vm.updating) { Spacer(Modifier.height(8.dp)); LinearProgressIndicator(Modifier.fillMaxWidth()) }
                    vm.updateMessage?.let { Spacer(Modifier.height(8.dp)); Text(it, style = MaterialTheme.typography.bodyMedium) }
                }
            }
            Card(shape = RoundedCornerShape(20.dp), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerHigh)) {
                Column(Modifier.padding(16.dp)) {
                    Text("Куда сохраняются файлы", style = MaterialTheme.typography.titleMedium)
                    Spacer(Modifier.height(4.dp))
                    Text("• Видео — Movies/MediaDownloader\n• Аудио — Music/MediaDownloader\n• Прочие файлы — Download/MediaDownloader",
                        style = MaterialTheme.typography.bodyMedium)
                }
            }
            Card(shape = RoundedCornerShape(20.dp), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerHigh)) {
                Column(Modifier.padding(16.dp)) {
                    Text("О приложении", style = MaterialTheme.typography.titleMedium)
                    Spacer(Modifier.height(4.dp))
                    Text(
                        "Загрузчик медиа 1.0.0. Работает на базе yt-dlp, ffmpeg и Python (библиотека youtubedl-android) — всё выполняется на устройстве.\n\n" +
                            "Ограничения: контент с DRM и сайты, требующие вход в аккаунт (cookies), не поддерживаются. " +
                            "Скачивайте только то, на что у вас есть права.",
                        style = MaterialTheme.typography.bodyMedium,
                    )
                }
            }
        }
    }
}
