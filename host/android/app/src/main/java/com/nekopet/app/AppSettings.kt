package com.nekopet.app

import android.content.Context
import com.nekopet.app.phone.PhoneAccount
import com.nekopet.app.phone.PhoneAccountBook
import com.nekopet.app.phone.PhoneBinding
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

@Serializable
data class WechatSettings(val baseUrl: String = "https://ilinkai.weixin.qq.com", val botToken: String = "", val botId: String = "", val ownerUserId: String = "", val profileId: String = "", val cursor: String = "")
@Serializable
data class QqBotSettings(val appId: String = "", val clientSecret: String = "", val sandbox: Boolean = false, val ownerUserId: String = "", val groupId: String = "", val profileId: String = "")
@Serializable
data class SocialSettings(val wechatAppId: String = "", val wechatAppSecret: String = "", val douyinClientKey: String = "", val douyinClientSecret: String = "")
@Serializable
data class AuthorizedIdentity(val platform: String, val appId: String, val openId: String, val profileId: String, val accessToken: String, val refreshToken: String = "", val displayName: String = "", val expiresAt: Long = 0L)

// 平台发送恢复信息保留在应用首选项中，不进入宠物记忆与备份。
@Serializable
internal data class PendingInbound(val source: String, val message: InboundMessage, val autoRetry: Boolean = true, val nextRetryAt: Long = 0L,
    val rawEvent: String = "", val prepared: Boolean = true, val lastError: String = "")

class AppSettings(context: Context) {
    val platformControl = com.nekopet.app.platform.PlatformControl(java.io.File(context.filesDir, "manager/platform-control.json"))
    internal val applicationContext = context.applicationContext
    private val preferences = context.applicationContext.getSharedPreferences("neko-settings", Context.MODE_PRIVATE)
    private val json = Json { encodeDefaults = true; ignoreUnknownKeys = true }
    private val mutableRevision = MutableStateFlow(0)
    val revision: StateFlow<Int> = mutableRevision.asStateFlow()

    @Synchronized fun selectedProfileId(): String = preferences.getString("selected-profile", "").orEmpty()
    @Synchronized fun companionPaused(): Boolean = preferences.getBoolean("companion-presentation-paused", false)
    @Synchronized fun pluginHostStopped(): Boolean = preferences.getBoolean("plugin-host-user-stopped", false)
    @Synchronized fun setPluginHostStopped(value: Boolean) = persist(preferences.edit().putBoolean("plugin-host-user-stopped", value))
    @Synchronized fun setCompanionPaused(value: Boolean) = persist(preferences.edit().putBoolean("companion-presentation-paused", value))
    @Synchronized fun fusionSelectionEpoch(): Long = preferences.getLong("fusion-selection-epoch", 0L)
    @Synchronized fun geminiEndpoint(): String = preferences.getString("gemini-endpoint", "").orEmpty()
    @Synchronized fun setGeminiEndpoint(value: String) = persist(preferences.edit().putString("gemini-endpoint", value))
    @Synchronized fun selectProfile(id: String) {
        val edit = preferences.edit().putString("selected-profile", id)
        if (id != selectedProfileId()) {
            putPhoneBook(edit, phoneBook().invalidate())
            edit.putLong("fusion-selection-epoch", Math.addExact(fusionSelectionEpoch(), 1L))
        }
        persist(edit)
    }
    @Synchronized fun loadWechat(): WechatSettings = read("wechat", WechatSettings())
    @Synchronized fun saveWechat(value: WechatSettings) = write("wechat", value)
    @Synchronized internal fun saveWechatIfCurrent(expected: WechatSettings, value: WechatSettings): Boolean {
        if (loadWechat().copy(cursor = "") != expected.copy(cursor = "")) return false
        write("wechat", value)
        return true
    }
    @Synchronized fun loadQqBot(): QqBotSettings = read("qq-bot", QqBotSettings())
    @Synchronized fun saveQqBot(value: QqBotSettings) {
        val original = loadQqBot()
        saveQqConfiguration(value, original.appId == value.appId && qqNeedsOwnerConfirmation(original))
    }
    @Synchronized internal fun saveQqBotIfCurrent(expected: QqBotSettings, value: QqBotSettings, needsOwner: Boolean = false): Boolean {
        if (loadQqBot() != expected) return false
        saveQqConfiguration(value, needsOwner)
        return true
    }
    @Synchronized fun qqUsesAccountGroupScope(appId: String): Boolean = read<Map<String, String>>("qq-group-formats", emptyMap())[appId] == "account"
    @Synchronized internal fun qqNeedsOwnerConfirmation(value: QqBotSettings): Boolean =
        value.ownerUserId.isBlank() && preferences.getString("qq-owner-confirmation", "") == json.encodeToString(value)

