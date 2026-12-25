'use strict';
const $ = (s) => document.querySelector(s);
const e = (x) =>
  String(x ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  );
const ic = (k, s = 17) =>
  k
    ? `<svg aria-hidden="true" class="${k === 'loader-circle' ? 'spin' : ''}" width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${icons[k] || ''}</svg>`
    : '';
const btn = (op, label, icon = '', cls = '', key = '', other = '') =>
  `<button data-action="${op}" data-key="${e(key)}" class="${cls}" ${other}>${ic(icon, 16)}${label}</button>`;
const ib = (op, title, icon, key) =>
  btn(op, '', icon, 'icon', key, `title="${e(title)}" aria-label="${e(title)}"`);
const search = (id, placeholder, value = '', cl = 'grow') =>
  `<div class="search ${cl}">${ic('search')}<input id="${id}" autocomplete="off" spellcheck="false" aria-label="${e(placeholder)}" placeholder="${e(placeholder)}" value="${e(value)}"></div>`;
const opt = (k, v, sel) => `<option value="${e(k)}" ${k === sel ? 'selected' : ''}>${e(v)}</option>`;
const toggle = (id, label, value, attr = '') =>
  `<label><input type="checkbox" class="switch" id="${id}" ${value ? 'checked' : ''} ${attr}>${e(label)}</label>`;
const tabs = (op, choices, active) =>
  `<div class="tabs">${choices.map(([k, v]) => btn(op, v, '', k === active ? 'active' : '', k)).join('')}</div>`;
const field = (label, body) => `<div class="field"><span>${label}</span>${body}</div>`;
const empty = (symbol, title, body = '', action = '') =>
  `<div class="empty">${ic(symbol, 36)}<h2>${e(title)}</h2><p>${e(body)}</p>${action}</div>`;
const size = (n) =>
  n >= 1073741824
    ? (n / 1073741824).toFixed(1) + ' GB'
    : n >= 1048576
      ? (n / 1048576).toFixed(1) + ' MB'
      : n >= 1024
        ? (n / 1024).toFixed(1) + ' KB'
        : (n || 0) + ' B';
const clock = (t) => new Date(t * 1000).toLocaleTimeString('zh-CN', { hour12: false });
let env = {},
  devices = [],
  models = [],
  images = offlineCatalog.slice(),
  page = 'devices',
  requestId = 0,
  toastTimer,
  loading = false,
  downloading = false;
let deviceQuery = '',
  imageQuery = '',
  imageTab = 'all',
  abiTab = 'arm',
  filterDevice = 'all';
let rows = new Map(),
  focusId = '',
  current = null,
  tab = 'response',
  contentTab = 'pretty',
  query = '',
  protocol = '',
  origin = '',
  pausedRows = null,
  source = 'proxy',
  selected = '',
  busy = {},
  history = [],
  pending = new Map();
let opCallback = null,
  scanRunning = false;
let engineTab = 'qemu';
const engineNames = { qemu: '独立 QEMU', google: 'Android Emulator' };
const libraryFilters = new Map();
function selectLibrary(engine) {
  if (engine === engineTab) return;
  libraryFilters.set(engineTab, [imageQuery, imageTab, abiTab]);
  engineTab = engine;
  [imageQuery, imageTab, abiTab] = libraryFilters.get(engine) || ['', 'all', 'arm'];
}
const localFor = (engine) => (engine === 'google' ? env.googleImages : env.images) || [];
const ready = () =>
  env.missing?.length === 0 &&
  ((env.sdk?.qemu && localFor('qemu').length > 0) || (env.sdk?.emulator && localFor('google').length > 0));
function forEngine(engine) {
  if (engine !== 'google') return images;
  const local = new Set(localFor('google'));
  return images
    .filter(
      (x) =>
        x.api >= 30 &&
        x.abi === 'arm64-v8a' &&
        /^(default|google_apis(_playstore)?(_ps16k)?)$/.test(x.flavor) &&
        /^system-images;android-\d+(\.\d+|-ext\d+)?;/.test(x.key),
    )
    .map((x) => ({ ...x, installed: local.has(x.key), compatible: true, archive: '' }))
    .sort(
      (a, b) =>
        Number(b.installed) - Number(a.installed) || b.api - a.api || a.source.localeCompare(b.source),
    );
}

const dev = (k) => devices.find((d) => d.name === k);
const rpc = (action, p = {}) =>
  new Promise((resolve, reject) => {
    const id = ++requestId;
    const timer = setTimeout(
      () => {
        if (pending.delete(id)) reject(Error('等待超时 · ' + action));
      },
      action === 'catalog'
        ? 12000
        : ['scan', 'state', 'show', 'profiles', 'terms'].includes(action)
          ? 20000
          : 2100000,
    );
    pending.set(id, { resolve, reject, timer });
    window.webkit.messageHandlers.desktop.postMessage({ id, action, p });
  });
