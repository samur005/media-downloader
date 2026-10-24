package ru.mediadownloader.app

import android.app.Application
import ru.mediadownloader.app.data.HistoryStore
import ru.mediadownloader.app.dl.DownloadManager
import ru.mediadownloader.app.dl.Engine
import ru.mediadownloader.app.dl.Notifs

class App : Application() {
    override fun onCreate() {
        super.onCreate()
        Notifs.createChannels(this)
        HistoryStore.init(this)
        DownloadManager.init(this)
        Engine.init(this)
    }
}
