package com.nekopet.app

import android.app.Application
import com.nekopet.app.ai.NekoCoreClient
import com.nekopet.app.data.PetDatabase
import com.nekopet.app.data.PetRepository
import com.nekopet.app.data.ProfileRecord
import com.nekopet.app.platform.PlatformConnections
import com.nekopet.app.platform.SocialAuthorization
import com.nekopet.app.platform.douyin.DouyinCoordinator
import com.nekopet.app.platform.douyin.DouyinRepository
import com.nekopet.app.plugin.PluginProcessBridge
import com.nekopet.app.runtime.ChaquopyNekoPythonRuntime
import com.nekopet.app.runtime.EmbeddedNekoRuntimeHost
import com.nekopet.app.runtime.NekoAssetInstaller
import com.nekopet.app.runtime.NekoRuntimeHost
import java.io.File
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import okhttp3.OkHttpClient
import java.util.concurrent.TimeUnit

class NekoApplication : Application() {
    internal val legacyMobileChannels by lazy { com.nekopet.app.platform.legacyMobileChannelMarker(filesDir) }
    val platformControl by lazy { com.nekopet.app.platform.PlatformControl(File(filesDir, "manager/platform-control.json")) }
    val appScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val runtimeDelegate = lazy {
        val installer = NekoAssetInstaller(filesDir, cacheDir) { assets.open("neko-runtime.zip") }
        EmbeddedNekoRuntimeHost(appScope, ChaquopyNekoPythonRuntime(this),
            File(filesDir, "neko-data"), File(cacheDir, "neko")) { installer.install() }
    }
    val nekoRuntime: NekoRuntimeHost get() = runtimeDelegate.value
    private val presentationDelegate = lazy {
        com.nekopet.app.runtime.CompanionPresentationHost(nekoRuntime,
            CoroutineScope(appScope.coroutineContext + Dispatchers.Main.immediate), settings.companionPaused(),
            { paused -> withContext(Dispatchers.IO) {
                settings.setCompanionPaused(paused)
                if (!paused) settings.setPluginHostStopped(false)
            } }, {
                withContext(Dispatchers.Main.immediate) {
                    com.nekopet.app.overlay.PetOverlayController.disable(this@NekoApplication)
                    com.nekopet.app.web.PetWebViewSession.get(this@NekoApplication).destroy()
                }
                if (nekoRuntime.status.value.state == "ready" && com.chaquo.python.Python.isStarted()) withContext(Dispatchers.IO) {
                    com.chaquo.python.Python.getInstance().getModule("app.companion_native").callAttr("end_current_private_session")
                }
            })
    }
    val companionPresentation get() = presentationDelegate.value
    lateinit var repository: PetRepository
        private set
    lateinit var settings: AppSettings
        private set
    lateinit var coreClient: NekoCoreClient
        private set
    lateinit var chat: ChatEngine
        private set
    lateinit var connections: PlatformConnections
        private set
    lateinit var douyin: DouyinCoordinator
        private set
    lateinit var douyinActions: com.nekopet.app.platform.douyin.DouyinActionRepository
        private set
    private lateinit var database: PetDatabase
    private var initializationJob: Job? = null
    private val httpClient = OkHttpClient.Builder().readTimeout(40, TimeUnit.SECONDS).build()
    private val mutableInitialized = MutableStateFlow(false)
    private val mutableCoreProfiles = MutableStateFlow<List<ProfileRecord>>(emptyList())
    private val mutableCoreError = MutableStateFlow("")
    val coreError: StateFlow<String> = mutableCoreError.asStateFlow()
    private var lastCoreSelection = ""
    @Volatile private var legacyBindings: Map<String, String> = emptyMap()
    val initialized: StateFlow<Boolean> = mutableInitialized.asStateFlow()
    val authorization: SocialAuthorization get() = SocialAuthorization.get(this)
    internal val douyinWebAccounts by lazy {
        com.nekopet.app.platform.douyin.web.DouyinWebAccounts(
            com.nekopet.app.platform.douyin.web.EncryptedWebAccountStorage.create(this))
    }
    internal val douyinMessageCursors by lazy {
        com.nekopet.app.platform.douyin.web.DouyinMessageCursors(
            com.nekopet.app.platform.douyin.web.DouyinCursorStorage(File(noBackupFilesDir, "douyin-message-cursors.json")))
    }
    internal fun douyinInboundMedia(ticket: com.nekopet.app.platform.douyin.web.WebRuntimeTicket, current: () -> Boolean) =
        com.nekopet.app.platform.douyin.web.DouyinInboundMedia(httpClient, { url ->
            withContext(Dispatchers.Main.immediate) {
                check(douyinWebAccounts.runtimeCurrent(ticket) && current()) { "接收账号已变化" }
                com.nekopet.app.platform.douyin.web.DouyinWebProfiles.cookieForLoadedProfile(ticket.browserProfile, url)
            }
        }, current, coreClient::uploadAsset)
    private val douyinMessagingDelegate = lazy {
        com.nekopet.app.platform.douyin.web.DouyinMessagingRuntime(
            CoroutineScope(appScope.coroutineContext + Dispatchers.Main.immediate), douyinWebAccounts,
            { ticket ->
                val config = douyin.currentConfig()
                if (config?.profileId != ticket.profileId || config.accountUid != ticket.uid) false
                else if (!awaitSocialProfile(ticket.profileId)) false
                else {
                    require(douyinWebAccounts.runtimeCurrent(ticket)) { "账号绑定已变化" }
                    douyin.bindRuntime(ticket.profileId, ticket.uid, ticket.runtimeKey)
                    douyinActions.config(com.nekopet.app.platform.douyin.douyinId(ticket.profileId, ticket.uid))
                    true
                }
            },
            { ticket -> com.nekopet.app.platform.douyin.web.DouyinBackgroundPage(this, ticket) },
            { ticket -> com.nekopet.app.platform.douyin.web.DouyinToolBrowser(this, douyinWebAccounts, ticket) { request ->
                val binding = com.nekopet.app.platform.douyin.douyinId(ticket.profileId, ticket.uid)
                val revision = request.authorization?.get("revision") as? kotlinx.serialization.json.JsonPrimitive
                val generation = (request.authorization?.get("toolGeneration") as? kotlinx.serialization.json.JsonPrimitive)?.content?.toLongOrNull()
                platformControl.allowed("douyin", ticket.uid) && generation != null && douyin.toolCurrent(generation, ticket.profileId, ticket.uid, ticket.runtimeKey) &&
                    revision?.content?.toLongOrNull() == douyinActions.cachedConfig(binding)?.revision
            } },
            { ticket -> com.nekopet.app.platform.douyin.web.DouyinPublishBrowser(this, douyinWebAccounts, ticket,
                outputTreeProvider = { douyinActions.config(com.nekopet.app.platform.douyin.douyinId(ticket.profileId, ticket.uid)).config.outputTreeUri },
                actionCurrent = { request ->
                    val binding = com.nekopet.app.platform.douyin.douyinId(ticket.profileId, ticket.uid)
                    val revision = request.authorization?.get("revision") as? kotlinx.serialization.json.JsonPrimitive
                    val generation = (request.authorization?.get("toolGeneration") as? kotlinx.serialization.json.JsonPrimitive)?.content?.toLongOrNull()
                    platformControl.allowed("douyin", ticket.uid) && generation != null && douyin.toolCurrent(generation, ticket.profileId, ticket.uid, ticket.runtimeKey) &&
                        revision?.content?.toLongOrNull() == douyinActions.cachedConfig(binding)?.revision
                }) })
    }
    internal val douyinMessaging get() = douyinMessagingDelegate.value
    internal fun runningDouyinMessaging() = if (douyinMessagingDelegate.isInitialized()) douyinMessagingDelegate.value else null
    private val douyinDutyDelegate = lazy { com.nekopet.app.platform.douyin.web.DouyinDutyHost(this) }
    internal val douyinDuty get() = douyinDutyDelegate.value
    internal val bilibili: com.nekopet.app.platform.bilibili.BilibiliControl by lazy {
        com.nekopet.app.platform.bilibili.NativeBilibiliControl(this)
    }
    internal fun stopDouyinDuty() { if (douyinDutyDelegate.isInitialized()) douyinDutyDelegate.value.stop() }