function toast(s, bad = false) {
  if ($('#modal').open && bad) {
    $('#modalError').textContent = s;
    return;
  }
  const box = $('#toast');
  box.textContent = s;
  box.className = 'show' + (bad ? ' error' : '');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (box.className = ''), bad ? 6800 : 3100);
}
function log(s) {
  history.push(`${new Date().toLocaleTimeString()}   ${s}`);
  if (history.length > 300) history.shift();
  if ($('#lines')) $('#lines').textContent = history.slice().reverse().join('\n');
}
window.receive = (m) => {
  if (m.id) {
    const promise = pending.get(m.id);
    pending.delete(m.id);
    clearTimeout(promise?.timer);
    if (promise) m.error ? promise.reject(Error(m.error)) : promise.resolve(m.value);
    return;
  }
  const d = m.data;
  if (m.event === 'rows') {
    for (const k of d.remove) {
      rows.delete(k);
      openRequests.delete(k);
    }
    if (d.remove.length && branchState.size > 5000) branchState.clear();
    for (const row of d.items) rows.set(row.id, row);
    if (page === 'capture' && !pausedRows) {
      renderRows();
      if (focusId && d.items.some((r) => r.id === focusId)) details(focusId, false);
    }
  } else if (m.event === 'progress') {
    $('#progress').innerHTML = d
      ? `<div class="banner"><div class="row"><b>${e(d.phase)}</b><span class="grow clip">${e(d.label)}</span><small>${d.total > 1 ? size(d.done) + ' / ' + size(d.total) : ''}</small>${ib('cancelDownload', '暂停下载', 'pause')}</div><div class="bar"><b style="width:${d.total ? (100 * d.done) / d.total : 5}%"></b></div></div>`
      : '';
  } else if (m.event === 'proxy' || m.event === 'raw') {
    env[m.event] = d;
    nav();
    if (page === 'capture') capture();
  } else if (m.event === 'log') log(d);
  else if (m.event === 'notice') toast(d, true);
};
window.addEventListener('unhandledrejection', (a) => toast(a.reason?.message || String(a.reason), true));
function modal(title, body, button, cb, wide = false, extra = '') {
  const el = $('#modal');
  opCallback = cb;
  el.className = wide ? 'wide' : '';
  el.innerHTML = `<div class="row between"><h2>${e(title)}</h2>${ib('dismiss', '关闭', 'x')}</div><section>${body}</section><div id="modalError"></div>${button ? `<div class="actions">${extra}${btn('dismiss', '取消', '', 'ghost')}${btn('submit', button, '', 'primary')}</div>` : ''}`;
  if (!el.open) el.showModal();
}
function closeModal() {
  $('#modal').close();
  opCallback = null;
}
function nav() {
  if (!env.proxy) return;
  const link = (k, v, i, count = '') =>
    btn(
      'go',
      v + (count !== '' ? `<span class="count">${count}</span>` : ''),
      i,
      'navbtn ' + (page === k ? 'active' : ''),
      k,
    );
  $('#nav').innerHTML =
    `<div class="navlabel">工作空间</div>${link('devices', '虚拟设备', 'tablet-smartphone', devices.length)}${link('images', '镜像仓库', 'layers', images.length)}${link('capture', '网络抓包', 'activity', env.proxy.active || env.raw.active ? '●' : '')}<div style="height:28px"></div><div class="navlabel">管理</div>${link('logs', '运行日志', 'square-terminal')}${link('settings', '偏好设置', 'sliders-horizontal')}`;
  $('#health').innerHTML =
    `<div class="row"><i class="signal ${ready() ? 'on' : 'warn'}"></i><b>${ready() ? '环境已就绪' : '需要安装组件'}</b><span class="grow"></span>${ic('chevron-right', 14)}</div><div class="gap"></div><small>本地可用空间　${size(env.free)}</small>`;
  $('#bottom').innerHTML =
    `<div class="row" style="padding:0 9px">${ic('box', 15)}<small>Apple Silicon</small><span class="version">v0.4.0</span></div>`;
}
$('#health').onclick = () => go('settings');
function header(title, actions, hint = '') {
  return `<header><h1>${title}</h1><span class="hint">${hint}</span><div class="grow"></div>${actions}</header>`;
}
function go(target) {
  if (page === 'capture') saveRequest();
  page = target;
  nav();
  ({ devices: home, images: market, capture, logs, settings })[page]();
}
async function scan() {
  if (scanRunning) return;
  scanRunning = true;
  try {
    const data = await rpc('scan');
    if (JSON.stringify(devices) !== JSON.stringify(data)) {
      devices = data;
      nav();
      if (page === 'devices') cards();
      if (page === 'capture') capture();
    }
  } finally {
    scanRunning = false;
  }
}
async function sync() {
  env = await rpc('state');
  devices = env.devices;
  refreshImageFlags();
  nav();
  if (page === 'devices') cards();
}
async function install(keys, next, engine = 'qemu') {
  if (engine === 'google' && !env.sdk.emulator && !keys.includes('emulator')) keys = ['emulator', ...keys];
  keys = [...new Set([...env.missing, ...keys])];
  if (downloading) throw Error('另一个下载正在进行');
  downloading = true;
  const perform = async (accept) => {
    try {
      await rpc('install', { keys, accept, engine });
      await sync();
      await loadImages(false, true);
      if (ready() && !models.length) models = await rpc('profiles');
      if (page === 'settings') settings();
      if (page === 'devices') home();
      const zip = engine === 'qemu' && images.find((x) => keys.includes(x.key) && !x.compatible && x.archive);
      if (zip) {
        toast('已保存官方 ZIP，当前引擎尚未适配该镜像');
      } else toast('本地组件已就绪');
      if (page === 'images') imageRows();
      if (next) {
        downloading = false;
        await next();
      }
    } catch (err) {
      await sync();
      if (page === 'settings') settings();
      throw err;
    } finally {
      downloading = false;
    }
  };
  let terms;
  try {
    terms = await rpc('terms', { keys });
  } catch (err) {
    downloading = false;
    throw err;
  }
  if (Object.keys(terms).length) {
    downloading = false;
    modal(
      '确认安装许可',
      `<p>官方组件将安装到 PacketEmu 的独立目录。请阅读并同意相关许可后继续。</p><pre class="mt" style="max-height:310px">${e(Object.values(terms).join('\n\n'))}</pre>`,
      '同意并安装',
      async () => {
        closeModal();
        downloading = true;
        await perform(true);
      },
      true,
    );
  } else await perform(false);
}
async function repair() {
  const keys = { qemu: [], google: [] };
  for (const d of devices) {
    const engine = d.engine || 'qemu';
    if (!localFor(engine).includes(d.key)) keys[engine].push(d.key);
    if (engine === 'google' && !env.sdk.emulator) keys.google.push('emulator');
  }
  if (!env.sdk.qemu && devices.some((d) => d.engine !== 'google'))
    throw Error('内置 QEMU 缺失，请重新解压完整应用');
  if (!devices.length && !localFor('qemu').length && !localFor('google').length)
    keys.qemu.push(env.supported[0]);
  if (
    !env.sdk.emulator &&
    localFor('google').length &&
    (!localFor('qemu').length || localFor('google').some((k) => !localFor('qemu').includes(k)))
  )
    keys.google.push('emulator');
  if (keys.qemu.length)
    return install(keys.qemu, keys.google.length ? () => install(keys.google, null, 'google') : null);
  if (keys.google.length) return install(keys.google, null, 'google');
  if (env.missing.length) return install(env.missing);
  await sync();
  toast('所需组件均已就绪');
}
function home() {
  $('#page').innerHTML =
    header(
      '虚拟设备',
      ib('refresh', '刷新设备', 'refresh-cw') + btn('new', '新建设备', 'plus', 'primary'),
      '<span id="running"></span>',
    ) +
    `<div class="row">${search('qdevice', '搜索设备名称、Android 版本或机型', deviceQuery)}${tabs(
      'deviceFilter',
      [
        ['all', '全部'],
        ['on', '运行中'],
        ['off', '已停止'],
      ],
      filterDevice,
    )}</div>
 <div class="scroll" id="deviceList"></div>`;
  $('#qdevice').oninput = (a) => {
    deviceQuery = a.target.value;
    cards();
  };
  cards();
}
function cards() {
  if (!$('#deviceList')) return;
  const shown = devices.filter(
    (d) =>
      [
        d.name,
        d.model,
        d.version,
        'Android ' + d.version,
        'API ' + d.api,
        d.abi,
        engineNames[d.engine],
        d.engine,
      ]
        .join(' ')
        .toLowerCase()
        .includes(deviceQuery.trim().toLowerCase()) &&
      (filterDevice === 'all' || !!d.serial === (filterDevice === 'on')),
  );
  $('#running').textContent = devices.filter((x) => x.serial).length + ' 台运行中';
  const list = $('#deviceList');
  if (!devices.length) {
    list.innerHTML = `<div class="panel">${empty('tablet-smartphone', ready() ? '创建第一台 Android 设备' : '正在准备 Android 环境', ready() ? '选择系统镜像和机型。可用同一镜像创建多台独立设备。' : '内置独立 QEMU，首次使用自动下载 ADB 和 Google 系统镜像。网络抓包可单独使用。', ready() ? btn('new', '新建设备', 'plus', 'primary') : btn('repair', '安装缺失组件', 'download', 'primary'))}</div>`;
    return;
  }
  if (!shown.length) {
    list.innerHTML = empty('search', '没有符合条件的设备', '试试其他机型、版本或状态');
    return;
  }
  list.innerHTML =
    '<div class="grid">' +
    shown
      .map((d) => {
        const n = d.name,
          on = !!d.serial,
          b = busy[n],
          legacy = d.api === 23;
        const model =
          models.find((m) => m.id === d.model)?.name ||
          d.model.replaceAll('_', ' ').replace(/^pixel/, 'Pixel');
        const fact = (k, v) => `<div class="fact"><small>${k}</small><b>${e(v)}</b></div>`;
        return `<div class="device panel ${d.engine === 'google' ? 'official' : ''} ${legacy ? 'legacy' : ''}">
   <div class="hero"><div class="phone"></div><span class="tag ${on ? 'good' : ''}"><i class="signal ${on ? 'on' : ''}"></i>${e(b || (on ? '运行中' : '已停止'))}</span><span class="engineBadge">${engineNames[d.engine] || engineNames.qemu}</span>
   <div class="name clip" title="${e(n)}">${e(n)}</div><div class="sub">${e(model)} · Android ${e(d.version)}</div></div>
   <div class="pad"><div class="facts">${fact('系统版本', 'API ' + d.api)}${fact('处理器', d.abi === 'arm64-v8a' ? 'ARM64 · HVF' : 'ARMv7 · 32 位')}${fact('分辨率', d.width + ' × ' + d.height)}</div>
   <div class="sep"></div><div class="row between">${toggle('auto_' + n, '启动时自动抓包', d.auto, `data-auto="${e(n)}"`)}
   <small class="${d.ca ? 'mint' : ''}">${ic(d.ca ? 'shield-check' : 'file-key', 14)} ${d.ca ? '已装调试 CA' : '未配置证书'}</small></div>
   <div class="actionbar">${btn(on ? 'screen' : 'boot', b ? e(b) : on ? '设备窗口' : '启动设备', b ? 'loader-circle' : on ? 'monitor' : 'play', 'primary grow', n, b ? 'disabled' : '')}
   ${btn(on ? 'connect' : 'clone', on ? (d.routed ? '查看抓包' : '接入抓包') : '再开一台', on ? 'activity' : 'copy', '', n, b ? 'disabled' : '')}${(on ? btn('stop', '停止', 'square', 'stopDevice', n, b ? 'disabled' : '') : '') + ib('manage', '设备操作', 'ellipsis', n)}</div></div></div>`;
      })
      .join('') +
    '</div>' +
    `<div class="row between" style="margin:26px 0 13px"><h2>应用调试</h2>${btn('apk', '安装 APK', 'upload', 'small ghost')}</div><div class="panel">${shown
      .map(
        (
          d,
        ) => `<div class="app-row ${d.api === 23 ? 'legacy' : ''}"><div class="well">${ic('package', 20)}</div>
 <div class="grow clip"><h3 class="clip">${d.app ? e(d.app.package) : '尚未安装应用'}</h3><small>${e(d.name)}${d.app ? '　·　v' + e(d.app.version) : ''}</small></div>
 ${d.app ? `<span class="tag">${d.abi === 'armeabi-v7a' ? 'ARMv7' : 'ARM64'}</span>` : ''}
 ${btn('apk', '安装', 'upload', 'small ghost', d.name, !d.serial || busy[d.name] ? 'disabled' : '')}
 ${btn('launch', '打开应用', 'arrow-up-right', 'small', d.name, !d.serial || !d.app || busy[d.name] ? 'disabled' : '')}</div>`,
      )
      .join('')}</div>`;
}
async function createDialog(base, key) {
  if (!ready()) {
    await repair();
    if (!ready()) return;
  }
  if (!models.length) models = await rpc('profiles');
  let engine =
    base?.engine || (key || page === 'images' ? engineTab : localFor('qemu').length ? 'qemu' : 'google');
  let picked = base?.model || 'pixel_4';
  const imageOptions = () =>
    localFor(engine)
      .map((k) => {
        const a = k.split(';'),
          r = images.find((x) => x.key === k);
        return opt(
          k,
          `Android ${r?.version || a[1]} · API ${a[1].slice(8)} · ${a[2]} · ${a[3]}`,
          key || base?.key,
        );
      })
      .join('');
  const prefix = base?.name.replace(/_\d+$/, '').slice(0, 23) || 'Pixel';
  let i = 1;
  while (dev(prefix + '_' + i)) i++;
  modal(
    base ? '再开一台独立设备' : '新建虚拟设备',
    `<p>每台设备独立保存应用、设置和文件。创建后固定内核，可再建一台使用其他内核。${base ? '新设备使用空白数据盘。' : ''}</p>
 ${field('设备名称', `<input id="newname" value="${e(prefix + '_' + i)}" maxlength="28" spellcheck="false">`)}
 ${field(
   '运行内核',
   `<select id="newEngine">${Object.entries(engineNames)
     .map(([k, v]) => opt(k, v, engine))
     .join('')}</select>`,
 )}
 ${field('本地系统镜像', '<div class="row"><select class="grow" id="newimg"></select>' + btn('openLibrary', '下载镜像', 'download', 'small') + '</div>')}
 ${field('模拟机型', search('model', '搜索 机型与屏幕规格…') + '<div class="choice" id="choices"></div>')}
 <div class="row between mt">${toggle('newauto', '启动时自动抓包', base?.auto ?? env.settings.auto)}${toggle('bootnow', '创建后启动', !!base)}</div>`,
    '创建设备',
    async () => {
      const name = $('#newname').value.trim(),
        key = $('#newimg').value,
        model = picked,
        auto = $('#newauto').checked,
        boot = $('#bootnow').checked;
      if (!key) throw Error('请先下载该内核的系统镜像');
      if (engine === 'google' && !env.sdk.emulator) {
        await install(['emulator'], null, 'google');
        if (!env.sdk.emulator) return;
      }
      const d = await rpc('create', { name, key, model, auto, engine });
      closeModal();
      await sync();
      go('devices');
      if (boot) {
        await deviceTask('boot', d.name);
        await show(d.name);
      }
    },
  );
  const changeEngine = () => {
    engine = $('#newEngine').value;
    const items = imageOptions();
    $('#newimg').innerHTML = items || '<option value="">暂无本地镜像</option>';
    $('#newimg').disabled = !items;
    $('#modal [data-action="submit"]').disabled = !items;
  };
  $('#newEngine').onchange = changeEngine;
  changeEngine();
  function choices() {
    const q = $('#model').value.toLowerCase();
    const sorted = models
      .filter((m) => (m.id + ' ' + m.name).toLowerCase().includes(q))
      .sort((a, b) => Number(b.id === picked) - Number(a.id === picked));
    $('#choices').innerHTML =
      sorted
        .map((m) =>
          btn('model', e(m.name), m.id === picked ? 'check' : '', m.id === picked ? 'chosen' : '', m.id),
        )
        .join('') || '<small class="pad">未找到机型</small>';
  }
  $('#model').oninput = choices;
  $('#choices').onclick = (a) => {
    const b = a.target.closest('button');
    if (b) {
      picked = b.dataset.key;
      choices();
      $('#choices').scrollTop = 0;
    }
  };
  choices();
}
async function deviceTask(op, n, p = {}) {
  if (busy[n]) return;
  const text = {
    boot: '启动中',
    stop: '停止中',
    launch: '打开中',
    optimize: '预编译中',
    installApk: '安装中',
    attach: '连接中',
    trust: '写入证书',
    detach: '断开中',
  }[op];
  busy[n] = text;
  cards();
  try {
    const result = await rpc(op, { name: n, ...p });
    const device = dev(n);
    if (device) {
      if (op === 'boot') device.serial = result;
      if (op === 'stop') device.serial = null;
      if (op === 'stop' || op === 'detach') device.routed = false;
      if (op === 'attach') device.routed = true;
      if (op === 'installApk') device.app = result;
      if (op === 'trust') device.ca = true;
    }
    toast(
      n +
        ' · ' +
        {
          boot: '已启动',
          stop: '已关闭',
          launch: '已发送启动请求',
          optimize: '预编译完成',
          installApk: '安装成功',
          attach: '已接入代理',
          detach: '已断开代理',
          trust: '已配置用户 CA，重新打开目标应用后生效',
        }[op],
    );
    return result;
  } finally {
    delete busy[n];
    cards();
    // Never block the new device window on a separate inventory refresh.
    scan().catch((err) => log(err.message));
  }
}
function manage(d) {
  const n = d.name;
  modal(
    n,
    `<p>${e(d.key)}<br>${d.serial ? e(d.serial) + '　' + (d.proxyPort ? '调试端口 ' + d.proxyPort : '') : '已停止'}</p>
 ${d.engine === 'google' ? '<p class="muted mt">Android Emulator · 无界面内核 · PacketEmu 自有窗口</p>' : d.api < 33 ? '<p class="muted mt">旧版 WebView 打开部分 AI 网页时可能闪退。建议在 Android 13 ARM64 设备中安装同一 APK 调试。</p>' : '<p class="muted mt">Google AOSP 内核 · ReDroid 13 调试系统 · 仅用于测试</p>'}
 <div class="column mt">${btn('clone', '使用相同机型再开一台', 'copy', '', n)}
 ${btn('trust', '安装 HTTPS 用户证书', 'shield-check', '', n, d.serial ? '' : 'disabled')}
 ${btn(d.routed ? 'detach' : 'connect', d.routed ? '断开此设备的代理' : '接入网络抓包', 'activity', '', n, d.serial ? '' : 'disabled')}
 ${d.api >= 24 && d.app ? btn('optimize', '预编译当前应用', 'box', '', n, d.serial && !busy[n] ? '' : 'disabled') : ''}
 ${btn('deviceLogs', '查看启动日志', 'square-terminal', '', n)}
 ${btn('deleteDevice', d.serial ? '停止后可删除设备' : '删除设备', 'trash-2', 'danger', n, d.serial || busy[n] ? 'disabled' : '')}</div>`,
  );
}
async function apk(n) {
  const up = devices.filter((d) => d.serial && !busy[d.name]);
  if (!up.length) throw Error('请先启动一台模拟器');
  const path = await rpc('pick', { kind: 'apk' });
  if (!path) return;
  const a = await rpc('apk', { path });
  const matches = (d) => (!a.abi.length || a.abi.includes(d.abi)) && d.api >= a.minimum;
  const name = n || up.find(matches)?.name || up[0].name;
  modal(
    '安装 APK',
    `<div class="panel pad"><b>${e(a.package)}</b><p class="clip">${e(a.file)}</p><div class="gap"></div><span class="tag">v${e(a.version)}</span> <span class="tag">API ≥ ${a.minimum}</span> <span class="tag">${e(a.abi.join(' / ') || '通用')}</span></div>
 ${field('安装到', `<select id="apkdevice">${up.map((d) => opt(d.name, d.name + ' · ' + d.abi + (matches(d) ? '' : ' · 不兼容'), name)).join('')}</select>`)}
 <p class="mt">同包名安装会尝试更新，保留原数据。测试不同版本请使用不同设备。ARMv7 首次安装可能需要数分钟。</p>
 <div class="mt">${toggle('apkopen', '安装后打开应用', true)}</div>`,
    '安装',
    async () => {
      let n = $('#apkdevice').value,
        open = $('#apkopen').checked;
      if (!matches(dev(n))) throw Error('所选设备的架构或 Android 版本不兼容');
      closeModal();
      await deviceTask('installApk', n, { path });
      if (open) {
        await show(n);
        await deviceTask('launch', n);
      }
    },
  );
}

