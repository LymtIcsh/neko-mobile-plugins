/** Android 静态插件页面共用视口；不替换插件事件、表单或业务请求。 */
(function () {
    'use strict';
    const root = document.documentElement;
    root.classList.add('neko-mobile-plugin');
    if (!document.querySelector('meta[name="viewport"]')) {
        const viewport = document.createElement('meta');
        viewport.name = 'viewport'; viewport.content = 'width=device-width,initial-scale=1';
        document.head.appendChild(viewport);
    }
    function resize() {
        const v = window.visualViewport;
        for (const [name, value] of Object.entries({ left:v?.offsetLeft || 0, top:v?.offsetTop || 0,
            width:v?.width || innerWidth, height:v?.height || innerHeight })) {
            root.style.setProperty('--neko-visible-' + name, value + 'px');
        }
    }
    const style = document.createElement('style');
    style.textContent = `
      html.neko-mobile-plugin { min-width:0!important; overflow-wrap:anywhere; }
      .neko-mobile-plugin body { min-width:0!important; max-width:100%; margin:0; }
      .neko-mobile-plugin *, .neko-mobile-plugin *::before, .neko-mobile-plugin *::after { box-sizing:border-box; }
      .neko-mobile-plugin :is(main,.container,.main-content,.page,.panel,.card,.content) { min-width:0!important; max-width:100%; }
      .neko-mobile-plugin :is(button,[role=button],input:not([type=checkbox]):not([type=radio]),select) { min-height:44px; max-width:100%; }
      .neko-mobile-plugin :is(input,select,textarea) { min-width:0; font-size:max(16px,1em); }
      .neko-mobile-plugin :is(button,a,label,p,pre,code) { overflow-wrap:anywhere; }
      .neko-mobile-plugin :is(img,video,canvas,iframe,textarea) { max-width:100%; }
      .neko-mobile-plugin :is(.actions,.button-group,.form-row,.toolbar,.modal-footer,.dialog-footer) { flex-wrap:wrap; }
      .neko-mobile-plugin :is(.modal-overlay,.modal-backdrop,.dialog-overlay) { position:fixed!important; inset:auto!important;
        left:var(--neko-visible-left)!important; top:var(--neko-visible-top)!important;
        width:var(--neko-visible-width)!important; height:var(--neko-visible-height)!important;
        padding:12px!important; align-items:center!important; justify-content:center!important; }
      .neko-mobile-plugin :is(dialog,.modal-content,.dialog-content,.neko-modal) { min-width:0!important;
        width:min(560px,calc(var(--neko-visible-width) - 24px))!important;
        max-width:calc(var(--neko-visible-width) - 24px)!important;
        max-height:calc(var(--neko-visible-height) - 24px)!important; overflow:auto; }
      .neko-mobile-plugin :is(.table-container,.table-wrap,.table-wrapper) { min-width:0; max-width:100%; overflow-x:auto; }
      @media(max-width:680px) {
        .neko-mobile-plugin :is(.grid,.stats-grid,.music-grid,.page-one-layout,.form-grid,.two-column,.settings-grid) { grid-template-columns:minmax(0,1fr)!important; }
        .neko-mobile-plugin .sidebar { max-width:100%; }
      }
    `;
    document.head.appendChild(style);
    resize();
    window.addEventListener('resize', resize);
    window.visualViewport?.addEventListener('resize', resize);
    window.visualViewport?.addEventListener('scroll', resize);
})();