    suspend fun setPlatformsPaused(paused: Boolean) {
        withContext(Dispatchers.IO) { settings.platformControl.setPaused(paused) }
        if (paused) withContext(Dispatchers.Main.immediate) {
            connections.disconnectAll()
            connections.stopWechatReplyRetries()
            connections.stopQqReplyRetries()
            runningDouyinMessaging()?.stop("平台能力已暂停，宠物继续陪伴")
            stopDouyinDuty()
            appScope.launch { douyin.pause() }
            stopService(android.content.Intent(this@NekoApplication, com.nekopet.app.platform.ConnectionService::class.java))
            stopService(android.content.Intent(this@NekoApplication, com.nekopet.app.platform.douyin.web.DouyinMessagingService::class.java))
            stopService(android.content.Intent(this@NekoApplication, com.nekopet.app.platform.bilibili.BilibiliActivityService::class.java))
        }
    }

    suspend fun stopAllRunning() = withContext(NonCancellable) {
        settings.setPluginHostStopped(true)
        stopService(android.content.Intent(this@NekoApplication, com.nekopet.app.plugin.PluginRuntimeService::class.java))
        setPlatformsPaused(true)
        companionPresentation.shutdown()
        check(nekoRuntime.status.value.state == "stopped") { "核心清理尚未确认，请查看运行记录" }
    }