function market() {
  $('#page').innerHTML =
    header(
      '镜像仓库',
      ib('refreshCatalog', '同步 Google 官方目录', 'refresh-cw') + btn('new', '新建设备', 'plus', 'primary'),
      'Google Android SDK',
    ) +
    `<div class="row engineBar">${tabs(
      'engineTab',
      [
        ['qemu', ic('cpu', 16) + '独立 QEMU'],
        ['google', ic('layers', 16) + 'Android Emulator'],
      ],
      engineTab,
    )}
 <span class="grow clip">${engineTab === 'google' ? 'ARM64 · 硬件加速 · PacketEmu 自有窗口' : 'ARMv7 兼容模式 · Android 13 ARM64'}</span>
 ${engineTab === 'google' && !env.sdk?.emulator ? btn('getEngine', '安装内核', 'download', 'small') : ''}</div>
 <div class="row">${search('qimage', '搜索 Android 版本、API 或镜像类型', imageQuery)}
 <select id="abi" aria-label="架构筛选" ${engineTab === 'google' ? 'hidden' : ''}>${[
   ['all', '全部架构'],
   ['arm', 'QEMU 可启动'],
   ['arm64-v8a', '仅 ARM64'],
   ['armeabi-v7a', '仅 ARMv7'],
   ['x86_64', '仅 x86_64'],
   ['x86', '仅 x86'],
 ]
   .map(([k, v]) => opt(k, v, abiTab))
   .join('')}</select>
 ${tabs(
   'imagetab',
   [
     ['all', '全部'],
     ['installed', '已下载'],
   ],
   imageTab,
 )}</div>
 <div id="catalogHint"></div>
 <div class="panel grow catalog"><div class="tablehead"><span>Android 版本</span><span>镜像类型</span><span>架构</span><span>大小</span><span style="text-align:right">操作</span></div>
 <div id="imagelist" class="scroll"></div></div>
 <div class="row between muted"><span id="matches"></span><span id="syncStatus" role="status"></span></div>`;
  $('#qimage').oninput = (a) => {
    imageQuery = a.target.value;
    imageRows(true);
  };
  $('#abi').onchange = (a) => {
    abiTab = a.target.value;
    imageRows(true);
  };
  imageRows(true);
}

