package com.nekopet.app.ui

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.background
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.key
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.nekopet.app.NekoApplication
import com.nekopet.app.data.ProfileRecord
import com.nekopet.app.platform.SocialAuthorization
import kotlinx.coroutines.launch

@Composable
fun ConnectionScreen(app: NekoApplication, profile: ProfileRecord, authorization: SocialAuthorization, modifier: Modifier = Modifier,
                     initialCategory: String = "douyin", showCategoryTabs: Boolean = true, platformOnly: Boolean = false) {
    if (initialCategory in setOf("qq", "wechat")) {
        LegacyMobileChannelPage(initialCategory, modifier)
        return
    }
    // 换角色或平台时销毁旧表单、待授权动作和UI协程，不能将它们带到新入口。
    key(profile.id, initialCategory) {
        ConnectionScreenContent(app, profile, authorization, modifier, initialCategory, showCategoryTabs, platformOnly)
    }
}

@Composable
private fun ConnectionScreenContent(app: NekoApplication, profile: ProfileRecord, authorization: SocialAuthorization,
                                    modifier: Modifier, initialCategory: String, showCategoryTabs: Boolean, platformOnly: Boolean) {
    val providerFilter = when (initialCategory) { "qq" -> "QQ"; "wechat" -> "WECHAT"; else -> null }
    val context = LocalContext.current
    val focusManager = LocalFocusManager.current
    val keyboard = LocalSoftwareKeyboardController.current
    val activity = context as? Activity
    val uiScope = rememberCoroutineScope()
    val profiles by remember(app) { app.repository.profiles() }.collectAsStateWithLifecycle(listOf(profile))
    val unknownDeliveries by remember(app) {
        app.repository.unknownDeliveryParts()
    }.collectAsStateWithLifecycle(emptyList())
    val coreError by app.coreError.collectAsStateWithLifecycle()
    val revision by app.settings.revision.collectAsStateWithLifecycle()
    val identities = remember(revision) { app.settings.identities() }
    val states by authorization.state.collectAsStateWithLifecycle()
    var editSocial by remember { mutableStateOf(false) }
    var showDouyinSdk by remember { mutableStateOf(false) }
    val webAccounts = remember(app, providerFilter) { if (providerFilter == null) runCatching { app.douyinWebAccounts } else null }
    var qqRecovery by rememberSaveable { mutableStateOf(false) }
    var qqRecoveryConfirmed by rememberSaveable { mutableStateOf(false) }
    var qqRecoveryError by remember { mutableStateOf("") }
    var selectedCategory by rememberSaveable(profile.id, initialCategory) { mutableStateOf(initialCategory) }
    var choosingProfile by rememberSaveable { mutableStateOf(false) }
    val douyinScroll = rememberScrollState()
    val accountsScroll = rememberScrollState()
    val botsScroll = rememberScrollState()
    val modelsScroll = rememberScrollState()
    val scrolls = mapOf("douyin" to douyinScroll, "accounts" to accountsScroll, "bots" to botsScroll,
        "qq" to botsScroll, "wechat" to botsScroll, "models" to modelsScroll)
    val scroll = scrolls.getValue(selectedCategory)
    var modelsLoaded by rememberSaveable(profile.id) { mutableStateOf(initialCategory == "models") }
    fun selectCategory(id: String) {
        focusManager.clearFocus(force = true)
        keyboard?.hide()
        if (id == "models") modelsLoaded = true
        selectedCategory = id
        uiScope.launch { scrolls.getValue(id).scrollTo(0) }
    }
    Column(modifier.fillMaxSize().background(MaterialTheme.colorScheme.background)) {
        if (showCategoryTabs && providerFilter == null) Surface(color = MaterialTheme.colorScheme.surface, shadowElevation = 1.dp) {
            Column(Modifier.fillMaxWidth().widthIn(max = 720.dp).padding(horizontal = 12.dp, vertical = 4.dp)) {
                val tabs = if (platformOnly) listOf("douyin" to "运行", "accounts" to "账号", "models" to "模型与素材")
                    else listOf("douyin" to "抖音", "accounts" to "账号", "bots" to "集成插件", "models" to "模型图库")
                ConnectionCategoryTabs(tabs,
                    selectedCategory, "connection-nav-", ::selectCategory)
            }
        }
        Column(Modifier.weight(1f).fillMaxWidth().testTag("connection-content").verticalScroll(scroll).padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)) {
            MobileTextButton(onClick = { choosingProfile = !choosingProfile }) {
                Text("当前角色 · ${profile.name}", style = MaterialTheme.typography.titleSmall)
            }
            if (choosingProfile) Column {
                profiles.forEach { candidate ->
                    MobileTextButton(onClick = { app.settings.selectProfile(candidate.id); choosingProfile = false }) {
                        Text(candidate.name + if (candidate.id == profile.id) " ✓" else "")
                    }
                }
                MobileTextButton(onClick = { uiScope.launch { app.refreshCoreProfiles() } }) { Text("刷新角色") }
            }
            if (coreError.isNotBlank()) Text(coreError, color = MaterialTheme.colorScheme.error)
            if (providerFilter == null) key(profile.id) {
                RetainedConnectionCategory(selectedCategory == "douyin") {
                    DouyinControlPanel(app, profile)
                    DeliveryReviewPanel(app, unknownDeliveries.filter {
                        it.provider == "DOUYIN" && it.profileId == profile.id
                    }, profiles) { }
                    MobileTextButton(onClick = { selectCategory("accounts") }) { Text("管理登录账号") }
                    DouyinPhonePanel(app.settings, profile.id)
                }
            }
            if (providerFilter == null) RetainedConnectionCategory(selectedCategory == "accounts") {
                ConnectionSectionHeading("账号管理", if (platformOnly) "登录抖音并绑定当前角色；任务使用此账号的实际连接状态。" else "先登录抖音并绑定角色；微信、QQ 的官方授权与机器人消息通道分别设置。")
                webAccounts?.getOrNull()?.let { accounts ->
                    DouyinWebAccountPanel(accounts, profile, onOpen = { accountId ->
                        context.startActivity(com.nekopet.app.platform.douyin.web.DouyinWebLoginActivity.intent(context, accountId, profile.id))
                    }, onCleanup = { com.nekopet.app.platform.douyin.web.DouyinWebProfiles.clearDeleted(accounts) })
                } ?: PrismPanel { Text("抖音网页账号暂时无法读取，请保留应用数据后重试", color = MaterialTheme.colorScheme.error) }
                if (!platformOnly) PrismPanel {
                    Text("App 账号授权", style = MaterialTheme.typography.titleMedium)
                    Text("微信、QQ 使用应用提供者配置的官方登录；抖音也可选择下方的开放平台接入。", color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodySmall)
                    MobileCheckboxRow("已阅读并确认登录 SDK 提示", app.settings.sdkNoticeAccepted(), { app.settings.setSdkNoticeAccepted(it) })
                    Text("QQ 登录使用腾讯 SDK，设备信息访问开关采用你在上方的实际选择。", color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodySmall)
                    MobileTextButton(modifier = Modifier.testTag("douyin-sdk-options"), onClick = { showDouyinSdk = !showDouyinSdk }) {
                        Text(if (showDouyinSdk) "收起抖音开放平台授权" else "抖音开放平台授权（可选）")
                    }
                    (listOf("wechat" to "微信", "qq" to "QQ") + if (showDouyinSdk) listOf("douyin" to "抖音") else emptyList()).forEach { (platform, label) ->
                        val authorizing = states[platform]?.status in listOf("awaiting", "exchanging", "code_received")
                        Column(Modifier.fillMaxWidth().padding(top = 8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Text(label, style = MaterialTheme.typography.titleSmall)
                            Text(states[platform]?.message ?: if (identities.any {
                                it.platform == platform && app.canonicalProfileId(it.profileId) == profile.id
                            }) "已绑定，可重新授权" else "尚未授权", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            PrismButton(enabled = activity != null && !authorizing,
                                modifier = Modifier.fillMaxWidth().testTag("authorize-$platform"),
                                onClick = { activity?.let { authorization.authorize(it, platform, profile.id) } }) {
                                Text(if (authorizing) "授权处理中" else "打开${label}授权")
                            }
                            if (authorizing) MobileTextButton(modifier = Modifier.testTag("cancel-authorize-$platform"),
                                onClick = { authorization.cancel(platform) }) { Text("取消本次授权") }
                            if (platform == "qq" && authorization.hasQqSession() && !authorizing) MobileTextButton(enabled = activity != null, onClick = {
                                authorization.cancel("qq")
                                qqRecoveryConfirmed = false
                                qqRecoveryError = ""
                                qqRecovery = true
                            }) { Text("恢复授权") }
                        }
                    }
                    identities.filter { app.canonicalProfileId(it.profileId) == profile.id }.forEach { identity ->
                        val label = when (identity.platform) { "wechat" -> "微信"; "qq" -> "QQ"; "douyin" -> "抖音"; else -> identity.platform }
                        SelectionContainer { Text("已绑定 $label · ${identity.openId}", style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(top = 8.dp)) }
                        MobileTextButton(onClick = { app.settings.removeIdentity(identity.platform, identity.appId, identity.openId) }) { Text("移除绑定") }
                    }
                    MobileTextButton(onClick = { editSocial = true }) { Text("应用接入配置") }
                }
            }
            if (!platformOnly || providerFilter != null) RetainedConnectionCategory(selectedCategory in setOf("bots", "qq", "wechat")) {
                LegacyMobileChannelPage("", Modifier.fillMaxWidth())
            }
            if (providerFilter == null) key(profile.id) {
                if (modelsLoaded) RetainedConnectionCategory(selectedCategory == "models") {
                        ConnectionSectionHeading("模型与素材", "模型与 API 统一在原版设置中管理，使用当前角色的模型。")
                        PrismPanel { OriginalModelSettingsEntry() }
                        GalleryPanel(app, profile)
                        PrismPanel {
                            Text("图片与语音", style = MaterialTheme.typography.titleMedium)
                            Text("语音回复以可播放的 WAV 文件发送。请保持 Android System WebView 为新版。", style = MaterialTheme.typography.bodySmall)
                            Text("语音识别可使用 Qwen / Qwen Intl，或原设置中可用的 GLM、Gemini、faster-whisper 手动 / 分段识别。OpenAI、Step、Grok、Soniox 的默认实时模式暂不支持此处的语音文件。", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            Text("Gemini 原生连续语音期间，其他平台的新记忆会在下次文字 / 独立语音识别回合，或会话自然刷新时接入；已确认记忆仍会保留。", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            Text("连接状态与凭据保存不代表真实收发已经验证。", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                }
            }
            Spacer(Modifier.height(16.dp))
        }
    }
    if (qqRecovery) MobileDialog(
        onDismissRequest = { qqRecovery = false },
        title = { Text("恢复 QQ 授权") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("1. 打开 QQ 应用信息，点“强行停止”并确认，结束旧授权页。\n2. 返回这里，勾选下方确认，再点“恢复授权”。\n3. 本应用页面将关闭，重新打开后可再次授权。")
                Text("只清理 QQ 授权请求；个人记忆与已绑定账号保留。", style = MaterialTheme.typography.bodySmall)
                MobileTextButton(onClick = {
                    try {
                        context.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                            Uri.parse("package:com.tencent.mobileqq")))
                    } catch (e: Exception) { qqRecoveryError = "无法打开 QQ 应用信息，请在系统设置中操作：${e.message.orEmpty()}" }
                }) { Text("打开 QQ 应用信息") }
                MobileCheckboxRow("已在 QQ 应用信息点过“强行停止”并确认", qqRecoveryConfirmed, { qqRecoveryConfirmed = it })
                if (qqRecoveryError.isNotBlank()) Text(qqRecoveryError, color = MaterialTheme.colorScheme.error)
            }
        },
        confirmButton = {
            MobileTextButton(enabled = activity != null && qqRecoveryConfirmed, onClick = {
                try {
                    authorization.recoverQqSession()
                    qqRecovery = false
                    // 结束原 ActivityResult 所属任务，重新打开后再创建新的授权调用画面。
                    activity?.finishAndRemoveTask()
                } catch (e: Exception) { qqRecoveryError = e.message ?: "授权恢复未完成，请重试" }
            }) { Text("恢复授权") }
        },
        dismissButton = { MobileTextButton(onClick = { qqRecovery = false }) { Text("暂不恢复") } },
        shape = PrismColors.Shape,
    )
    if (editSocial) SocialApplicationDialog(app, onDismiss = { editSocial = false })
}
