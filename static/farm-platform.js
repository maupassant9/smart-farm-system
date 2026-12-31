(function () {
  'use strict';

  const catalog = window.FARM_I18N && typeof window.FARM_I18N === 'object' ? window.FARM_I18N : {};
  const locale = window.FARM_LOCALE || 'zh-CN';

  function t(key, values) {
    let node = catalog;
    for (const part of String(key).split('.')) {
      if (!node || typeof node !== 'object' || !(part in node)) return key;
      node = node[part];
    }
    if (typeof node !== 'string') return key;
    if (!values) return node;
    return node.replace(/\{(\w+)\}/g, function (match, name) {
      return Object.prototype.hasOwnProperty.call(values, name) ? String(values[name]) : match;
    });
  }

  const sidebar = document.getElementById('sidebar');
  const menuToggle = document.getElementById('menuToggle');
  const sidebarScrim = document.getElementById('sidebarScrim');
  const sidebarClose = document.getElementById('sidebarClose');

  function setNavigation(open) {
    if (!sidebar || !menuToggle) return;
    document.body.classList.toggle('nav-open', open);
    menuToggle.setAttribute('aria-expanded', String(open));
    menuToggle.setAttribute('aria-label', t(open ? 'shell.close_nav' : 'shell.open_nav'));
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
      dateNode.textContent = new Intl.DateTimeFormat(locale, {
        month: 'long', day: 'numeric', weekday: 'short'
      }).format(new Date());
    } catch (error) {
      dateNode.textContent = new Date().toLocaleDateString(locale);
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
      healthLabel.textContent = t('shell.health_online');
    }).catch(function () {
      healthChip.classList.add('is-down');
      healthLabel.textContent = t('shell.health_down');
      healthChip.title = t('shell.health_down_title');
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
    close.setAttribute('aria-label', t('shell.toast_close'));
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
    t: t,
    locale: locale,
    closeNavigation: function () { setNavigation(false); }
  });
})();
