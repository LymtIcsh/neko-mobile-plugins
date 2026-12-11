package com.nekopet.app.plugin

import android.content.Context
import android.os.UserManager
import com.nekopet.app.AppSettings
import java.io.File
import org.json.JSONObject

/** 只读取原核心保存的用户意图；开机入口不启用任何原先关闭的能力。 */
internal object PluginStartupPolicy {
    fun allowed(intentFile: File, unlocked: Boolean, userStopped: Boolean): Boolean {
        if (!unlocked || userStopped || !intentFile.isFile || intentFile.length() > 65_536) return false
        return runCatching {
            val saved = JSONObject(intentFile.readText())
            saved.opt("analyzer_enabled") == true && saved.opt("user_plugin_enabled") == true
        }.getOrDefault(false)
    }

    fun allowed(context: Context): Boolean {
        val unlocked = context.getSystemService(UserManager::class.java).isUserUnlocked
        if (!unlocked) return false
        return allowed(File(context.filesDir, "neko-data/config/agent_runtime_intent.json"), true,
            AppSettings(context).pluginHostStopped())
    }
}
