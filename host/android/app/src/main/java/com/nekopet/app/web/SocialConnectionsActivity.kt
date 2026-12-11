package com.nekopet.app.web

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.SystemBarStyle
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.imePadding
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.ui.unit.dp
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.nekopet.app.NekoApplication
import com.nekopet.app.overlay.PetOverlayController
import com.nekopet.app.platform.SocialAuthorization
import com.nekopet.app.ui.ConnectionScreen
import com.nekopet.app.ui.NekoTheme
import com.nekopet.app.ui.PrismButton
import com.nekopet.app.fusion.FusionActivity

/** 仅抖音保留宿主管理页；旧微信/QQ入口转向实际集成插件。 */
class SocialConnectionsActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val category = intent.getStringExtra("platformCategory")?.takeIf { it in setOf("douyin", "qq", "wechat") }
        if (category != "douyin") {
            val pluginId = when (category) { "qq" -> "qq_auto_reply"; "wechat" -> "wechat_integration"; else -> "" }
            OriginalSettingsActivity.openPlugins(this, pluginId)
            finish()
            return
        }
        enableEdgeToEdge(statusBarStyle = SystemBarStyle.light(android.graphics.Color.TRANSPARENT, android.graphics.Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.light(android.graphics.Color.WHITE, android.graphics.Color.WHITE))
        window.setSoftInputMode(android.view.WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
        val app = application as NekoApplication
        val authorization = SocialAuthorization.get(app)
        authorization.initializeDouyin()
        setContent {
            NekoTheme { SocialConnectionsContent(app, authorization, category, ::finish) }
        }
    }

    override fun onStart() {
        super.onStart()
        PetOverlayController.parkForApp(this)
    }

    override fun onStop() {
        PetOverlayController.restoreAfterApp(this, restoreOverlay = !isChangingConfigurations)
        super.onStop()
    }

    @Suppress("DEPRECATION", "OVERRIDE_DEPRECATION")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        SocialAuthorization.get(application as NekoApplication).onActivityResult(requestCode, resultCode, data)
    }
}

@Composable
private fun SocialConnectionsContent(app: NekoApplication, authorization: SocialAuthorization, category: String, closePage: () -> Unit) {
    val initialized by app.initialized.collectAsStateWithLifecycle()
    val profiles by remember(app) { app.repository.profiles() }.collectAsStateWithLifecycle(emptyList())
    val revision by app.settings.revision.collectAsStateWithLifecycle()
    val selectedId = remember(revision) { app.settings.selectedProfileId() }
    val profile = profiles.firstOrNull { it.id == selectedId } ?: profiles.firstOrNull()
    val context = LocalContext.current
    Column(Modifier.fillMaxSize().safeDrawingPadding().imePadding()) {
        Surface(color = MaterialTheme.colorScheme.surface, tonalElevation = 0.dp) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            TextButton(onClick = closePage, modifier = Modifier.testTag("back-to-plugins")) { Text("‹ 返回") }
            Column(Modifier.weight(1f)) {
                Text("Project N.E.K.O.", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary)
                Text("抖音 · 账号与任务", style = MaterialTheme.typography.titleMedium)
            }
        }
        }
        if (!initialized || profile == null) {
            Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
        } else ConnectionScreen(app, profile, authorization, Modifier.weight(1f).fillMaxWidth(),
            initialCategory = category, platformOnly = true)
    }
}
