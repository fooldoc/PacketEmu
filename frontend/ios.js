'use strict';

let devicePlatform = 'android', iosQuery = '', iosGeneration = 0;
let iosInfo = { devices: [], runtimes: [], developer: '' };
const iosBusy = new Set(), iosBundles = new Map(), iosPorts = new Map();
const systemSource = '系统代理 · Mac 与模拟器';
let changingRoute = false;
function globalSwitch(id = '') {
  const active = !!env.iosRoute?.global;
  const title = active ? '关闭并还原 Mac 系统代理' : '让 Mac 和 iOS 模拟器中使用系统代理的应用接入抓包';
  return `<label class="globalSwitch" title="${title}">
    <input type="checkbox" role="switch" class="switch" data-global-capture="${e(id)}"
      ${active ? 'checked' : ''} ${changingRoute || (env.iosRoute && !active) ? 'disabled' : ''}>
    全局抓包</label>`;
}
function clearCaptureFilters() {
  selected = query = protocol = '';
  pausedRows = contentFilter = null;
  clearTimeout(contentTimer);
  favoritesOnly = false;
}
async function changeGlobalCapture(input) {
  const id = input.dataset.globalCapture;
  const enabled = input.checked;
  if (changingRoute) return;
  changingRoute = true;
  input.disabled = true;
  try {
    const route = await rpc('globalCapture', {enabled, confirmed: true});
    env.iosRoute = route;
    if (enabled) {
      clearCaptureFilters();
      origin = systemSource;
    } else if (origin === systemSource) origin = '';
    toast(enabled ? '全局抓包已开启 · ' + route.name : '已还原 Mac 系统代理');
  } catch (err) {
    input.checked = !!env.iosRoute?.global;
    toast(err.message, true);
    return;
  } finally {
    changingRoute = false;
    input.disabled = false;
    if (page === 'capture') capture();
  }
  if (id && $('#modal').open && input.isConnected) await iosCapture(id);
}

const platformTabs = () => tabs('platform', [['android', 'Android'], ['ios', 'iOS Simulator']], devicePlatform);
const engineTabs = () => tabs('engineTab', [
  ['qemu', ic('cpu', 16) + '独立 QEMU'],
  ['google', ic('layers', 16) + 'Android Emulator'],
  ['ios', ic('smartphone', 16) + 'iOS Simulator'],
], engineTab);