    private fun saveQqConfiguration(value: QqBotSettings, needsOwner: Boolean) {
        val original = loadQqBot()
        val formats = read<Map<String, String>>("qq-group-formats", emptyMap()).toMutableMap()
        // 先登记升级前账号，再登记新账号；两者与凭据同次提交，原 source JSON 保持不变。
        if (original.appId.isNotBlank()) formats.putIfAbsent(original.appId, "legacy")
        if (value.appId.isNotBlank()) formats.putIfAbsent(value.appId, "account")
        persist(preferences.edit().putString("qq-bot", json.encodeToString(value))
            .putString("qq-group-formats", json.encodeToString(formats))
            .putString("qq-owner-confirmation", if (needsOwner && value.ownerUserId.isBlank()) json.encodeToString(value) else ""))
    }
    @Synchronized fun loadSocial(): SocialSettings = read("social", SocialSettings())
    @Synchronized fun saveSocial(value: SocialSettings) {
        val edit = preferences.edit().putString("social", json.encodeToString(value))
        val previous = loadSocial()
        if (previous.douyinClientKey != value.douyinClientKey || previous.douyinClientSecret != value.douyinClientSecret) {
            putPhoneBook(edit, phoneBook().invalidate(null))
        }
        persist(edit)
    }
    @Synchronized fun identities(): List<AuthorizedIdentity> = read("identities", emptyList())
    @Synchronized fun saveIdentity(value: AuthorizedIdentity) {
        val all = identities().filterNot { it.platform == value.platform && it.appId == value.appId && it.openId == value.openId } + value
        val edit = preferences.edit().putString("identities", json.encodeToString(all))
        if (value.platform == "douyin") {
            val key = PhoneAccount(value.profileId, value.appId, value.openId).takeIf {
                it.profileId.isNotBlank() && it.appId.isNotBlank() && it.openId.isNotBlank() && it.appId == loadSocial().douyinClientKey
            }
            putPhoneBook(edit, phoneBook().invalidate(key))
        }
        persist(edit)
    }
    @Synchronized fun removeIdentity(platform: String, appId: String, openId: String) {
        val all = identities().filterNot { it.platform == platform && it.appId == appId && it.openId == openId }
        val edit = preferences.edit().putString("identities", json.encodeToString(all))
        if (platform == "douyin") {
            val book = phoneBook()
            fun matches(key: PhoneAccount) = key.appId == appId && key.openId == openId
            val next = book.invalidate(book.current?.takeUnless(::matches))
            putPhoneBook(edit, next.copy(petAccounts = next.petAccounts.filterNot(::matches).toSet()))
        }
        persist(edit)
    }
    private fun phoneBook() = read("douyin-phone-accounts", PhoneAccountBook())
    @Synchronized internal fun phoneGeneration(): Long = phoneBook().generation
    @Synchronized internal fun saveDouyinIdentityIfCurrent(expected: Long?, value: AuthorizedIdentity): Boolean {
        if (value.platform != "douyin" || expected != phoneGeneration() || value.appId != loadSocial().douyinClientKey) return false
        saveIdentity(value)
        return true
    }
    @Synchronized internal fun withPhoneGeneration(expected: Long, action: () -> Boolean): Boolean =
        phoneBook().generation == expected && action()
    private fun putPhoneBook(edit: android.content.SharedPreferences.Editor, value: PhoneAccountBook) {
        edit.putString("douyin-phone-accounts", json.encodeToString(value))
    }
    @Synchronized internal fun phoneBinding(profileId: String): PhoneBinding? {
        val book = phoneBook()
        val key = book.current ?: return null
        if (key.profileId != profileId || key.appId != loadSocial().douyinClientKey) return null
        return PhoneBinding(key, book.generation, key in book.petAccounts)
    }
    /** 比较签发时的代次；切号再切回、或旧 UI 的延迟点击，都不能改到新身份。 */
    @Synchronized internal fun setPhonePetRole(expected: PhoneBinding, pet: Boolean): Boolean {
        if (phoneBinding(expected.account.profileId) != expected || selectedProfileId() != expected.account.profileId) return false
        val book = phoneBook()
        val roles = if (pet) book.petAccounts + expected.account else book.petAccounts - expected.account
        if (roles != book.petAccounts) write("douyin-phone-accounts", book.invalidate().copy(petAccounts = roles))
        return true
    }
    @Synchronized fun sdkNoticeAccepted(): Boolean = preferences.getBoolean("sdk-notice", false)
    @Synchronized fun setSdkNoticeAccepted(value: Boolean) = persist(preferences.edit().putBoolean("sdk-notice", value))

