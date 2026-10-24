package ru.mediadownloader.app.dl

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import androidx.core.app.NotificationCompat
import ru.mediadownloader.app.MainActivity
import ru.mediadownloader.app.R
import ru.mediadownloader.app.data.DownloadState
import ru.mediadownloader.app.data.HistoryItem
import ru.mediadownloader.app.data.Status
import ru.mediadownloader.app.formatEta

object Notifs {
    const val CH_PROGRESS = "progress"
    const val CH_DONE = "done"
    const val FG_ID = 1001

    fun createChannels(ctx: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val nm = ctx.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CH_PROGRESS, "Загрузки", NotificationManager.IMPORTANCE_LOW).apply {
            description = "Ход выполнения загрузок"; setShowBadge(false)
        })
        nm.createNotificationChannel(NotificationChannel(CH_DONE, "Завершённые загрузки", NotificationManager.IMPORTANCE_DEFAULT).apply {
            description = "Уведомления о завершении и ошибках"
        })
    }

    private fun openApp(ctx: Context): PendingIntent = PendingIntent.getActivity(
        ctx, 0, Intent(ctx, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    fun foreground(ctx: Context, states: List<DownloadState>): Notification {
        val active = states.filter { it.active }
        val lead = active.firstOrNull { it.status != Status.QUEUED } ?: active.firstOrNull()
        val b = NotificationCompat.Builder(ctx, CH_PROGRESS)
            .setSmallIcon(android.R.drawable.stat_sys_download)
            .setOnlyAlertOnce(true).setOngoing(true).setContentIntent(openApp(ctx))
            .setCategory(NotificationCompat.CATEGORY_PROGRESS)
        if (lead == null) {
            return b.setContentTitle("Загрузчик медиа").setContentText("Подготовка…").setProgress(0, 0, true).build()
        }
        val rest = active.size - 1
        val text = buildString {
            when (lead.status) {
                Status.RUNNING -> {
                    append("${lead.percent.toInt()}%")
                    if (lead.speed.isNotEmpty()) append(" · ").append(lead.speed)
                    if (lead.etaSec >= 0) append(" · ост. ").append(formatEta(lead.etaSec))
                }
                else -> append(lead.stage)
            }
            if (rest > 0) append(" · ещё в очереди: $rest")
        }
        b.setContentTitle(lead.job.title).setContentText(text).setSubText(null)
        if (lead.status == Status.RUNNING && lead.percent > 0) b.setProgress(100, lead.percent.toInt(), false)
        else b.setProgress(0, 0, true)
        val cancel = PendingIntent.getService(
            ctx, 1, Intent(ctx, DownloadService::class.java).setAction(DownloadService.ACTION_CANCEL).putExtra("id", lead.job.id),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        b.addAction(0, "Отмена", cancel)
        return b.build()
    }

    fun done(ctx: Context, item: HistoryItem) {
        val view = Intent(Intent.ACTION_VIEW).setDataAndType(Uri.parse(item.uri), item.mime).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        val pi = PendingIntent.getActivity(ctx, item.id.hashCode(), view, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n = NotificationCompat.Builder(ctx, CH_DONE)
            .setSmallIcon(android.R.drawable.stat_sys_download_done)
            .setContentTitle("Загрузка завершена").setContentText(item.title)
            .setStyle(NotificationCompat.BigTextStyle().bigText(item.title))
            .setContentIntent(pi).setAutoCancel(true).build()
        notify(ctx, item.id.hashCode(), n)
    }

    fun failed(ctx: Context, st: DownloadState) {
        val n = NotificationCompat.Builder(ctx, CH_DONE)
            .setSmallIcon(android.R.drawable.stat_notify_error)
            .setContentTitle("Не удалось скачать").setContentText(st.job.title)
            .setStyle(NotificationCompat.BigTextStyle().bigText("${st.job.title}\n${st.error ?: ""}"))
            .setContentIntent(openApp(ctx)).setAutoCancel(true).build()
        notify(ctx, st.job.id.hashCode(), n)
    }

    private fun notify(ctx: Context, id: Int, n: Notification) {
        try {
            ctx.getSystemService(NotificationManager::class.java).notify(id, n)
        } catch (_: SecurityException) { }
    }
}
