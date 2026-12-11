/* 手机后端复用原应用启动器页面和视觉样式；桌面入口不加载本文件。 */
(() => {
    const byId = id => document.getElementById(id);
    let state = { available: [], saved: [], recent: [] };
    let selected = null;
    let busy = false;
    const style = document.createElement('style');
    style.textContent = `
      body{padding:12px;font-size:16px;line-height:1.5}[hidden]{display:none!important}
      .header{padding:32px 12px 24px;margin-bottom:14px;border-radius:20px}
      .header h1{font-size:24px}.header p{font-size:14px;letter-spacing:0;color:#6b7280}
      .card{padding:14px;border-radius:20px}.stats-grid{grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}
      .stat-card{padding:10px 6px}.stat-value{font-size:22px}.stat-label{font-size:12px;color:#6b7280}
      .action-bar{flex-direction:row;gap:8px}.btn{min-height:48px;padding:10px 12px;font-size:14px;width:auto;justify-content:center}
      .action-bar>.btn{flex:1}.search-box input{min-height:48px;font-size:16px;padding:12px 12px 12px 38px}
      .app-item{padding:12px;gap:8px;align-items:stretch}.app-name{font-size:16px;flex-wrap:wrap;gap:6px}
      .app-path{font-family:inherit;font-size:12px;line-height:1.5;overflow-wrap:anywhere;word-break:normal;color:#6b7280}
      .app-actions{margin:0;width:100%;justify-content:flex-end;gap:8px}.app-actions .btn{min-width:64px}
      .modal.active{align-items:flex-end;padding:0}.modal-content{width:100%;max-height:calc(100dvh - 40px);overflow-y:auto;padding:20px 16px max(20px,env(safe-area-inset-bottom));border-radius:24px 24px 0 0}
      .modal-close{min-width:48px;min-height:48px}.modal input,.modal textarea{font-size:16px;min-height:48px}
      .phone-picker-search{width:100%;padding:12px;border:1px solid #d8c5ef;border-radius:12px;margin-bottom:12px}
      .phone-app-options{overflow-y:auto;max-height:50dvh;overscroll-behavior:contain}
      .phone-app-option{display:flex;flex-direction:column;align-items:flex-start;text-align:left;gap:3px;width:100%;padding:12px;border:0;border-bottom:1px solid #eee6f5;background:transparent;min-height:64px;font:inherit;color:#374151;cursor:pointer}
      .phone-app-option small{font-size:12px;color:#6b7280;overflow-wrap:anywhere}.phone-app-option:focus-visible{outline:2px solid #a855f7;outline-offset:-2px}
      .phone-target{font-size:13px;overflow-wrap:anywhere;margin-top:8px;color:#6b7280}
      .phone-empty{padding:20px 8px;color:#6b7280}.status-bar{font-size:14px;overflow-wrap:anywhere}
      .recent-item{border-radius:12px;min-height:48px;font:inherit}.recent-time{font-size:12px}
      .phone-component{font-size:12px;color:#6b7280;overflow-wrap:anywhere}.phone-component summary{min-height:32px;cursor:pointer}
    `;
    document.head.append(style);
    document.querySelector('.header p').textContent = '添加手机上常用的应用，让猫娘按名称或别名帮你打开。';
    byId('addAppBtn').textContent = '✨ 添加';
    byId('refreshBtn').textContent = '🔄 刷新';
    byId('exportBtn').hidden = true;
    byId('tutorialBtn').textContent = '📚 教程';
    byId('searchInput').placeholder = '搜索应用名称或别名…';
    byId('statAutostart').parentElement.hidden = true;
    byId('statMissing').nextElementSibling.textContent = '不可用';
    byId('appName').maxLength = 80;
    byId('appAliases').maxLength = 500;
    byId('appDesc').maxLength = 500;
    byId('appAutostart').closest('.form-group').hidden = true;
    const pathGroup = byId('appPath').closest('.form-group');
    pathGroup.replaceChildren();
    const choose = node('button', '选择手机应用', 'btn btn-secondary');
    choose.type = 'button';
    const targetText = node('div', '尚未选择应用', 'phone-target');
    pathGroup.append(choose, targetText);
    const picker = node('div', '', 'modal');
    picker.id = 'phoneAppPicker';
    picker.setAttribute('role', 'dialog');
    picker.setAttribute('aria-label', '选择手机应用');
    picker.setAttribute('aria-modal', 'true');
    const panel = node('div', '', 'modal-content');
    const header = node('div', '', 'modal-header');
    const close = node('button', '×', 'modal-close');
    close.setAttribute('aria-label', '关闭应用选择');
    header.append(node('h3', '选择手机应用'), close);
    const search = node('input', '', 'phone-picker-search');
    search.placeholder = '搜索应用名称或包名';
    search.setAttribute('aria-label', search.placeholder);
    const options = node('div', '', 'phone-app-options');
    panel.append(header, search, options);
    picker.append(panel);
    document.body.append(picker);

    function node(tag, value = '', className = '') {
        const el = document.createElement(tag);
        el.textContent = value;
        if (className) el.className = className;
        return el;
    }

    // 替换原页的桌面动作，继续使用同一 CSRF/run/export 实现。
    async function action(work) {
        if (busy) return;
        busy = true;
        document.querySelectorAll('button').forEach(button => { button.disabled = true; });
        try { await work(); }
        catch (error) { showMessage(error.message || '操作失败，请查看任务记录', 'error'); }
        finally {
            busy = false;
            document.querySelectorAll('button').forEach(button => { button.disabled = false; });
        }
    }

    function renderSaved() {
        const query = byId('searchInput').value.trim().toLocaleLowerCase();
        const rows = state.saved.filter(app => [app.label, app.packageName, ...(app.aliases || [])].some(value => value.toLocaleLowerCase().includes(query)));
        byId('appList').replaceChildren();
        if (!rows.length) byId('appList').append(node('p', query ? '没有匹配的应用' : '暂无应用，点击「添加应用」开始录入', 'phone-empty'));
        for (const app of rows) {
            const row = node('article', '', 'app-item');
            row.dataset.id = app.id;
            const info = node('div', '', 'app-info');
            const title = node('div', app.label, 'app-name');
            title.append(node('span', state.available.some(target => target.componentName === app.componentName) ? '可用' : '不可用', 'tag tag-other'));
            info.append(title, node('div', app.packageName, 'app-path'));
            if (app.aliases?.length) info.append(node('div', '别名：' + app.aliases.join('、'), 'app-aliases'));
            if (app.description) info.append(node('div', app.description, 'app-desc'));
            const detail = node('details', '', 'phone-component');
            detail.append(node('summary', '启动入口详情'), node('p', app.componentName));
            info.append(detail);
            const actions = node('div', '', 'app-actions');
            const launch = node('button', '启动', 'btn btn-success');
            launch.onclick = () => action(async () => {
                const result = await callPlugin('launch_app', { app_id: app.id, request_id: crypto.randomUUID() });
                showMessage(result.message, result.status === 'accepted' ? 'success' : 'warning');
            });
            const edit = node('button', '编辑', 'btn btn-secondary');
            edit.onclick = () => openPhoneModal(app);
            const remove = node('button', '删除', 'btn btn-secondary');
            remove.onclick = () => {
                if (!confirm('从启动器移除「' + app.label + '」？不会卸载应用。')) return;
                void action(async () => { await callPlugin('remove_app', { app_id: app.id }); await refresh(); });
            };
            actions.append(launch, edit, remove);
            row.append(info, actions);
            byId('appList').append(row);
        }
    }

    async function refresh() {
        state = await callPlugin('list_apps');
        if (![state.available, state.saved, state.recent].every(Array.isArray)) throw Error('应用列表格式无效，请查看任务记录');
        byId('statTotal').textContent = state.saved.length;
        const available = state.saved.filter(app => state.available.some(target => target.componentName === app.componentName)).length;
        byId('statAvailable').textContent = available;
        byId('statMissing').textContent = state.saved.length - available;
        renderSaved();
        byId('recentSection').style.display = state.recent.length ? 'block' : 'none';
        byId('recentList').replaceChildren();
        for (const request of state.recent.slice(0, 5)) {
            const recent = node('div', '', 'recent-item');
            recent.append(node('span', request.message, 'recent-name'), node('span', new Date(request.at * 1000).toLocaleString(), 'recent-time'));
            byId('recentList').append(recent);
        }
        showMessage('✨ 已加载 ' + state.saved.length + ' 个应用', 'success');
    }

    function openPhoneModal(app = null) {
        selected = app;
        editingAppId = app?.id || null;
        byId('modalTitle').textContent = app ? '编辑应用' : '添加应用';
        byId('appName').value = app?.label || '';
        byId('appAliases').value = (app?.aliases || []).join('，');
        byId('appDesc').value = app?.description || '';
        choose.disabled = Boolean(app);
        targetText.textContent = app ? app.label + ' · ' + app.packageName : '尚未选择应用';
        byId('appModal').classList.add('active');
    }

    function renderOptions() {
        const query = search.value.trim().toLocaleLowerCase();
        options.replaceChildren();
        for (const target of state.available.filter(app => (app.label + ' ' + app.packageName).toLocaleLowerCase().includes(query))) {
            const option = node('button', '', 'phone-app-option');
            option.append(node('strong', target.label), node('small', target.packageName));
            option.onclick = () => {
                selected = target;
                byId('appName').value = target.label;
                targetText.textContent = target.label + ' · ' + target.packageName;
                picker.classList.remove('active');
                choose.focus();
            };
            options.append(option);
        }
        if (!options.children.length) options.append(node('p', '没有匹配的应用', 'phone-empty'));
    }

    choose.onclick = () => { search.value = ''; renderOptions(); picker.classList.add('active'); search.focus(); };
    close.onclick = () => { picker.classList.remove('active'); choose.focus(); };
    picker.onclick = event => { if (event.target === picker) close.click(); };
    search.oninput = renderOptions;
    byId('appName').addEventListener('keydown', event => { if (event.key === 'Enter') byId('saveAppBtn').click(); });
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && picker.classList.contains('active')) { close.click(); event.stopImmediatePropagation(); }
    }, true);
    // 捕获阶段接管桌面事件，防止同一触控同时调用两个平台后端。
    const bind = (id, handler) => byId(id).addEventListener('click', event => {
        event.preventDefault(); event.stopImmediatePropagation(); handler();
    }, true);
    bind('addAppBtn', () => openPhoneModal());
    bind('refreshBtn', () => action(refresh));
    bind('saveAppBtn', () => action(async () => {
        if (!selected) throw Error('请先选择手机应用');
        if (!byId('appName').value.trim()) throw Error('请输入应用名称');
        await callPlugin('register_app', {
            component_name: selected.componentName, name: byId('appName').value.trim(),
            aliases: byId('appAliases').value.split(/[,，]/).map(value => value.trim()).filter(Boolean),
            description: byId('appDesc').value.trim(),
        });
        closeModal();
        await refresh();
    }));
    byId('searchInput').addEventListener('input', event => { event.stopImmediatePropagation(); renderSaved(); }, true);
    byId('tutorialModal').querySelector('.tutorial-content').replaceChildren(
        node('p', '点击添加应用，从手机应用列表选择目标，保存名称和别名。之后可以在这里启动，或让猫娘按名称打开。'),
        node('p', '插件管理中的自动启动表示下次 N.E.K.O. 启动时运行插件，不会自动打开已保存的应用。'),
        node('p', '系统接受请求不代表已确认出现目标界面；后台受限时请回到 N.E.K.O. 前台。未知结果不会自动重复执行。'),
    );
    void action(refresh);
})();