function imageMatches(x, q) {
  q = q
    .toLowerCase()
    .trim()
    .replace(/^安卓\s*/, 'android ')
    .replace(/\b(android|api)\s*[-:]?\s*(\d+)/g, '$1 $2');
  const result = q.match(/^(?:(android|api)\s*)?(\d+(?:\.\d+)*[lw]?)(?:\s+|$)/);
  if (result) {
    const [, kind, num] = result;
    const sameVersion = (v) => String(v).toLowerCase() === num || Number(v) === Number(num);
    // A bare 13 denotes Android 13. "API 13" selects the old API explicitly.
    const byAPI = kind === 'api' || (!kind && !images.some((i) => sameVersion(i.version)));
    if (byAPI ? x.api !== Number(num) : !sameVersion(x.version)) return false;
    q = q.slice(result[0].length);
  }
  const haystack = [
    'android ' + x.version,
    'api ' + x.api,
    x.key,
    x.title,
    x.source === 'aosp' ? 'AOSP' : x.source === 'play' ? 'Google Play' : 'Google APIs',
    x.source,
    x.abi === 'armeabi-v7a' ? 'armv7' : '',
    x.api === 23 ? 'android 6.0' : '',
  ]
    .join(' ')
    .toLowerCase();
  return q.split(/\s+/).every((s) => haystack.includes(s));
}

function imageRows(reset = false) {
  const list = $('#imagelist');
  if (!list) return;
  const top = reset ? 0 : list.scrollTop;
  const matched = forEngine(engineTab).filter((x) => imageMatches(x, imageQuery));
  const shown = matched.filter(
    (x) =>
      (abiTab === 'all' || (abiTab === 'arm' ? x.compatible : x.abi === abiTab)) &&
      (imageTab === 'all' || x.installed || x.archive),
  );
  const runnable = shown.filter((x) => x.compatible).length;
  $('#matches').textContent = `${shown.length} 个镜像　·　${runnable} 个可启动`;
  $('#syncStatus').innerHTML = loading
    ? ic('loader-circle', 14) + '　后台同步中，可继续搜索'
    : e(catalogStatus);
  const refresh = $('[data-action="refreshCatalog"]');
  if (refresh) refresh.disabled = loading;
  $('#catalogHint').innerHTML =
    shown.length && !runnable
      ? `<div class="row between banner">${ic('info')}<span class="grow">这些官方镜像可下载保存。可启动版本包括 Android 13 ARM64、Android 6 和 7.0 ARMv7。</span>${btn('runnable', '查看可启动版本', '', 'small')}</div>`
      : '';
  list.innerHTML = shown.length
    ? shown
        .map((x) => {
          const channel = x.source === 'aosp' ? 'AOSP' : x.source === 'play' ? 'Google Play' : 'Google APIs';
          const action = x.installed
            ? btn('fromImage', '创建设备', '', 'small', x.key)
            : x.archive && !x.compatible
              ? btn('archive', '在访达显示', 'folder', 'small', x.key)
              : btn('imageDownload', x.compatible ? '下载安装' : '仅下载', 'download', 'small ghost', x.key);
          const api = x.key.split(';')[1].slice(8);
          return `<div class="imagerow" title="${e(x.key)}">
 <div class="row"><div class="well ${x.compatible ? '' : 'purple'}">${ic('layers', 18)}</div><div><h3>Android ${e(x.version)}</h3><small>API ${e(api)} · 修订 ${e(x.rev)}</small></div></div>
 <div class="clip">${channel}<div class="muted clip">${engineTab === 'qemu' && x.api === 33 && x.compatible ? '内核 + ReDroid 13' : e(x.flavor)}</div></div>
 <span class="mono">${e(x.abi)}</span><span class="muted">${size(x.size + (engineTab === 'qemu' && x.api === 33 && x.compatible ? 640472802 : 0))}</span>${action}</div>`;
        })
        .join('')
    : matched.length
      ? empty(
          'search',
          '当前筛选隐藏了 ' + matched.length + ' 个镜像',
          '可清除架构和下载状态筛选，保留搜索词。',
          btn('allImages', '显示匹配的官方镜像', 'layers'),
        )
      : empty(
          'search',
          '没有匹配的镜像',
          '请尝试 Android 13、API 33 或 ARM64。',
          btn('resetImages', '清空搜索', 'x'),
        );
  list.scrollTop = top;
}

