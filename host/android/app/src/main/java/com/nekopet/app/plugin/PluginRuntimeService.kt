package com.nekopet.app.plugin

import android.annotation.SuppressLint
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import com.nekopet.app.MainActivity
import com.nekopet.app.NekoApplication
import com.nekopet.app.R
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.first

/** 开机只恢复插件宿主；账号批准、单插件开关仍由原生命周期校验。 */
@SuppressLint("ForegroundServiceType")
class PluginRuntimeService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var startup: Job? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val app = application as NekoApplication
        if (intent?.action == ACTION_STOP_ALL) {
            app.settings.setPluginHostStopped(true)
            startup?.cancel()
            state("stopped_by_user")
            app.appScope.launch { app.stopAllRunning() }
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return START_NOT_STICKY
        }
        if (!PluginStartupPolicy.allowed(this)) {
            stopSelf()
            return START_NOT_STICKY
        }
        foreground("正在恢复已获准的自动启动插件")
        if (startup == null) startup = scope.launch {
            try {
                state("starting")
                app.nekoRuntime.start()
                val ready = withTimeout(240_000) { app.nekoRuntime.status.first { it.state == "ready" || it.state == "failed" } }
                check(ready.state == "ready")
                state("ready")
                foreground("插件宿主运行中；账号连接状态请查看插件")
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (_: Exception) {
                state("startup_failed")
                foreground("插件宿主恢复失败，请打开应用查看运行记录")
                stopSelf()
            }
        }
        return START_STICKY
    }

    private fun state(value: String) {
        val boot = runCatching { java.io.File("/proc/sys/kernel/random/boot_id").readText().trim() }.getOrDefault("unknown")
        getSharedPreferences("neko-plugin-host", MODE_PRIVATE).edit().putString("state", value)
            .putString("boot_id", boot).putLong("updated_at_ms", System.currentTimeMillis()).apply()
    }

    private fun foreground(message: String) {
        val manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel(CHANNEL, "插件后台运行", NotificationManager.IMPORTANCE_LOW))
        val flags = PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        val open = PendingIntent.getActivity(this, 40, Intent(this, MainActivity::class.java), flags)
        val stop = PendingIntent.getService(this, 41, Intent(this, PluginRuntimeService::class.java).setAction(ACTION_STOP_ALL), flags)
        val notification = NotificationCompat.Builder(this, CHANNEL).setSmallIcon(R.drawable.ic_pet)
            .setContentTitle("N.E.K.O. 插件").setContentText(message).setContentIntent(open)
            .setOnlyAlertOnce(true).setOngoing(true).addAction(0, "停止全部", stop).build()
        ServiceCompat.startForeground(this, 4210, notification,
            if (Build.VERSION.SDK_INT >= 34) ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE else 0)
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }

    companion object {
        private const val CHANNEL = "neko_plugin_runtime"
        const val ACTION_STOP_ALL = "com.nekopet.app.plugin.STOP_ALL"
    }
}