    @Synchronized internal fun pending(provider: String, source: String): List<PendingInbound> = read<List<PendingInbound>>("pending-$provider", emptyList()).filter { it.source == source }
    @Synchronized internal fun pendingFromOtherSource(provider: String, source: String, accountId: String, eventId: String): Boolean =
        read<List<PendingInbound>>("pending-$provider", emptyList()).any { it.source != source && it.message.accountId == accountId && it.message.eventId == eventId }
    @Synchronized internal fun savePending(provider: String, pending: PendingInbound) {
        val all = read<List<PendingInbound>>("pending-$provider", emptyList())
        write("pending-$provider", all.filterNot { it.source == pending.source && it.message.eventId == pending.message.eventId } + pending)
    }
    @Synchronized internal fun removePending(provider: String, source: String, eventId: String) {
        write("pending-$provider", read<List<PendingInbound>>("pending-$provider", emptyList()).filterNot { it.source == source && it.message.eventId == eventId })
    }
    @Synchronized internal fun stopPendingRetries(provider: String, source: String, eventId: String? = null) {
        val all = read<List<PendingInbound>>("pending-$provider", emptyList())
        write("pending-$provider", all.map {
            if (it.source == source && (eventId == null || it.message.eventId == eventId)) it.copy(autoRetry = false) else it
        })
    }
    @Synchronized internal fun deferPendingRetry(provider: String, source: String, eventId: String, until: Long) {
        val all = read<List<PendingInbound>>("pending-$provider", emptyList())
        write("pending-$provider", all.map {
            if (it.source == source && it.message.eventId == eventId) it.copy(nextRetryAt = until) else it
        })
    }
    @Synchronized internal fun pauseUntil(source: String): Long = if (preferences.getString("wechat-pause-source", "") == source) preferences.getLong("wechat-pause-until", 0L) else 0L
    @Synchronized internal fun pauseWechat(source: String, until: Long) = persist(preferences.edit().putString("wechat-pause-source", source).putLong("wechat-pause-until", until))

    private inline fun <reified T> read(key: String, fallback: T): T {
        val raw = preferences.getString(key, null) ?: return fallback
        return try { json.decodeFromString<T>(raw) } catch (e: IllegalArgumentException) { throw IllegalArgumentException("配置 $key 损坏：${e.message}", e) }
    }
    private inline fun <reified T> write(key: String, value: T) = persist(preferences.edit().putString(key, json.encodeToString(value)))
    private fun persist(editor: android.content.SharedPreferences.Editor) {
        check(editor.commit()) { "配置未能写入设备存储" }
        mutableRevision.value += 1
    }
}