function refreshImageFlags() {
  const local = new Set(env.images || []);
  images = images.map((x) => ({ ...x, installed: local.has(x.key) }));
}
let catalogStatus = '离线目录 · 可直接搜索';
let activeCatalog;
async function loadImages(refresh = false, afterInstall = false) {
  if (loading) {
    if (!afterInstall) return activeCatalog;
    await activeCatalog;
    return loadImages(false, true);
  }
  activeCatalog = updateCatalog(refresh);
  return activeCatalog;
}
async function updateCatalog(refresh) {
  loading = true;
  imageRows();
  let revalidate = false;
  try {
    const data = await rpc('catalog', { refresh });
    const map = new Map((data.failed.length ? images : []).map((x) => [x.key, x]));
    for (const row of data.items) map.set(row.key, row);
    images = [...map.values()];
    nav();
    refreshImageFlags();
    catalogStatus = data.failed.length
      ? '部分来源暂不可用 · 显示本地目录'
      : refresh
        ? 'Google 官方目录已同步'
        : '本地目录已就绪';
    revalidate = !refresh && data.stale && !data.failed.length;
  } catch (err) {
    catalogStatus = '同步未完成 · 使用离线目录';
    log(err.message);
  } finally {
    loading = false;
    imageRows();
  }
  if (revalidate) void loadImages(true);
}