    override fun onCreate() {
        super.onCreate()
        legacyMobileChannels.retire()
        if (PluginProcessBridge.isPluginProcess(this)) return
        PluginProcessBridge.initialize(this)
        com.nekopet.app.plugin.AndroidAppLauncherBridge.initialize(this)
        com.nekopet.app.platform.douyin.web.DouyinToolHostBridge.initialize(this)
        android.webkit.WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG)
        database = PetDatabase.open(this)
        repository = PetRepository(database, coreProfiles = mutableCoreProfiles, canonicalProfileId = ::canonicalProfileId)
        settings = AppSettings(this)
        authorization.initializeDouyin()
        coreClient = NekoCoreClient(httpClient) {
            nekoRuntime.start()
            val current = withTimeout(180_000) { nekoRuntime.status.first { it.state == "ready" || it.state == "failed" } }
            check(current.state == "ready") { current.error.ifBlank { "原版核心未启动" } }
            current.baseUrl
        }
        chat = ChatEngine(repository, coreClient, platformControl)
        connections = PlatformConnections(settings, repository, chat, appScope, httpClient)
        douyin = DouyinCoordinator(appScope, DouyinRepository(database), repository, chat,
            onToolsSuspended = { key -> com.nekopet.app.platform.douyin.web.DouyinToolHostBridge.cancelActive(key) })
        douyinActions = com.nekopet.app.platform.douyin.DouyinActionRepository(database)
        initializationJob = appScope.launch {
            repository.recoverInterruptedTurns()
            douyinActions.recover()
            douyin.start()
            mutableInitialized.value = true
            // 原版页面新增、删除或切换角色后，社交绑定列表从同一核心刷新。
            while (isActive) {
                if (nekoRuntime.status.value.state == "ready") refreshCoreProfiles()
                delay(2_000)
            }
        }
    }

    suspend fun refreshCoreProfiles() {
        try {
            val roster = coreClient.charactersFromRunning(nekoRuntime) ?: return
            publishCoreProfiles(roster)
        } catch (error: CancellationException) {
            throw error
        } catch (error: Exception) {
            mutableCoreError.value = error.message ?: "无法读取原版角色"
        }
    }

    internal suspend fun awaitSocialProfile(profileId: String): Boolean {
        if (repository.isProfileActive(profileId)) return true
        nekoRuntime.start()
        val ready = try {
            withTimeout(180_000) { nekoRuntime.status.first { it.state == "ready" || it.state == "failed" } }
        } catch (timeout: TimeoutCancellationException) {
            throw java.io.IOException("等待核心启动超时", timeout)
        }
        if (ready.state != "ready") throw java.io.IOException("核心暂不可用")
        val roster = coreClient.charactersFromRunning(nekoRuntime) ?: throw java.io.IOException("核心状态已变化")
        publishCoreProfiles(roster)
        return repository.isProfileActive(profileId)
    }

    private suspend fun publishCoreProfiles(roster: com.nekopet.app.ai.CoreRoster) {
        roster.profiles.forEach { repository.mirrorProfile(it) }
        legacyBindings = roster.bindings
        mutableCoreProfiles.value = roster.profiles
        if (roster.selectedId != lastCoreSelection || roster.profiles.none { it.id == settings.selectedProfileId() }) {
            settings.selectProfile(roster.selectedId)
        }
        lastCoreSelection = roster.selectedId
        mutableCoreError.value = ""
    }

    fun canonicalProfileId(id: String): String = legacyBindings[id] ?: id
    fun activeCompanionProfileId(): String = lastCoreSelection

    override fun onTerminate() {
        if (PluginProcessBridge.isPluginProcess(this)) {
            super.onTerminate()
            return
        }
        // 初始化会访问Room；必须先等待事务的取消清理，不能先关闭数据库。
        runBlocking { initializationJob?.cancelAndJoin() }
        if (douyinMessagingDelegate.isInitialized()) douyinMessaging.stop()
        stopDouyinDuty()
        if (runtimeDelegate.isInitialized()) runBlocking { nekoRuntime.stop() }
        connections.disconnectAll()
        runBlocking { douyin.stop() }
        appScope.cancel()
        httpClient.dispatcher.cancelAll()
        httpClient.connectionPool.evictAll()
        httpClient.dispatcher.executorService.shutdown()
        database.close()
        super.onTerminate()
    }
}
