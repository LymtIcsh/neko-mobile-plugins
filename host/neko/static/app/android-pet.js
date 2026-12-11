/** Android 角色适配：复用原渲染器、原聊天和统一触摸入口，只回报可见内容几何。 */
(function (window) {
    'use strict';
    function union(rects) {
        const valid = rects.filter(r => r && [r.left, r.top, r.right, r.bottom].every(Number.isFinite)
            && r.right > r.left && r.bottom > r.top);
        if (!valid.length) return null;
        const left = Math.min(...valid.map(r => r.left)), top = Math.min(...valid.map(r => r.top));
        const right = Math.max(...valid.map(r => r.right)), bottom = Math.max(...valid.map(r => r.bottom));
        return { left, top, right, bottom, width: right - left, height: bottom - top };
    }
    function cropBounds(rects, width, height) {
        const r = union(rects);
        if (!r || !(width > 0 && height > 0)) return null;
        const left = Math.max(0, Math.floor(r.left - 8)), top = Math.max(0, Math.floor(r.top - 8));
        const right = Math.min(width, Math.ceil(r.right + 8)), bottom = Math.min(height, Math.ceil(r.bottom + 8));
        return right > left && bottom > top ? { left, top, right, bottom, width: right - left, height: bottom - top } : null;
    }
    function normalizeLegacyPlacement(bounds, width, height) {
        if (!bounds || ![bounds.left, bounds.top, bounds.width, bounds.height, width, height].every(Number.isFinite)
            || bounds.width <= 0 || bounds.height <= 0 || width <= 0 || height <= 0) return null;
        return { x: Math.max(0, Math.min(1, (bounds.left + bounds.width / 2) / width)),
            y: Math.max(0, Math.min(1, (bounds.top + bounds.height / 2) / height)),
            height: Math.max(120, Math.min(480, 240 * bounds.height / 460)) };
    }
    const api = window.NekoAndroidPet = { cropBounds, normalizeLegacyPlacement };
    if (!window.__NEKO_ANDROID_HOST__ || !window.NekoAndroidHost) return;
    const document = window.document;
    let timer = null, frame = null, activeIdentity = null, placementKey = '', lastReport = '';
    let menu = null, originalMenu = null, voiceButton = null, chatClose = null, chatting = false, chatWasVisible = false, gestureActive = false;
    let activeSurface = '';
    let lastAvatarRect = null;
    let lastCrop = null, forceCrop = true, gestureMoved = false, reporting = false;
    let pendingGestureMove = null;
    const extraGestures = new Map();
    const overriddenStyles = new Map();
    function overrideStyle(element, property, value) {
        if (element.style.getPropertyValue(property) === value && element.style.getPropertyPriority(property) === 'important') return;
        if (!overriddenStyles.has(element)) overriddenStyles.set(element, new Map());
        const saved = overriddenStyles.get(element);
        if (!saved.has(property)) saved.set(property, [element.style.getPropertyValue(property), element.style.getPropertyPriority(property)]);
        element.style.setProperty(property, value, 'important');
    }
    function restoreStyles() {
        for (const [element, properties] of overriddenStyles) {
            for (const [property, [value, priority]] of properties) {
                if (value) element.style.setProperty(property, value, priority);
                else element.style.removeProperty(property);
            }
        }
        overriddenStyles.clear();
    }
    const viewport = () => window.__NEKO_ANDROID_VIEWPORT__;
    const overlay = () => viewport()?.surface === 'overlay';
    function visible(element) {
        if (!element || !element.isConnected) return false;
        const style = window.getComputedStyle(element);
        return style.display !== 'none' && style.visibility !== 'hidden' && Number(style.opacity) > 0
            && element.getBoundingClientRect().width > 0 && element.getBoundingClientRect().height > 0;
    }
    function avatar() {
        for (const element of document.querySelectorAll('.neko-idle-return-button-container')) {
            if (!visible(element)) continue;
            const button = element.querySelector('.neko-idle-return-btn');
            if (!button) continue;
            const art = button.querySelector('.neko-idle-return-art');
            const manager = window[element.id.replace('-return-button-container', '') + 'Manager'];
            return { type: 'cat', identity: element, element: button, manager,
                bounds: () => union([element.getBoundingClientRect(), visible(art) ? art.getBoundingClientRect() : null]),
                locked: () => !!window.NekoEdgePeekController?.shouldBlockReturnBallDrag?.(button, element)
                    || element.getAttribute('data-edge-peek-locked') === 'true'
                    || (window.edgePeekLockEnabled === true && [window.NekoDesktopWindowEdgePeek,window.NekoDesktopWindowTopEdgePerch].some(runner=>runner?.isLocked?.())),
                scale: () => element.getBoundingClientRect().height,
                setScale: value => {
                    const r = element.getBoundingClientRect();
                    element.style.setProperty('width', value * r.width / r.height + 'px', 'important');
                    element.style.setProperty('height', value + 'px', 'important');
                    button.style.width = '100%'; button.style.height = '100%';
                },
                move: (dx, dy) => {
                    const r = element.getBoundingClientRect();
                    element.style.left = r.left + dx + 'px'; element.style.top = r.top + dy + 'px';
                    element.style.transform = 'none';
                },
                tap: () => button.click(),
            };
        }
        const live = window.live2dManager;
        if (live?.currentModel && visible(live.pixi_app?.view) && visible(document.getElementById('live2d-container'))) {
            const model = live.currentModel;
            return { type: 'live2d', identity: model, manager: live, element: live.pixi_app.view,
                bounds: () => union(live.getModelDrawableScreenRects?.({ padding: 0 }) || []) || live.getModelScreenBounds(),
                scale: () => model.scale.x, setScale: value => model.scale.set(value),
                move: (dx, dy) => { model.x += dx; model.y += dy; },
            };
        }
        for (const type of ['vrm', 'mmd']) {
            const manager = window[type + 'Manager'];
            const model = type === 'vrm' ? manager?.currentModel?.scene : manager?.currentModel?.mesh;
            if (!model || !visible(manager.renderer?.domElement) || !visible(document.getElementById(type + '-container'))) continue;
            return { type, identity: model, manager, element: manager.renderer.domElement,
                bounds: () => manager.getModelScreenBounds(), scale: () => model.scale.x,
                setScale: value => { model.scale.setScalar(value); model.updateWorldMatrix(true, true); },
                move: (dx, dy) => {
                    const THREE = window.THREE, canvas = manager.renderer.domElement.getBoundingClientRect();
                    const origin = model.getWorldPosition(new THREE.Vector3());
                    const plane = new THREE.Plane().setFromNormalAndCoplanarPoint(manager.camera.getWorldDirection(new THREE.Vector3()), origin);
                    const projected = origin.clone().project(manager.camera);
                    const ray = new THREE.Raycaster();
                    ray.setFromCamera(new THREE.Vector2(projected.x + 2 * dx / canvas.width, projected.y - 2 * dy / canvas.height), manager.camera);
                    const destination = ray.ray.intersectPlane(plane, new THREE.Vector3());
                    if (!destination) return;
                    if (model.parent) { model.parent.worldToLocal(origin); model.parent.worldToLocal(destination); }
                    model.position.add(destination.sub(origin)); model.updateWorldMatrix(true, true);
                },
            };
        }
        const png = window.pngtuberManager;
        if (png?.image && visible(png.container) && visible(png.image)) {
            return { type: 'pngtuber', identity: png.image, manager: png, element: png.image,
                bounds: () => png.image.getBoundingClientRect(), scale: () => png.getActivePlacement().scale,
                setScale: value => { png.setActiveScale(value); png.applyTransform(); },
                move: (dx, dy) => { const p = png.getActivePlacement(); png.setActiveOffsets(p.offsetX + dx, p.offsetY + dy); png.applyTransform(); },
                tap: event => png.handleClick(event),
            };
        }
        return null;
    }
    function clampAvatar(a) {
        const v = viewport();
        let r = a.bounds();
        if (!r || !v || !(r.width > 0 && r.height > 0)) return;
        const maxHeight = Math.min(480, v.height * 0.8);
        const factor = Math.min(Math.max(120 / r.height, 1), maxHeight / r.height, (v.width - 16) / r.width);
        if (Math.abs(factor - 1) > 0.001) { a.setScale(a.scale() * factor); r = a.bounds(); }
        if (!r) return;
        a.move(Math.min(0, v.width - 8 - r.right) + Math.max(0, 8 - r.left),
            Math.min(0, v.height - 8 - r.bottom) + Math.max(0, 8 - r.top));
    }
    function savePlacement(a) {
        const r = a.bounds(), v = viewport();
        if (!r || !v) return;
        try { window.localStorage.setItem('neko.android.placement.' + v.surface + '.' + a.type,
            JSON.stringify({ x: (r.left + r.width / 2) / v.width, y: (r.top + r.height / 2) / v.height, height: r.height })); } catch (_) {}
    }
    function restorePlacement(a) {
        const v = viewport();
        let saved;
        try { saved = JSON.parse(window.localStorage.getItem('neko.android.placement.' + v.surface + '.' + a.type)); } catch (_) {}
        const migrated = !saved && overlay() ? normalizeLegacyPlacement(v.legacyBounds, v.width, v.height) : null;
        if (migrated) saved = migrated;
        let r = a.bounds();
        if (!r || r.height < 1) return false;
        if (overlay() || saved) {
            const height = Number.isFinite(saved?.height) ? saved.height : 240;
            a.setScale(a.scale() * Math.min(height, 480, v.height * 0.8, (v.width - 16) * r.height / r.width) / r.height);
            r = a.bounds();
            if (!r) return false;
            const x = Number.isFinite(saved?.x) ? saved.x : 0.72;
            const y = Number.isFinite(saved?.y) ? saved.y : 0.52;
            a.move(x * v.width - (r.left + r.width / 2), y * v.height - (r.top + r.height / 2));
        }
        clampAvatar(a);
        if (migrated) savePlacement(a);
        return true;
    }
    const panelSelector = '#neko-android-pet-menu,.neko-android-original-menu,[class$="-popup"],[class*="-popup "],[data-neko-sidepanel-owner]';
    function panels() { return [...new Set([...document.querySelectorAll(panelSelector), ...(originalMenu ? [originalMenu] : [])])].filter(visible); }
    function closeMenu() {
        if (menu) menu.style.display = 'none';
        if (originalMenu) {
            originalMenu.classList.remove('neko-android-original-menu');
            const saved = overriddenStyles.get(originalMenu);
            if (saved) for (const [property, [value, priority]] of saved) {
                if (value) originalMenu.style.setProperty(property, value, priority);
                else originalMenu.style.removeProperty(property);
            }
            overriddenStyles.delete(originalMenu);
            originalMenu = null;
        }
        refresh(true);
    }
    function closePanels() {
        closeMenu();
        for (const p of panels()) { p.style.display = 'none'; p.classList.remove('visible'); }
        if (chatting) window.reactChatWindowHost?.closeWindow?.();
        chatting = false;
        chatWasVisible = false;
        if (chatClose) chatClose.style.display = 'none';
        restoreStyles();
        document.documentElement.classList.remove('neko-android-chat-open');
        document.activeElement?.blur?.();
        refresh(true);
    }
    function voiceControl() {
        return document.getElementById(window.appState?.isRecording ? 'muteButton' : 'micButton');
    }
    function updateVoiceAction() {
        if (!voiceButton) return;
        const control = voiceControl();
        const recording = !!window.appState?.isRecording;
        const starting = !recording && !!(window.isMicStarting || window.appState?.voiceStartPending);
        voiceButton.textContent = recording ? '结束语音' : starting ? '正在开启语音' : control ? '开始语音' : '语音未就绪';
        voiceButton.disabled = !control || !!control.disabled || starting;
    }
    api.openMenu = function () {
        if (!overlay()) return;
        const toolbar = document.getElementById((avatar()?.type || 'live2d') + '-floating-buttons');
        if (toolbar && toolbar.children.length) {
            originalMenu = toolbar;
            toolbar.classList.add('neko-android-original-menu');
            for (const [key, value] of Object.entries({display:'flex',visibility:'visible',opacity:'1','pointer-events':'auto'})) overrideStyle(toolbar, key, value);
            refresh(true);
            return;
        }
        if (!menu) {
            menu = document.createElement('div'); menu.id = 'neko-android-pet-menu';
            menu.setAttribute('role', 'menu');
            const actions = [
                ['语音', () => {
                    // 原按钮负责会话握手、权限与取消；不能只启动采集而跳过原语音会话。
                    updateVoiceAction();
                    const control = voiceControl();
                    if (!voiceButton.disabled && control) control.click();
                }],
                ['返回角色', () => { const a = avatar(); if (a?.type === 'cat') a.tap?.(); }],
                ['聊天', () => {
                    chatting = true; chatWasVisible = false;
                    document.documentElement.classList.add('neko-android-chat-open');
                    window.reactChatWindowHost?.setChatSurfaceMode?.('full');
                    window.reactChatWindowHost?.openWindow?.();
                }],
                ['效果', () => { const m = avatar()?.manager || window.live2dManager; if (m?.createPopup) m.showPopup('settings', m.createPopup('settings')); }],
                ['原版设置', () => window.NekoAndroidHost.openOriginalSettings()],
                ['解锁', () => {
                    const a = avatar();
                    if (a?.manager?.setLocked) a.manager.setLocked(false);
                    else a?.manager?.core?.setLocked?.(false);
                    if (a?.type === 'cat') window.NekoEdgePeekController?.applyLock?.(a.element, false);
                    if (window.edgePeekLockEnabled) {
                        window.edgePeekLockEnabled = false;
                        window.dispatchEvent(new Event('neko-edge-peek-lock-changed'));
                    }
                }],
                ['隐藏', () => window.NekoAndroidHost.hideOverlay()],
                ['停止', () => window.NekoAndroidHost.stopPet()],
                ['收起', () => {}],
            ];
            for (const [label, action] of actions) {
                const button = document.createElement('button'); button.textContent = label;
                if (label === '语音') voiceButton = button;
                button.onclick = () => { closeMenu(); action(); refresh(true); };
                menu.appendChild(button);
            }
            document.body.appendChild(menu);
        }
        // 菜单可跨形态复用，每次打开重新判断恢复入口，保留猫咪的原版回归动作。
        for (const button of menu.children) {
            if (button.textContent === '返回角色') button.hidden = avatar()?.type !== 'cat';
        }
        menu.style.display = 'grid'; refresh(true);
    };
    api.toggleMenu = function () {
        if (originalMenu || menu && visible(menu)) closePanels();
        else api.openMenu();
    };
    api.touchCallbacks = function (canvas, original) {
        const a = avatar();
        if (!a || a.element !== canvas || !overlay()) return null;
        let start = null;
        return {
            enabled: () => overlay() && !panels().some(p => p !== menu && p !== originalMenu) && !chatting && avatar()?.identity === a.identity
                && !a.manager?.isLocked && !a.locked?.() && (['cat', 'pngtuber'].includes(a.type) || original.enabled()),
            canLongPress: () => overlay() && !panels().some(p => p !== menu && p !== originalMenu) && !chatting && avatar()?.identity === a.identity,
            hitTest: event => { const r = a.bounds(); return r && event.clientX >= r.left && event.clientX <= r.right && event.clientY >= r.top && event.clientY <= r.bottom; },
            begin: points => {
                original.cancelMotion?.();
                pendingGestureMove = null;
                gestureActive = true;
                gestureMoved = false;
                (a.manager?.core || a.manager)?._boostInteractiveFPS?.();
                const r = a.bounds();
                start = { r, scale: a.scale(), point: points.length === 2 ? window.NekoModelTouchGestures.midpoint(points) : points[0] };
            },
            move: (points, gesture) => {
                if (!start?.r) return;
                gestureMoved = true;
                const point = points.length === 2 ? { ...gesture.center }
                    : { clientX: points[0].clientX, clientY: points[0].clientY };
                const ratio = points.length === 2 ? gesture.ratio : 1;
                const generation = viewport()?.generation;
                pendingGestureMove = () => {
                    if (!gestureActive || !overlay() || viewport()?.generation !== generation || avatar()?.identity !== a.identity) return;
                    const v = viewport(), r = start.r;
                    const factor = Math.max(120 / r.height, Math.min(ratio, Math.min(480, v.height * 0.8) / r.height, (v.width - 16) / r.width));
                    const scale = start.scale * factor;
                    if (Math.abs(a.scale() - scale) > 0.00001) a.setScale(scale);
                    const current = a.bounds();
                    if (!current) return;
                    // 每帧只应用最后一个触点；保持原缩放锚点和屏幕坐标约定。
                    const x = point.clientX - (start.point.clientX - r.left) * factor;
                    const y = point.clientY - (start.point.clientY - r.top) * factor;
                    a.move(x - current.left, y - current.top);
                    clampAvatar(a);
                    if (a.manager) a.manager._lastInteractionBoostTs = window.performance?.now?.() ?? Date.now();
                    forceCrop = true;
                };
                refresh();
            },
            end: (event, state) => {
                if (state.cancelled) pendingGestureMove = null;
                else flushGestureMove();
                gestureActive = false;
                gestureMoved = false;
                if (!state.cancelled && !state.moved && !state.pinched && event) {
                    // 手机桌面单击直接开关配置，拖动和双指缩放不触发原桌面点击副作用。
                    api.toggleMenu();
                }
                if (!state.cancelled) savePlacement(a);
                refresh(true);
            },
        };
    };
    function installExtraGestures(a) {
        if (!['cat', 'pngtuber'].includes(a.type) || extraGestures.has(a.element)) return;
        const controller = window.NekoModelTouchGestures.install(a.element, {
            enabled: () => false, hitTest: () => false, begin() {}, move() {}, end() {},
        });
        // 原 PNG/猫咪还监听旧 TouchEvent；Android 由统一 PointerEvent 入口独占。
        const stop = event => { if (overlay()) { event.preventDefault(); event.stopImmediatePropagation(); } };
        a.element.addEventListener('touchstart', stop, { capture: true, passive: false });
        extraGestures.set(a.element, { controller, stop });
    }
    function report() {
        if (reporting) return;
        reporting = true;
        try { updateGeometry(); } finally { reporting = false; }
    }
    function flushGestureMove() {
        const move = pendingGestureMove;
        pendingGestureMove = null;
        move?.();
    }
    function updateGeometry() {
        const v = viewport();
        if (!v || !['app', 'overlay'].includes(v.surface)) return;
        updateVoiceAction();
        document.documentElement.classList.toggle('neko-android-overlay', overlay());
        const chatOverlay = document.getElementById('react-chat-window-overlay');
        const chatShell = document.getElementById('react-chat-window-shell');
        if (chatting) {
            if (visible(chatOverlay) && !chatShell?.classList.contains('is-minimized')) chatWasVisible = true;
            else if (chatWasVisible) closePanels();
        }
        const a = avatar();
        if (a) {
            const key = v.surface + ':' + a.type + ':' + v.width + ':' + v.height;
            if (activeIdentity !== a.identity || placementKey !== key) {
                if (restorePlacement(a)) { activeIdentity = a.identity; placementKey = key; forceCrop = true; }
            }
        }
        for (const [element, item] of extraGestures) {
            if (!element.isConnected) { item.controller.dispose(); element.removeEventListener('touchstart', item.stop, true); extraGestures.delete(element); }
        }
        if (a) installExtraGestures(a);
        if (!overlay()) return;
        const modelRect = a?.bounds();
        if (modelRect) lastAvatarRect = modelRect;
        const r = modelRect || lastAvatarRect || {left:v.width / 2,top:v.height / 2,width:0,height:0};
        const rects = modelRect ? [modelRect] : [];
        const availableHeight = Math.min(v.height, v.availableHeight || v.height);
        for (const p of panels()) {
            const width = Math.min(360, v.width - 24);
            overrideStyle(p, 'max-width', width + 'px');
            overrideStyle(p, 'max-height', Math.max(1, availableHeight - 24) + 'px');
            overrideStyle(p, 'box-sizing', 'border-box');
            overrideStyle(p, 'overflow-y', 'auto');
            overrideStyle(p, 'overflow-x', 'hidden');
            overrideStyle(p, 'overscroll-behavior', 'contain');
            if (p === originalMenu) {
                overrideStyle(p, 'flex-direction', 'row');
                overrideStyle(p, 'flex-wrap', 'wrap');
                overrideStyle(p, 'width', 'fit-content');
            }
            const measured = p.getBoundingClientRect();
            overrideStyle(p, 'left', Math.max(12, (v.width - measured.width) / 2) + 'px');
            overrideStyle(p, 'top', Math.max(12, (availableHeight - measured.height) / 2) + 'px');
            overrideStyle(p, 'transform', 'none');
            rects.push(p.getBoundingClientRect());
        }
        if (chatting) {
            if (chatShell) {
                const width = Math.min(360, v.width - 24);
                const height = Math.min(480, availableHeight - 24);
                const left = Math.max(12, (v.width - width) / 2);
                const top = Math.max(12, (availableHeight - height) / 2);
                for (const [key, value] of Object.entries({width,height,left,top,'max-height':availableHeight - 24})) {
                    overrideStyle(chatShell, key, value + 'px');
                }
                if (visible(chatShell)) rects.push(chatShell.getBoundingClientRect());
                if (!chatClose) {
                    chatClose = document.createElement('button'); chatClose.id = 'neko-android-chat-close';
                    chatClose.textContent = '收起'; chatClose.onclick = closePanels;
                    document.body.appendChild(chatClose);
                }
                Object.assign(chatClose.style, {display:'block',left:left + width - 52 + 'px',top:top + 'px'});
                rects.push(chatClose.getBoundingClientRect());
            }
        }
        for (const bubble of document.querySelectorAll('#avatar-reaction-bubble,.neko-idle-thought-bubble')) {
            if (visible(bubble) && bubble.getAttribute('aria-hidden') !== 'true') rects.push(bubble.getBoundingClientRect());
        }
        let crop = cropBounds(rects, v.width, v.height) || {left:0,top:0,right:1,bottom:1,width:1,height:1,empty:true};
        const content = union(rects);
        // 8dp余量用于容纳待机动画；内容仍在框内时保持原生窗口稳定，避免每帧重排和丢失长按。
        if (!forceCrop && !gestureMoved && lastCrop && content && !lastCrop.empty
            && content.left >= lastCrop.left && content.top >= lastCrop.top
            && content.right <= lastCrop.right && content.bottom <= lastCrop.bottom) crop = lastCrop;
        forceCrop = false;
        lastCrop = crop;
        const payload = JSON.stringify(crop);
        if (payload !== lastReport) { lastReport = payload; window.NekoAndroidHost.reportGeometry(v.generation, payload); }
    }
    function refresh(force = false) {
        if (force === true) forceCrop = true;
        const v = viewport();
        if (!v || !['app', 'overlay'].includes(v.surface)) return;
        if (force === true) { report(); schedulePoll(); }
        if (frame !== null) return;
        const generation = v.generation;
        frame = window.requestAnimationFrame(() => {
            frame = null;
            if (viewport()?.generation !== generation || !['app', 'overlay'].includes(viewport()?.surface)) return;
            flushGestureMove();
            report();
            schedulePoll();
        });
    }
    function schedulePoll() {
        if (timer !== null || !['app', 'overlay'].includes(viewport()?.surface)) return;
        timer = setTimeout(() => {
            timer = null;
            if (!['app', 'overlay'].includes(viewport()?.surface)) return;
            // 1px占位窗可能暂停RAF，恢复几何不能等待绘制帧，否则无法扩大为可见窗口。
            if (!gestureActive) report();
            schedulePoll();
        }, gestureActive ? 32 : 120);
    }
    api.refresh = refresh;
    api.closePanels = closePanels;
    function surfaceChanged() {
        if (timer !== null) clearTimeout(timer);
        if (frame !== null) window.cancelAnimationFrame(frame);
        timer = null; frame = null; lastReport = ''; lastCrop = null; forceCrop = true;
        pendingGestureMove = null;
        const surface = viewport()?.surface;
        if (!['app', 'overlay'].includes(surface)) { gestureActive = false; activeSurface = surface; return; }
        if (surface !== activeSurface) { closePanels(); activeIdentity = null; }
        activeSurface = surface;
        report();
        schedulePoll();
    }
    const style = document.createElement('style');
    style.textContent = `
        #neko-android-pet-menu,#neko-android-chat-close {pointer-events:auto;}
        #neko-android-pet-menu {position:fixed;z-index:2147483000;display:none;grid-template-columns:1fr 1fr;gap:4px;padding:8px;width:224px;border-radius:8px;background:linear-gradient(135deg,#eef6ff,#f8fbff,#e8f3ff);box-shadow:0 2px 8px #24324a33;border:1px solid #74d7e7;box-sizing:border-box;overflow:auto;}
        #neko-android-pet-menu button {min-width:48px;min-height:48px;border:1px solid #dbe8f2;border-radius:8px;color:#243f55;background:#fff;font-size:14px;}
        .neko-android-overlay [id$="-floating-buttons"]:not(.neko-android-original-menu),.neko-android-overlay [id$="-lock-icon"] {display:none!important;}
        .neko-android-overlay .neko-android-original-menu {display:flex!important;visibility:visible!important;opacity:1!important;pointer-events:auto!important;z-index:2147483000!important;gap:8px!important;padding:4px!important;box-sizing:border-box;overflow:visible;}
        .neko-android-overlay .neko-android-original-menu button {min-width:48px;min-height:48px;}
        .neko-android-overlay .character-personality-overlay {display:none!important;}
        .neko-android-overlay #live2d-canvas,.neko-android-overlay #vrm-container canvas,.neko-android-overlay #mmd-container canvas,.neko-android-overlay .pngtuber-image {pointer-events:auto!important;}
        .neko-android-overlay:not(.neko-android-chat-open) #react-chat-window-overlay {display:none!important;}
        .neko-android-overlay #react-chat-window-shell {position:fixed!important;transform:none!important;box-sizing:border-box;background:#f8fbff;overflow:hidden;}
        .neko-android-overlay #react-chat-window-root {width:100%!important;height:100%!important;}
        .neko-android-overlay #react-chat-window-backdrop {display:none!important;}
        #neko-android-chat-close {position:fixed;z-index:2147483001;width:48px;height:48px;border:1px solid #dbe8f2;border-radius:8px;background:#fff;color:#248ab5;}
        .neko-android-overlay :is([class$="-popup"],[class*="-popup "],[data-neko-sidepanel-owner]) {position:fixed!important;right:auto!important;bottom:auto!important;margin:0!important;background:#f8fbff!important;overflow:auto!important;box-sizing:border-box;}
        .neko-android-overlay :is([class$="-settings-menu-item"],[class*="-settings-menu-item "],[class$="-toggle-item"],[class*="-toggle-item "]) {min-height:48px;flex-shrink:0;box-sizing:border-box;}
        .neko-android-overlay [class*="-popup"] button,.neko-android-overlay [class*="-popup-item"] {min-height:48px;}
        .neko-android-overlay .neko-idle-thought-bubble {max-width:160px!important;max-height:96px!important;overflow:hidden;}
    `;
    document.head.appendChild(style);
    document.addEventListener('pointerdown', event => {
        if (!overlay() || !panels().length) return;
        // 人物上的第二次点击由抬手统一收起，不能在捕获阶段关闭后又被抬手重新打开。
        const a = avatar(), r = a?.bounds();
        if ((originalMenu || menu && visible(menu)) && event.target === a?.element && r
            && event.clientX >= r.left && event.clientX <= r.right
            && event.clientY >= r.top && event.clientY <= r.bottom) return;
        if (!event.target.closest(panelSelector)) closePanels();
    }, true);
    window.addEventListener('neko:android-viewport', surfaceChanged);
    window.addEventListener('neko-avatar-popup-closed', () => refresh(true));
    window.addEventListener('pagehide', () => {
        if (timer !== null) clearTimeout(timer);
        if (frame !== null) window.cancelAnimationFrame(frame);
        timer = null; frame = null;
        for (const { controller } of extraGestures.values()) controller.dispose();
        extraGestures.clear();
    });
    surfaceChanged();
})(window);