async function refreshIOS() {
  const generation = ++iosGeneration;
  try {
    const data = await rpc('iosList');
    if (generation !== iosGeneration) return;
    const unchanged = JSON.stringify(iosInfo) === JSON.stringify(data);
    iosInfo = data;
    env.iosAvailable = !!data.developer;
    if (unchanged && $('#iosList')?.querySelector('.iosCard') && !$('#iosList [data-busy]')) return;
    nav();
    renderIOS();
  } catch (error) {
    const panel = $('#iosList');
    if (generation === iosGeneration && panel)
      panel.innerHTML = empty('circle-alert', '无法读取模拟器', error.message, btn('iosConfigure','选择 Xcode'));
  }
}
function iosSourceLabel(key) {
  const device = iosInfo.devices.find((d) => 'iOS · ' + d.id === key);
  return device ? 'iOS · ' + device.name : key;
}
function iosHome(library = false) {
  $('#page').innerHTML = header(library ? '镜像仓库' : '虚拟设备',
    ib('iosRefresh','刷新设备和运行时','refresh-cw') +
    btn('iosNew', '新建 iOS 设备', 'plus', 'primary'), 'Apple Simulator') +
    (library ? `<div class="row engineBar">${engineTabs()}</div>` :
      `<div class="row">${platformTabs()}${search('iosQuery', '搜索 iPhone、iPad、系统版本或设备名称', iosQuery)}</div>`) +
    `<div class="row between"><span class="muted clip" id="iosStatus">正在读取 Xcode…</span>
    ${btn('iosConfigure', '选择 Xcode', 'folder', 'small ghost')}</div>
    <div id="iosList" class="scroll"></div>`;
  if (!library) $('#iosQuery').oninput = (event) => {
    iosQuery = event.target.value;
    renderIOS();
  };
  void refreshIOS();
}
function renderIOS() {
  const panel = $('#iosList');
  if (!panel) return;
  const { developer, devices, runtimes } = iosInfo;
  $('#iosStatus').textContent = developer ? `${runtimes.length} 个运行时 · ${devices.length} 台设备 · ${developer}` : '未检测到完整 Xcode';
  if (!runtimes.length) {
    panel.innerHTML = empty('smartphone', developer ? '尚无可用的 iOS 运行时' : '需要完整的 Xcode',
      '请在 Xcode 设置的 Components 中安装 iOS Simulator 运行时，然后刷新。',btn('iosRefresh','重新检测'));
    return;
  }
  if (page === 'images') {
    panel.innerHTML = runtimes.map((rt) => `<div class="panel pad row iosRuntime">${ic('layers', 24)}
      <div class="grow"><h2>${e(rt.name)}</h2><small>${rt.types.length} 款兼容机型 · 由 Xcode 管理</small></div>
      <span class="mint">已安装</span>${btn('iosNew','创建设备','plus','small',rt.id)}</div>`).join('') +
      '<p class="muted mt">如需其他系统版本，在 Xcode 设置的 Components 中安装后刷新即可。</p>';
    return;
  }
  const list = devices.filter((d) => [d.name,d.model,d.version,d.id].join(' ').toLowerCase().includes(iosQuery.toLowerCase()));
  if (!list.length) {
    panel.innerHTML = empty('smartphone','没有匹配的 iOS 设备','可新建设备或调整搜索。');
    return;
  }
  panel.innerHTML = '<div class="grid">' + list.map((d) => {
    const live = d.state === 'Booted', busy = iosBusy.has(d.id);
    const state = { Booted:'运行中', Shutdown:'已停止', Booting:'启动中', 'Shutting Down':'关机中' }[d.state];
    const disabled = busy || !['Shutdown','Booted'].includes(d.state) ? 'disabled' : '';
    return `<div class="device panel iosCard" ${busy ? 'data-busy="true"' : ''}><div class="hero"><div class="phone"></div>
      <span class="tag ${live ? 'good' : ''}"><i class="signal ${live ? 'on' : ''}"></i>${e(busy ? '处理中' : state || d.state)}</span>
      <div class="name clip" title="${e(d.name)}">${e(d.name)}</div><div class="sub">${e(d.version)}</div></div>
      <div class="pad"><div class="row between"><span class="clip">${e(d.model)}</span><small>${e(d.id.slice(0,8))}</small></div>
      <div class="row actionbar mt">${btn('iosBoot', live ? '设备窗口' : '启动设备', live ? 'monitor' : 'play','primary grow', d.id, disabled)}
      ${live ? btn('iosShutdown','停止','square','',d.id,disabled) : ''}${ib('iosManage','设备操作','ellipsis',d.id)}</div>
      <div class="row mt">${btn('iosInstall','安装 .app','upload','small ghost grow',d.id,!live ? 'disabled' : disabled)}
      ${btn('iosProxy','接入抓包','activity','small ghost grow',d.id,!live ? 'disabled' : disabled)}</div></div></div>`;
  }).join('') + '</div>';
}
async function newIOS(runtime, base) {
  const info = await rpc('iosList');
  iosInfo = info;
  if (!info.runtimes.length) {
    if ($('#modal').open) closeModal();
    selectLibrary('ios');
    go('images');
    return;
  }
  const title = base ? base.name + ' 副本' : 'iPhone ' + (info.devices.length + 1);
  modal('新建 iOS 模拟器', `<p class="muted">设备将同时出现在 Xcode 和 Apple Simulator 中，使用独立的数据目录。</p>
    ${field('设备名称', `<input id="iosName" maxlength="64" value="${e(title)}">`)}
    ${field('iOS 运行时', `<select id="iosRuntime">${info.runtimes.map((r) => opt(r.id,r.name,runtime)).join('')}</select>`)}
    ${field('设备机型', '<select id="iosModel"></select>')}
    <div class="mt">${toggle('iosBootNow', '创建后启动', !base)}</div>`, '创建', async () => {
    const boot = $('#iosBootNow').checked;
    const id = await rpc('iosCreate', {name: $('#iosName').value, runtime: $('#iosRuntime').value, model: $('#iosModel').value});
    closeModal();
    devicePlatform = 'ios';
    iosQuery = '';
    go('devices');
    if (boot) await runIOS('iosBoot', id);
  });
  const models = () => {
    const rt = info.runtimes.find((r) => r.id === $('#iosRuntime').value);
    $('#iosModel').innerHTML = rt.types.map((t) => opt(t.id,t.name,base?.type)).join('');
  };
  $('#iosRuntime').onchange = models;
  models();
}
async function runIOS(action, id, data = {}) {
  if (iosBusy.has(id)) return;
  iosBusy.add(id);
  renderIOS();
  try {
    const value = await rpc(action, { id, ...data });
    if (action === 'iosInstall') iosBundles.set(id, value);
    if (['iosShutdown','iosDelete'].includes(action)) {
      iosPorts.delete(id);
      if (env.iosRoute?.id === id) env.iosRoute = null;
    }
    toast(action === 'iosInstall' ? '已安装 ' + value : '操作完成');
  } finally {
    iosBusy.delete(id);
    await refreshIOS();
  }
}
async function iosAction(op, id) {
  const d = iosInfo.devices.find((r) => r.id === id);
  switch (op) {
    case 'iosRefresh': return refreshIOS();
    case 'iosConfigure': {
      const path = await rpc('pick', { kind:'xcode' });
      if (path) {
        iosInfo = await rpc('iosConfigure', {path});
        env.iosAvailable = true;
        nav();
        renderIOS();
      }
      return;
    }
    case 'iosNew': return newIOS(id);
    case 'iosClone': return newIOS(d.runtime,d);
    case 'iosBoot':
    case 'iosShutdown': return runIOS(op,id);
    case 'iosManage': {
      const off = d.state === 'Booted' ? '' : 'disabled';
      return modal(d.name, `<p class="mono select">${e(id)}</p><div class="column mt">
        ${btn('iosClone','使用相同机型再开一台','copy','',id)}
        ${btn('iosLaunch','按 Bundle ID 打开应用','play','',id,off)}
        ${btn('iosOpenURL','打开网址','globe','',id,off)}
        ${btn('iosTrust','安装 HTTPS 调试证书','shield-check','',id,off)}
        ${btn('iosDelete','删除设备','trash-2','danger',id,d.state === 'Shutdown' ? '' : 'disabled')}</div>`);
    }
    case 'iosInstall': {
      const path = await rpc('pick', {kind:'ios'});
      if (path) {
        await runIOS(op,id,{path});
        return iosAction('iosLaunch',id);
      }
      return;
    }
    case 'iosLaunch':
    case 'iosOpenURL': {
      const app = op === 'iosLaunch';
      return modal(app ? '打开模拟器应用' : '在模拟器中打开网址',
        field(app ? 'Bundle ID' : 'URL', `<input id="iosValue" spellcheck="false" value="${e(app ? iosBundles.get(id) : 'https://')}">`),
        '打开', async () => {
          await runIOS(op,id,{ [app ? 'bundle' : 'url']: $('#iosValue').value.trim() });
          closeModal();
        });
    }
    case 'iosDelete':
      if (!d || d.state !== 'Shutdown' || iosBusy.has(id)) throw Error('请先停止设备');
      return confirmDeviceDeletion(d.name, `将从 Xcode 和 Simulator 永久删除此设备及其数据。设备 ID 为 ${id}。`, async () => {
        await runIOS(op, id, { name: d.name });
        closeModal();
      });
    case 'iosProxy':
      return iosCapture(id);
    case 'iosTrust':
    case 'iosCertificate':
      return modal('安装 HTTPS 调试证书', `<p>仅将 PacketEmu 根证书添加到 ${e(d.name)}。请仅用于授权的测试设备。安装后重新打开测试应用。</p>`,
        '确认安装', async () => { await runIOS('iosTrust', id); if (op === 'iosTrust') closeModal(); else await iosCapture(id); });
    case 'iosTest':
    case 'iosSecureTest': {
      const button = $('[data-action="' + op + '"]');
      const status = $('#iosTestStatus');
      button.disabled = true;
      status.textContent = '正在模拟器内运行 URLSession…';
      $('#modalError').textContent = '';
      const secure = op === 'iosSecureTest';
      try {
        const system = !!env.iosRoute;
        const url = await rpc('iosProbe', {id, secure, system});
        status.textContent = (secure ? 'HTTPS' : 'HTTP') + ' 已通过 · ' + (system ? '系统代理' : '专用端口') + ' · ' + new URL(url).hostname;
        status.className = 'mint mt';
      } catch (error) {
        status.textContent = '';
        throw error;
      } finally {
        button.disabled = false;
      }
      return;
    }
    case 'iosRoute': {
      const services = await rpc('iosServices');
      if (!services.length) throw Error('没有可用网络服务');
      return modal('按域名接入系统代理', `<p>适用于使用系统代理的模拟器应用。只填写获准调试的完整域名。</p>
        ${field('Mac 网络服务', '<select id="iosService">' + services.map(s =>
          opt(s.id, s.name + (s.primary ? ' · 当前网络' : ''), services[0].id)).join('') + '</select>')}
        ${field('目标域名 · 逗号分隔，精确匹配', '<input id="iosHosts" spellcheck="false" placeholder="api.example.test, cdn.example.test">')}
        <p class="mt">确认后临时更改该网络的自动代理设置。Mac 和其他模拟器对这些域名的访问也会进入抓包，可能受调试规则和证书信任影响。已有代理启用时不会覆盖。</p>
        <p class="muted mt">停止抓包或正常退出时还原设置。若系统请求网络配置权限，请在系统窗口确认。</p>`,
        '确认启用', async () => {
          env.iosRoute = await rpc('iosRoute', {id, service: $('#iosService').value, hosts: $('#iosHosts').value, confirmed:true});
          await iosCapture(id);
        });
    }
    case 'iosDisconnect':
      await rpc(op);
      env.iosRoute = null;
      if (origin === systemSource) origin = '';
      if (id) await iosCapture(id);
      else if (page === 'capture') capture();
      return;
  }
}
async function iosCapture(id) {
  const d = iosInfo.devices.find((item) => item.id === id);
  if (!d) throw Error('请先刷新模拟器列表');
  const port = await rpc('iosProxy', {id});
  iosPorts.set(id, port);
  const route = env.iosRoute;
  const system = !!route;
  modal('iOS 抓包 · ' + d.name, `<div class="row between"><b>专用端口</b>
    <code class="select mint">127.0.0.1:${port}</code></div>
    <p class="muted mt">支持自定义代理的应用可把 HTTP 和 HTTPS 代理设为此地址。停止抓包后需重新获取端口。</p>
    <div class="sep"></div>
    <div class="row between">${globalSwitch(id)}
      ${route?.global ? `<span class="mint">${e(route.name)} · 已接入</span>` :
        route ? btn('iosDisconnect','还原系统代理','square','small danger',id) : btn('iosRoute','按域名接入','globe','small',id)}</div>
    <p class="muted mt">${route?.global ? '已接入 Mac 和模拟器的系统代理流量。关闭开关或停止抓包后自动还原。请重新打开要调试的应用。' :
      route ? e(route.name + ' · ' + route.hosts.join('、')) + '。还原系统代理后可开启全局抓包。' :
      '全局抓包无需填写域名。Mac 和 iOS 模拟器中遵循系统代理的应用都会接入，可能受证书和调试规则影响。仅在授权环境中开启。'}</p>
    <div class="sep"></div>
    <div class="row wrap">${btn('iosCertificate','安装 HTTPS 证书','shield-check','small',id)}
      ${btn('iosTest','测试 HTTP','activity','small',id)}${btn('iosSecureTest','测试 HTTPS','activity','small',id)}</div>
    <p id="iosTestStatus" role="status" class="muted mt">测试将通过${system ? '系统代理' : '专用端口'}从模拟器请求本地测试页。HTTPS 需先安装证书。</p>`,
    '查看抓包', () => {
      closeModal();
      clearCaptureFilters();
      origin = system ? systemSource : 'iOS · ' + id;
      source = 'proxy';
      go('capture');
    });
}
