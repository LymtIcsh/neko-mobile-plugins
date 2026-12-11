package com.nekopet.app.plugin

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import androidx.core.content.ContextCompat

/** 首次解锁后的开机/升级恢复，不打开 Activity 或角色会话。 */
class PluginBootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action !in setOf(Intent.ACTION_BOOT_COMPLETED, Intent.ACTION_USER_UNLOCKED, Intent.ACTION_MY_PACKAGE_REPLACED)) return
        if (!PluginStartupPolicy.allowed(context)) return
        runCatching { ContextCompat.startForegroundService(context, Intent(context, PluginRuntimeService::class.java)) }
            .onFailure {
                context.getSharedPreferences("neko-plugin-host", Context.MODE_PRIVATE).edit()
                    .putString("state", "system_start_rejected").apply()
            }
    }
}
