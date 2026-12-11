package com.nekopet.app.web

import android.Manifest
import android.os.Handler
import android.os.Looper
import android.webkit.JavascriptInterface
import android.view.ViewConfiguration
import android.view.Choreographer

/** Web 页面只能请求宿主行为，具体处理随 WebView 当前所在表面切换。 */
interface PetHostActions {
    fun setInputFocused(focused: Boolean)
    fun openOriginalSettings()
    fun openSocialConnections()
    fun hideOverlay()
    fun stopPet()
    fun onPageReady()
    fun onPageError(message: String)
    fun onMediaPermissionNeeded(permissions: Set<String>)
    fun onGeometryChanged(payload: String) = Unit
}

class AndroidPetBridge(
    actions: PetHostActions,
    private val mainHandler: Handler = Handler(Looper.getMainLooper()),
) {
    @Volatile
    private var currentActions = actions
    @Volatile
    private var surfaceGeneration = 0L
    private var longPressId: String? = null
    private var longPressTask: Runnable? = null
    private var longPressCallback: ((String) -> Unit)? = null
    private data class GeometryUpdate(val generation: Long, val actions: PetHostActions, val payload: String)
    private val geometryLock = Any()
    private var pendingGeometry: GeometryUpdate? = null
    private var geometryScheduled = false
    private val geometryFrame = Choreographer.FrameCallback {
        val update = synchronized(geometryLock) {
            geometryScheduled = false
            pendingGeometry.also { pendingGeometry = null }
        }
        if (update != null && update.generation == surfaceGeneration && update.actions === currentActions) {
            update.actions.onGeometryChanged(update.payload)
        }
    }

    fun updateSurfaceGeneration(generation: Long) {
        surfaceGeneration = generation
        synchronized(geometryLock) { pendingGeometry = null }
        cancelPendingLongPress()
    }

    fun setLongPressCallback(callback: ((String) -> Unit)?) { longPressCallback = callback }

    fun cancelPendingLongPress() {
        longPressTask?.let { mainHandler.removeCallbacks(it) }
        longPressTask = null
        longPressId = null
    }

    /** 原生时限不受后台WebView计时器节流影响；菜单仍由当前JS手势所有者决定。 */
    @JavascriptInterface
    fun beginLongPress(id: String, generation: Long) {
        mainHandler.post {
            if (generation != surfaceGeneration) return@post
            cancelPendingLongPress()
            longPressId = id
            val task = Runnable {
                if (generation == surfaceGeneration && longPressId == id) {
                    longPressTask = null
                    longPressId = null
                    longPressCallback?.invoke(id)
                }
            }
            longPressTask = task
            mainHandler.postDelayed(task, ViewConfiguration.getLongPressTimeout().toLong())
        }
    }

    @JavascriptInterface
    fun cancelLongPress(id: String, generation: Long) {
        mainHandler.post {
            if (generation == surfaceGeneration && longPressId == id) cancelPendingLongPress()
        }
    }

    fun updateActions(actions: PetHostActions) {
        currentActions = actions
    }

    @JavascriptInterface
    fun setInputFocused(focused: Boolean) = dispatch { setInputFocused(focused) }

    @JavascriptInterface
    fun openOriginalSettings() = dispatch { openOriginalSettings() }

    @JavascriptInterface
    fun openSocialConnections() = dispatch { openSocialConnections() }

    @JavascriptInterface
    fun hideOverlay() = dispatch { hideOverlay() }

    @JavascriptInterface
    fun stopPet() = dispatch { stopPet() }

    @JavascriptInterface
    fun pageReady() = dispatch { onPageReady() }

    @JavascriptInterface
    fun reportError(message: String) = dispatch { onPageError(message.take(500)) }

    @JavascriptInterface
    fun requestAudioPermission() = dispatch {
        onMediaPermissionNeeded(setOf(Manifest.permission.RECORD_AUDIO))
    }

    @JavascriptInterface
    fun reportGeometry(generation: Long, payload: String) {
        if (generation != surfaceGeneration) return
        val schedule = synchronized(geometryLock) {
            if (generation != surfaceGeneration) return
            pendingGeometry = GeometryUpdate(generation, currentActions, payload)
            if (geometryScheduled) false else { geometryScheduled = true; true }
        }
        if (schedule) mainHandler.post { Choreographer.getInstance().postFrameCallback(geometryFrame) }
    }

    fun notifyMediaPermissionNeeded(permissions: Set<String>) = dispatch {
        onMediaPermissionNeeded(permissions)
    }

    private fun dispatch(block: PetHostActions.() -> Unit) {
        val actions = currentActions
        val generation = surfaceGeneration
        if (Looper.myLooper() == Looper.getMainLooper()) {
            actions.block()
        } else {
            mainHandler.post {
                if (generation == surfaceGeneration && actions === currentActions) actions.block()
            }
        }
    }
}