function settings() {
  let s = env.settings;
  const comp = { emulator: 'Android Emulator 内核', qemu: '独立 QEMU 11.2', 'platform-tools': 'Google ADB' };
  $('#page').innerHTML =
    header('偏好设置', btn('revealRoot', '数据目录', 'folder', 'ghost')) +
    `<div class="scroll column" style="display:block"><div class="panel pad"><div class="row between"><h2>运行环境</h2>${btn('repair', ready() ? '重新检查' : '修复并安装', 'wrench', 'small')}</div>
 <p class="muted" style="margin:6px 0 14px">首次启动自动检查所需组件。官方镜像保存在本机独立目录。关闭设备窗口可保持后台运行，退出应用会关闭本次启动的设备。</p>
 <div class="compgrid">${Object.entries(env.sdk)
   .map(
     ([k, ok]) =>
       `<div class="row"><span class="${ok ? 'mint' : ''}">${ic(ok ? 'circle-check' : 'circle-alert', 16)}</span>${comp[k]}<span class="grow"></span><small>${ok ? '可用' : '待安装'}</small></div>`,
   )
   .join('')}</div><div class="sep"></div>
 ${toggle('defaultAuto', '新建设备默认开启自动抓包', s.auto)}</div>
 <div class="panel pad mt"><h2>本地代理</h2><div class="row mt"><div class="grow"><small>HTTP / HTTPS 端口</small><div class="gap"></div><input type="number" id="port" min="1024" max="65535" value="${s.port}"></div><div class="grow"><small>SOCKS5 端口 · 0 表示关闭</small><div class="gap"></div><input type="number" min="0" max="65535" id="socks" value="${s.socks}"></div></div>
 <p class="muted mt">仅监听 127.0.0.1。模拟器各自拥有独立代理端口，停止抓包会还原设备原有代理。Mac 系统代理和信任设置不会自动修改。</p>
 <div class="row mt">${btn('cert', '查看公开 CA 证书', 'file-key', 'ghost')}<span class="grow"></span>${btn('saveSettings', '保存设置', 'check', 'primary')}</div></div>
 <div class="panel pad mt"><h2>数据与隐私</h2><p class="sub mt">代理会话仅保留在内存中，最多 2,500 条或 64 MB。请求和响应各预览前 256 KB，大流量内容可能仅保留元数据。PCAP 文件会保存在本地，可能包含敏感信息，请及时清理。</p>
 <div class="row mt">${btn('licenses', '开源许可', 'book-open', 'small ghost')}<span class="muted">PacketEmu 0.4.0 · macOS / Apple Silicon</span></div></div></div>`;
}
function logs() {
  $('#page').innerHTML =
    header('运行日志', btn('revealLogs', '日志目录', 'folder')) +
    `<div class="row wrap">${devices.map((d) => btn('deviceLogs', e(d.name), 'smartphone', 'small', d.name)).join('')}</div><pre id="lines" class="grow">${e(history.slice().reverse().join('\n') || '本次运行暂无事件')}</pre>`;
}
const methodStyle = (m) => (m === 'GET' ? 'mint' : m === 'POST' ? 'violet' : m === 'PKT' ? 'blue' : 'gold');
function capture() {
  const active = env.proxy.active,
    raw = env.raw,
    port = active ? env.proxy.port : env.settings.port;
  const status = (active ? '代理运行中' : '代理未启动') + (raw.active ? ' · PCAP 采集中' : '');
  const up = devices.filter((d) => d.serial);
  if (selected && !up.some((d) => d.name === selected)) selected = '';
  const act =
    source === 'proxy'
      ? btn(
          active ? 'stopProxy' : 'start',
          active ? '停止抓包' : '开始抓包',
          active ? 'square' : 'play',
          active ? 'danger' : 'primary',
        )
      : raw.active
        ? btn('stopRaw', '停止采集', 'square', 'danger')
        : btn('startRaw', '开始采集', 'play', 'primary');
  const sources = `<select id="deviceSelect" style="max-width:205px">${source === 'proxy' ? opt('', '本机代理', selected) : ''}${up.map((d) => opt(d.name, d.name + (d.routed ? ' · 已接入' : ''), selected)).join('')}</select>`;
  const portLabel = `<span class="mono muted">127.0.0.1:${port}</span>`;
  let options =
    source === 'proxy'
      ? sources +
        (selected
          ? btn(
              'attach',
              dev(selected)?.routed ? '已接入' : '接入设备',
              'plug',
              'small',
              selected,
              dev(selected)?.routed ? 'disabled' : '',
            ) + btn('trust', '证书', 'shield-check', 'small', selected)
          : portLabel + ib('proxyHelp', '电脑应用如何抓包', 'info'))
      : source === 'android'
        ? sources + '<small>原始网络包</small>'
        : `<select id="interface">${env.interfaces.map((i) => opt(i, i === 'pktap,all' ? '全部网卡（含本机）' : i, 'en0')).join('')}</select><select id="netfilter">${Object.entries(
            {
              all: '全部流量',
              tcp: 'TCP',
              udp: 'UDP',
              dns: 'DNS',
              icmp: 'ICMP',
              quic: 'UDP / 443',
              http: '80 / 443',
            },
          )
            .map(([k, v]) => opt(k, v, 'all'))
            .join('')}</select>`;
  const pageEl = $('#page');
  pageEl.innerHTML =
    header(
      '网络抓包',
      ib('import', '导入 PCAP', 'file-input') +
        (raw.file ? ib('showPcap', '查看 PCAP 文件', 'folder') : '') +
        ib('clear', '清空本次列表', 'trash-2') +
        act,
      `<i class="signal ${active || raw.active ? 'on' : ''}"></i>　${status}`,
    ) +
    `<div class="row sources">${tabs(
      'source',
      [
        ['proxy', 'HTTP 代理'],
        ['android', '模拟器 PCAP'],
        ['mac', '电脑网卡'],
      ],
      source,
    )}<span class="grow"></span>${options}</div>
 <div class="panel grow network"><div class="row tools">${search('qflow', '搜索域名、路径或请求方法', query)}${tabs(
   'layout',
   [
     ['list', ic('list', 14) + '列表'],
     ['tree', ic('network', 14) + '树形'],
   ],
   flowLayout,
 )}<select id="filterOrigin"><option value="">所有来源</option></select><select id="proto">${['', 'HTTP', 'HTTPS', 'SSE', 'NDJSON', 'WS', 'gRPC', 'TLS', 'DNS', 'TCP', 'UDP', 'ICMP', 'PKT', 'ERROR'].map((k) => opt(k, k || '所有协议', protocol)).join('')}</select>${ib('pause', pausedRows ? '恢复刷新' : '暂停列表刷新', pausedRows ? 'play' : 'pause')}</div>
 <div class="split"><div class="flowlist"><div id="flowHeader">${flowLayout === 'list' ? '<div class="flowhead"><span>方法</span><span>主机与路径</span><span>状态</span><span>耗时</span></div>' : ''}</div><div id="records"></div></div>
 <div class="inspectPane"><div id="requestTabs"></div><div id="detail"></div></div></div><div class="row foot"><span id="total"></span><span class="grow"></span><span>${pausedRows ? '列表已暂停，仍在采集' : '仅在授权环境中调试'}</span></div></div>`;
  if ($('#deviceSelect'))
    $('#deviceSelect').onchange = (a) => {
      selected = a.target.value;
      capture();
    };
  $('#qflow').oninput = (a) => {
    query = a.target.value;
    renderRows();
  };
  $('#proto').onchange = (a) => {
    protocol = a.target.value;
    renderRows();
  };
  $('#filterOrigin').onchange = (a) => {
    origin = a.target.value;
    renderRows();
  };
  renderRows();
  detailPane();
}
function renderRows() {
  const el = $('#records');
  if (!el) return;
  const visibleRows = pausedRows ?? rows;
  let list = [...visibleRows.values()].reverse();
  const origins = [...new Set([...devices.map((d) => d.name), ...list.map((r) => r.source).filter(Boolean)])];
  const filter = $('#filterOrigin');
  if (!origins.includes(origin)) origin = '';
  if (filter.dataset.signature !== origins.join('|')) {
    filter.innerHTML = opt('', '所有来源', origin) + origins.map((k) => opt(k, k, origin)).join('');
    filter.dataset.signature = origins.join('|');
  }
  list = list.filter(
    (r) =>
      (!origin || r.source === origin) &&
      (!protocol ||
        (protocol === 'ERROR'
          ? r.phase === 'error' || r.status >= 400
          : protocol === 'PKT'
            ? r.method === 'PKT'
            : protocol === 'WS'
              ? ['WS', 'WSS'].includes(r.protocol)
              : protocol === 'UDP'
                ? r.protocol.startsWith('UDP')
                : r.protocol === protocol || r.stream === protocol)) &&
      (!query ||
        (r.url + ' ' + r.method + ' ' + r.source + ' ' + r.status + ' ' + r.protocol)
          .toLowerCase()
          .includes(query.toLowerCase())),
  );
  // Drop the previous draw callback before changing the scroll offset. Otherwise a
  // queued scroll can put the previous device's results back into an empty list.
  el.onscroll = null;
  const criteria = JSON.stringify([origin, protocol, query, flowLayout]);
  if (el.dataset.criteria !== criteria) {
    el.dataset.criteria = criteria;
    el.scrollTop = 0;
  }
  visibleIds = new Set(list.map((r) => r.id));
  if ((focusId && !visibleIds.has(focusId)) || (current && !visibleIds.has(current.id))) {
    saveRequest();
    focusId = '';
    current = null;
    detailPane();
  }
  renderRequestTabs();
  if (flowLayout === 'tree') drawTree(el, list);
  $('#total').textContent =
    `${list.length} / ${visibleRows.size} 条记录　·　${size(list.reduce((v, r) => v + (r.size || 0), 0))}`;
  if (!list.length) {
    el.innerHTML = empty(
      'audio-waveform',
      visibleRows.size
        ? '没有匹配的会话'
        : env.proxy.active || env.raw.active
          ? '等待网络请求'
          : '还没有网络记录',
      visibleRows.size
        ? '请调整来源或搜索条件。'
        : source === 'proxy'
          ? '启动本机代理，或选择一台正在运行的设备接入。'
          : '选择网卡或模拟器开始采集，也可以导入已有的 PCAP 文件。',
    );
    return;
  }
  if (flowLayout === 'tree') return;
  let top = Math.min(el.scrollTop, Math.max(0, list.length * 68 - el.clientHeight));
  if (revealFlow && focusId) {
    const index = list.findIndex((r) => r.id === focusId);
    if (index >= 0) top = Math.max(0, index * 68 - el.clientHeight / 2);
  }
  revealFlow = false;
  el.scrollTop = top;
  // Limit DOM nodes while keeping all retained sessions searchable.
  const draw = () => {
    const start = Math.max(0, Math.floor(el.scrollTop / 68) - 6),
      end = Math.min(start + Math.ceil(el.clientHeight / 68) + 14, list.length);
    el.innerHTML =
      `<div style="height:${start * 68}px"></div>` +
      list
        .slice(start, end)
        .map(
          (
            r,
          ) => `<div class="flow ${r.id === focusId ? 'selected' : ''}" role="button" data-action="row" data-key="${e(r.id)}">
 <div><b class="mono ${methodStyle(r.method)}">${e(r.method)}</b><div class="tiny">${e(r.stream || r.protocol)}</div></div>
 <div class="clip"><div class="clip host">${e(r.host)}</div><div class="clip tiny">${e(r.path || '/')}</div><div class="clip tiny">${e(r.source)} · ${clock(r.ts)}</div></div>
 <span class="mono ${r.status >= 400 || r.phase === 'error' ? 'bad' : r.status ? 'mint' : ''}">${r.status || (r.phase === 'error' ? '失败' : r.phase === 'pending' ? '…' : r.phase === 'tunnel' ? '直通' : '—')}</span>
 <div class="tiny">${r.duration == null ? '—' : r.duration + ' ms'}<div>${size(r.size)}</div></div></div>`,
        )
        .join('') +
      `<div style="height:${(list.length - end) * 68}px"></div>`;
  };
  draw();
  el.scrollTop = top;
  el.onscroll = draw;
}
async function details(id, reset = true) {
  const generation = ++detailGeneration;
  saveRequest();
  if (focusId !== id) {
    current = null;
    detailPane();
  }
  focusId = id;
  if (reset) {
    requestState(id);
    renderRows();
  }
  const d = await rpc('detail', { id });
  if (focusId !== id || generation !== detailGeneration || !rows.has(id)) return;
  const state = requestState(id);
  current = d;
  tab = state.side ?? (d.response?.body ? 'response' : 'request');
  contentTab = state.part;
  detailPane();
  if ($('#detail')) $('#detail').scrollTop = state.scroll;
}
function format(text) {
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return text;
  }
}
function pairs(entries) {
  return entries.length
    ? entries.map(([k, v]) => `<div class="pair"><span>${e(k)}</span><div>${e(v)}</div></div>`).join('')
    : '<p class="muted">暂无内容</p>';
}
function detailPane() {
  const el = $('#detail');
  if (!el) return;
  renderRequestTabs();
  let d = current;
  if (!d || !rows.has(d.id)) {
    el.innerHTML = empty('panel-right', '选择一条记录', '在这里查看请求头、响应内容和参数。');
    return;
  }
  const part = (tab === 'request' ? d.request : d.response) || {},
    raw = part.body || '';
  const editable =
    ['HTTP', 'HTTPS'].includes(d.protocol) && !d.request?.truncated && d.request?.encoding !== 'base64';
  const url = e(d.url);
  let params = [];
  try {
    params = Array.from(new URL(d.url).searchParams.entries());
  } catch {}
  const curl = ['HTTP', 'HTTPS', 'gRPC'].includes(d.protocol)
    ? btn(
        'copyCurl',
        '复制 cURL',
        'terminal',
        'small curl',
        '',
        d.curlError
          ? `disabled title="${e(d.curlError)}"`
          : 'title="复制完整请求，可能包含 Cookie、令牌和正文"',
      )
    : '';
  let body =
    contentTab === 'json'
      ? jsonView(raw)
      : contentTab === 'headers'
        ? pairs(part.headers || [])
        : contentTab === 'params'
          ? pairs(params)
          : raw
            ? `<pre id="bodyText">${e(contentTab === 'pretty' ? format(raw) : raw)}</pre>`
            : '<small>无正文</small>';
  el.innerHTML = `<div class="row detailTools"><b class="mono clip ${methodStyle(d.method)}">${e(d.method)} · ${e(d.protocol)}${d.stream ? ' · ' + e(d.stream) : ''}${d.phase === 'streaming' ? ' · 接收中' : ''}</b>
 <span class="grow"></span>${ib('copyURL', '复制地址', 'copy')}${curl}${editable ? btn('edit', '编辑重发', 'pencil-line', 'small') : ''}</div>
 <div class="url select">${url}</div><div class="meta">${e(d.source)}　${clock(d.ts)}　${e(d.version || '')}　${e(d.status || '')}　${size(part.size)}</div>
 ${d.note ? `<div class="banner select">${e(d.note)}</div>` : ''}
 ${d.error ? `<div class="banner alert select">${e(d.error)}</div>` : ''}
 <div class="row between mt">${tabs(
   'side',
   [
     ['request', '请求'],
     ['response', '响应'],
   ],
   tab,
 )}${ib('copyBody', '复制当前内容', 'copy')}</div>
 <div class="row subtabs">${[
   ['pretty', '格式化'],
   ['json', 'JSON 结构'],
   ['raw', '原文'],
   ['headers', 'Headers'],
   ['params', 'URL 参数'],
 ]
   .map(([k, v]) => btn('part', v, '', contentTab === k ? 'active' : '', k))
   .join('')}</div>
 ${part.truncated ? '<div class="bad">内容已截断</div>' : ''}${part.encoding === 'base64' ? '<div class="muted">二进制 · Base64</div>' : ''}<div id="bodyDetail">${body}</div>`;
}
function editor() {
  const d = current;
  const omit =
    /^(?:host|content-length|transfer-encoding|accept-encoding|content-encoding|connection|proxy-connection|cookie|authorization|proxy-authorization|x-api-key|x-auth-token)$/i;
  const headers = (d.request?.headers || [])
    .filter(([k]) => !omit.test(k))
    .map(([k, v]) => k + ': ' + v)
    .join('\n');
  modal(
    '编辑并重发',
    `<div class="editor">
 <p>以本机代理重新发送到原站点。已移除 Cookie、Authorization 等常用认证头。请检查参数和正文，重发可能再次执行服务器操作。</p>
 <div class="row"><select id="method" style="width:110px">${['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'].map((k) => opt(k, k, d.method)).join('')}</select><input class="grow mono" id="url" spellcheck="false" value="${e(d.url)}"></div>
 <small>请求头 · 每行一个</small><textarea id="headers" spellcheck="false" rows="4">${e(headers)}</textarea>
 <div class="row between"><small>请求正文</small>${btn('pretty', '格式化 JSON', 'braces', 'small')}</div>
 <textarea id="payload" rows="8" spellcheck="false">${e(d.request?.body || '')}</textarea>
 </div>`,
    '确认发送',
    async () => {
      const headers = $('#headers')
        .value.split(/\r?\n/)
        .filter((s) => s.trim())
        .map((l) => {
          const j = l.indexOf(':');
          if (j <= 0) throw Error('检查请求头格式');
          return [l.slice(0, j).trim(), l.slice(j + 1).trim()];
        });
      if (!env.proxy.active) await rpc('start');
      const status = await rpc('replay', {
        idx: d.id,
        method: $('#method').value,
        url: $('#url').value,
        headers,
        body: $('#payload').value,
      });
      closeModal();
      origin = '';
      protocol = '';
      query = '';
      pausedRows = null;
      capture();
      toast('已通过 Mac 通道重发 · HTTP ' + status);
    },
    true,
  );
}

