(function () {
  'use strict';

  const sidebar = document.getElementById('sidebar');
  const menuToggle = document.getElementById('menuToggle');
  const sidebarScrim = document.getElementById('sidebarScrim');
  const sidebarClose = document.getElementById('sidebarClose');

  function setNavigation(open) {
    if (!sidebar || !menuToggle) return;
    document.body.classList.toggle('nav-open', open);
    menuToggle.setAttribute('aria-expanded', String(open));
    menuToggle.setAttribute('aria-label', open ? '关闭导航' : '打开导航');
  }

  if (menuToggle) {
    menuToggle.addEventListener('click', function () {
      setNavigation(!document.body.classList.contains('nav-open'));
    });
  }
  if (sidebarScrim) {
    sidebarScrim.addEventListener('click', function () { setNavigation(false); });
  }
  if (sidebarClose) {
    sidebarClose.addEventListener('click', function () {
      setNavigation(false);
      if (menuToggle) menuToggle.focus();
    });
  }
  if (sidebar) {
    sidebar.querySelectorAll('a').forEach(function (link) {
      link.addEventListener('click', function () {
        if (window.matchMedia('(max-width: 1024px)').matches) setNavigation(false);
      });
    });
  }
  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape' && document.body.classList.contains('nav-open')) {
      setNavigation(false);
      if (menuToggle) menuToggle.focus();
    }
  });
  window.addEventListener('resize', function () {
    if (window.innerWidth > 1024) setNavigation(false);
  });

  const dateNode = document.getElementById('topbarDate');
  if (dateNode) {
    try {
      dateNode.textContent = new Intl.DateTimeFormat('zh-CN', {
        month: 'long', day: 'numeric', weekday: 'short'
      }).format(new Date());
    } catch (error) {
      dateNode.textContent = new Date().toLocaleDateString('zh-CN');
    }
  }

  const healthChip = document.getElementById('healthChip');
  const healthLabel = document.getElementById('healthLabel');
  if (healthChip && healthLabel) {
    const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    const timer = controller ? window.setTimeout(function () { controller.abort(); }, 6000) : null;
    fetch(healthChip.dataset.healthUrl || '/health', {
      credentials: 'same-origin',
      headers: { 'Accept': 'application/json' },
      signal: controller ? controller.signal : undefined
    }).then(function (response) {
      if (!response.ok) throw new Error('HTTP ' + response.status);
      return response.json();
    }).then(function (data) {
      if (!data || data.status !== 'ok') throw new Error('health check failed');
      healthLabel.textContent = '服务在线';
    }).catch(function () {
      healthChip.classList.add('is-down');
      healthLabel.textContent = '服务连接异常';
      healthChip.title = '暂时无法连接服务，请稍后重试';
    }).finally(function () {
      if (timer) window.clearTimeout(timer);
    });
  }

  const toastRegion = document.getElementById('toastRegion');
  const toastIcons = { success: '#i-check', error: '#i-alert', warning: '#i-alert', info: '#i-info' };

  function toast(message, tone, options) {
    if (!toastRegion) return;
    const settings = options || {};
    const kind = tone && toastIcons[tone] ? tone : 'info';
    const item = document.createElement('div');
    item.className = 'toast toast-' + kind;

    const icon = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    icon.setAttribute('class', 'icon');
    icon.setAttribute('aria-hidden', 'true');
    const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    use.setAttribute('href', toastIcons[kind]);
    icon.appendChild(use);

    const copy = document.createElement('div');
    copy.className = 'toast-copy';
    copy.textContent = String(message || '');

    const close = document.createElement('button');
    close.type = 'button';
    close.className = 'toast-close';
    close.setAttribute('aria-label', '关闭消息');
    const closeIcon = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    closeIcon.setAttribute('class', 'icon');
    closeIcon.setAttribute('aria-hidden', 'true');
    const closeUse = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    closeUse.setAttribute('href', '#i-close');
    closeIcon.appendChild(closeUse);
    close.appendChild(closeIcon);

    let removeTimer = null;
    function remove() {
      if (!item.isConnected) return;
      if (removeTimer) window.clearTimeout(removeTimer);
      item.classList.add('is-leaving');
      window.setTimeout(function () { item.remove(); }, 210);
    }
    close.addEventListener('click', remove);

    item.append(icon, copy, close);
    toastRegion.appendChild(item);
    removeTimer = window.setTimeout(remove, settings.duration || (kind === 'error' ? 7200 : 5000));
    return item;
  }

  window.FarmUI = Object.freeze({
    toast: toast,
    closeNavigation: function () { setNavigation(false); }
  });
})();