async function show(n) {
  const d = dev(n);
  if (!d?.serial) throw Error('设备尚未运行');
  if (d.api >= 30) await rpc('ensureDisplay', { name: n });
  return rpc('show', {
    engine: d.engine,
    name: n,
    width: +d.width,
    height: +d.height,
    background: page !== 'devices' || $('#modal').open,
  });
}
function trustDialog(n) {
  modal(
    '配置 HTTPS 调试',
    `<p>将在 <b>${e(n)}</b> 的用户证书存储区安装本机 PacketEmu CA。只在专用测试设备上使用。客户端需信任用户证书，固定证书或独立加密的应用可能无法查看正文。不会更改 Mac 的信任设置。</p>`,
    '安装用户证书',
    async () => {
      closeModal();
      await deviceTask('trust', n);
    },
  );
}
async function startRaw() {
  if (source === 'mac') {
    const iface = $('#interface').value,
      filter = $('#netfilter').value;
    modal(
      '采集本机网卡',
      `<p>在 ${e(iface === 'pktap,all' ? '全部网卡（含本机）' : iface)} 上抓取 ${e($('#netfilter').selectedOptions[0].text)}。macOS 将请求授权调用系统 tcpdump。文件仅保存在本机，可能包含敏感数据。请只采集你获授权的流量。</p><p class="mt">原始网络包保留 TLS 密文。查看 HTTPS 正文请使用 HTTP 代理并配置客户端信任。</p>`,
      '授权并采集',
      async () => {
        closeModal();
        env.raw = await rpc('rawStart', { source: 'mac', interface: iface, filter });
        capture();
        nav();
      },
    );
    return;
  }
  const name = $('#deviceSelect').value;
  if (!name) throw Error('请先启动一台设备');
  env.raw = await rpc('rawStart', { source: 'android', name });
  capture();
  nav();
}
function help() {
  modal(
    '电脑应用抓包',
    `<p>启动 HTTP 代理后，在需要调试的应用中设置 HTTP 与 HTTPS 代理。</p>
 <pre class="mt">127.0.0.1:${env.settings.port}${env.settings.socks ? '\nSOCKS5　127.0.0.1:' + env.settings.socks : ''}</pre>
 <p class="mt">需要查看 HTTPS 时，在该客户端的调试配置里信任 PacketEmu 的公开证书。先启动代理生成证书，再点击下方按钮。</p>
 <p class="mt">只需分析 TCP、UDP、DNS 等网络包时，选择「电脑网卡」。无需配置 HTTP 代理。</p>
 <div class="mt">${btn('cert', '显示公开 CA 证书', 'file-key')}</div>`,
  );
}
async function action(op, key, b) {
  switch (op) {
    case 'reconnect':
      await init();
      break;
    case 'go':
      go(key);
      break;
    case 'dismiss':
      closeModal();
      break;
    case 'submit':
      if (opCallback) {
        b.disabled = true;
        try {
          await opCallback();
        } finally {
          b.disabled = false;
        }
      }
      break;
    case 'refresh':
      await sync();
      cards();
      toast('已刷新设备');
      break;
    case 'deviceFilter':
      filterDevice = key;
      home();
      break;
    case 'deleteDevice': {
      const d = dev(key);
      if (!d || d.serial || busy[key]) throw Error('请先停止设备');
      modal(
        '删除设备 ' + d.name,
        `<div class="banner alert">将永久删除此设备上的应用、设置和所有文件。其他设备和共享镜像不受影响。</div>
      ${field('输入设备名确认删除', `<input id="deleteName" placeholder="${e(d.name)}" autocomplete="off" spellcheck="false">`)}`,
        '永久删除',
        async () => {
          if ($('#deleteName').value !== d.name) throw Error('设备名称不匹配');
          await rpc('deleteDevice', { name: key, deviceId: d.deviceId });
          await rpc('closeScreen', { name: key });
          closeModal();
          await sync();
          home();
          toast('已删除设备 ' + key);
        },
      );
      const submit = $('#modal [data-action="submit"]');
      submit.className = 'danger';
      submit.disabled = true;
      $('#deleteName').oninput = (a) => {
        submit.disabled = a.target.value !== key;
      };
      break;
    }
    case 'openLibrary':
      selectLibrary($('#newEngine').value);
      closeModal();
      go('images');
      break;
    case 'engineTab':
      selectLibrary(key);
      market();
      break;
    case 'getEngine':
      await install(['emulator'], null, 'google');
      market();
      break;
    case 'clone':
      closeModal();
      await createDialog(dev(key));
      break;
    case 'new':
      await createDialog();
      break;
    case 'fromImage':
      await createDialog(null, key);
      break;
    case 'allImages':
    case 'resetImages':
    case 'runnable':
      abiTab = op === 'runnable' ? 'arm' : 'all';
      imageTab = 'all';
      if (op !== 'allImages') imageQuery = '';
      market();
      break;
    case 'archive':
      await rpc('reveal', { path: images.find((x) => x.key === key).archive });
      break;
    case 'imageDownload': {
      if (engineTab === 'google') {
        await install([key], null, 'google');
        if (page === 'images') market();
        break;
      }
      const image = images.find((x) => x.key === key);
      if (!image.compatible) {
        modal(
          '仅下载官方镜像',
          '<p>Android ' +
            e(image.version) +
            ' · ' +
            e(image.abi) +
            ' · ' +
            size(image.size) +
            '</p><p class="mt">该镜像尚不能在当前独立 QEMU 上启动。将校验并保存 Google 原始 ZIP 到 PacketEmu 数据目录的 downloads 文件夹。</p>',
          '仅下载 ZIP',
          async () => {
            closeModal();
            await install([key]);
          },
        );
      } else if (image.api === 33) {
        modal(
          '安装 Android 13 · ARM64',
          '<p>下载 Google AOSP 镜像和 ReDroid 13 运行组件，由独立 QEMU 启动。无需安装 Android Emulator 或 Docker。</p><p class="mt">总下载量约 1.31 GB，请预留 12 GB 以上可用空间。此调试系统仅用于测试，请勿登录敏感账号。</p>',
          '下载安装',
          async () => {
            closeModal();
            await install([key]);
          },
        );
      } else await install([key]);
      break;
    }
    case 'refreshCatalog':
      await loadImages(true);
      break;
    case 'imagetab':
      imageTab = key;
      market();
      break;
    case 'repair':
      await repair();
      break;
    case 'cancelDownload':
      await rpc('cancel');
      break;
    case 'manage':
      manage(dev(key));
      break;
    case 'apk':
      await apk(key);
      break;
    case 'boot':
      await deviceTask('boot', key);
      await show(key);
      break;
    case 'launch':
      await show(key);
      await deviceTask('launch', key);
      break;
    case 'optimize':
      modal(
        '预编译应用',
        '<p>使用 Android 自带的编译器优化当前安装的 APK。可能需要几分钟和额外磁盘空间，完成后重新打开应用生效。</p>',
        '开始预编译',
        async () => {
          closeModal();
          await deviceTask('optimize', key);
        },
      );
      break;
    case 'screen':
      await show(key);
      break;
    case 'stop':
      await deviceTask('stop', key);
      await rpc('closeScreen', { name: key });
      break;
    case 'detach':
      closeModal();
      await deviceTask('detach', key);
      break;
    case 'connect':
    case 'attach':
      closeModal();
      if (!dev(key)?.routed) await deviceTask('attach', key);
      selected = key;
      source = 'proxy';
      origin = key;
      go('capture');
      break;
    case 'trust':
      trustDialog(key);
      break;
    case 'start':
      env.proxy = await rpc('start', { name: selected || null });
      await sync();
      capture();
      break;
    case 'stopProxy':
      env.proxy = await rpc('stopProxy');
      await sync();
      capture();
      break;
    case 'source':
      source = key;
      capture();
      break;
    case 'proxyHelp':
      help();
      break;
    case 'startRaw':
      await startRaw();
      break;
    case 'stopRaw':
      env.raw = await rpc('rawStop');
      capture();
      nav();
      break;
    case 'import': {
      const path = await rpc('pick', { kind: 'pcap' });
      if (path) {
        query = protocol = origin = '';
        pausedRows = null;
        env.raw = await rpc('rawStart', { source: 'file', path });
        capture();
        nav();
      }
      break;
    }
    case 'showPcap':
      await rpc('reveal', { path: env.raw.file });
      break;
    case 'pause': {
      // Freeze summary rows only. Incoming events replace entries in the live map,
      // so searching or opening a detail cannot move the paused list.
      const offset = $('#records').scrollTop;
      pausedRows = pausedRows ? null : new Map(rows);
      capture();
      if (pausedRows) {
        $('#records').scrollTop = offset;
        $('#records').onscroll?.();
      } else if (focusId) {
        await details(focusId, false);
      }
      break;
    }
    case 'clear':
      await rpc('clear');
      rows.clear();
      openRequests.clear();
      branchState.clear();
      treeDefault = null;
      pausedRows?.clear();
      focusId = '';
      current = null;
      renderRows();
      detailPane();
      break;
    case 'layout':
      if (key !== flowLayout) {
        flowLayout = key;
        revealFlow = true;
        saveRequest();
        capture();
        if (current) $('#detail').scrollTop = openRequests.get(current.id)?.scroll || 0;
      }
      break;
    case 'branch': {
      const expanded = b.getAttribute('aria-expanded') === 'true';
      branchState.set(key, !expanded);
      renderRows();
      break;
    }
    case 'foldTree':
      treeDefault = key === 'expand';
      branchState.clear();
      $('#records').scrollTop = 0;
      renderRows();
      break;
    case 'foldJson':
    case 'jsonNode':
    case 'jsonMore':
      updateJson(op, key);
      break;
    case 'closeRequest':
      await closeRequest(key);
      break;
    case 'switchRequest':
      revealFlow = true;
    // fall through to the same detail lookup as a row click
    case 'row':
      if (pausedRows && !rows.has(key)) {
        toast('该记录已超出保留范围，请恢复刷新查看当前列表');
        break;
      }
      await details(key);
      break;
    case 'side':
      tab = key;
      detailPane();
      break;
    case 'part':
      contentTab = key;
      detailPane();
      break;
    case 'copyCurl':
      await copyCurl();
      break;
    case 'copyURL':
    case 'copyBody':
      await rpc('copy', {
        text:
          op === 'copyURL'
            ? current.url
            : contentTab === 'json'
              ? current[tab]?.body || ''
              : $('#bodyDetail').innerText,
      });
      toast('已复制');
      break;
    case 'edit':
      editor();
      break;
    case 'pretty':
      $('#payload').value = format($('#payload').value);
      break;
    case 'saveSettings':
      env.settings = await rpc('settings', {
        auto: $('#defaultAuto').checked,
        port: +$('#port').value,
        socks: +$('#socks').value,
      });
      toast('设置已保存');
      break;
    case 'cert':
      await rpc('reveal', { path: await rpc('certificate') });
      break;
    case 'revealRoot':
    case 'revealLogs':
      await rpc('reveal', { path: env.folder + (op === 'revealLogs' ? '/logs/' : '/') });
      break;
    case 'deviceLogs':
      modal('设备日志 · ' + key, `<pre>${e(await rpc('logs', { name: key }))}</pre>`, null, null, true);
      break;
    case 'licenses':
      modal(
        '组件与许可',
        `<p>本地运行引擎使用上游 QEMU、e2fsprogs、Device Tree Compiler、Python、mitmproxy 与 Pillow，图标来自 Lucide。组件许可可在应用包 Contents/Resources/Notices 中查看。</p><p class="mt">Android 系统镜像和 Platform Tools 按需从 Google 下载，受 Android SDK 许可约束。Android 13 采用 Google AOSP 内核，另从 ReDroid 公共仓库获取 ARM64 用户空间和图形组件，无需安装 Docker。调试系统仅用于测试，请勿登录敏感账号。</p>`,
      );
      break;
  }
}
window.addEventListener('resize', () => {
  if (page === 'capture') $('#records')?.onscroll?.();
});
document.addEventListener('click', async (a) => {
  const b = a.target.closest('[data-action]');
  if (!b || b.disabled) return;
  try {
    await action(b.dataset.action, b.dataset.key, b);
  } catch (err) {
    log(err.message);
    toast(err.message, true);
  }
});
document.addEventListener('change', async (a) => {
  const n = a.target.dataset.auto;
  if (n) {
    await rpc('autostart', { name: n, value: a.target.checked });
    await scan();
  }
});
document.addEventListener('keydown', (a) => {
  if ((a.metaKey || a.ctrlKey) && a.key === 'f') {
    a.preventDefault();
    $('.search input')?.focus();
  }
});
async function init() {
  $('#page').innerHTML = '<div class="empty">正在连接本地引擎…</div>';
  try {
    env = await rpc('state');
  } catch (err) {
    log(err.message);
    $('#page').innerHTML = empty(
      'circle-alert',
      '暂时无法连接本地引擎',
      err.message,
      btn('reconnect', '重新连接', 'refresh-cw', 'primary'),
    );
    return;
  }
  devices = env.devices;
  refreshImageFlags();
  go('devices');
  log('PacketEmu 本地引擎已连接');
  setInterval(() => scan().catch((err) => log(err.message)), 5200);
  void loadImages();
  models = await rpc('profiles');
  cards();
  if (
    !ready() ||
    devices.some((d) => !localFor(d.engine).includes(d.key) || (d.engine === 'google' && !env.sdk.emulator))
  ) {
    await repair();
  }
  await scan();
}
init().catch((err) => {
  log(err.message);
  toast(err.message, true);
});
