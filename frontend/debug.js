'use strict';

const ruleNames = { remote: 'Map Remote', local: 'Map Local', break: 'Break' };
const ruleDescriptions = {
  remote: '将请求转发到指定地址',
  local: '直接返回自定义内容，不访问原站',
  break: '暂停命中的请求或响应，可编辑后继续',
};
const breaks = new Map();
const ruleGroup = (kind) => env.rules?.[kind] || { enabled: false, items: [] };
const ruleCount = (kind) => ruleGroup(kind).items.filter((r) => r.enabled).length;
function ruleSettings() {
  return Object.entries(ruleNames).map(([kind, name]) =>
    `<div class="row ruleSetting">${toggle('rule-' + kind, name, ruleGroup(kind).enabled, `data-global="${kind}"`)}
      <small class="grow">${ruleDescriptions[kind]}</small>
      ${btn('rules', '配置 · ' + ruleCount(kind), '', 'small', kind)}</div>`).join('');
}
function ruleTitle(loc) {
  return (loc.scheme ? loc.scheme + '://' : '') + loc.host + (loc.port ? ':' + loc.port : '') +
    (loc.path || '') + (loc.query ? '?' + loc.query : '');
}
function ruleList(kind) {
  const group = ruleGroup(kind);
  const rows = group.items.map((item, index) => {
    const title = (item.method || '全部') + ' ' + ruleTitle(item.from);
    const target = kind === 'remote' ? '→ ' + ruleTitle(item.to) :
      kind === 'local' ? `${item.status} · ${item.mime}` :
      { request: '请求前', response: '响应后', both: '请求和响应' }[item.phase];
    const key = kind + ':' + index;
    return `<div class="row ruleItem">
      ${toggle('enabled-' + index, '', item.enabled, `data-rule="${key}" aria-label="启用此规则"`)}
      <div class="grow"><div class="clip mono" title="${e(title)}">${e(title)}</div><div class="clip muted">${e(target)}</div></div>
      ${index ? ib('ruleUp', '上移', 'chevron-up', key) : ''}
      ${ib('editRule', '编辑规则', 'pencil-line', key)}${ib('deleteRule', '删除规则', 'trash-2', key)}</div>`;
  }).join('');
  modal('代理规则', `<div class="row between">${tabs('rules', Object.entries(ruleNames), kind)}
      ${toggle('groupEnabled', '启用 ' + ruleNames[kind], group.enabled, `data-global="${kind}"`)}</div>
    <div class="row between mt"><small>${ruleDescriptions[kind]}。按顺序首条命中生效，本地映射优先。</small>
      ${btn('editRule', '新增规则', 'plus', 'small primary', kind)}</div>
    <div class="ruleList mt">${rows || '<p class="muted">暂无规则。可在抓包列表中右击请求，自动填写匹配条件。</p>'}</div>`,
    null, null, true);
}
async function changeGroup(kind, update) {
  const group = JSON.parse(JSON.stringify(ruleGroup(kind)));
  update(group);
  env.rules = await rpc('saveRules', { config: { ...env.rules, [kind]: group } });
  const global = $('#rule-' + kind);
  if (global) global.checked = env.rules[kind].enabled;
  const count = $('#page [data-action="rules"][data-key="' + kind + '"]');
  if (count) count.textContent = '配置 · ' + ruleCount(kind);
  updateDebugStatus();
}
function ruleLocation(prefix, loc = {}) {
  const target = prefix === 'to';
  const input = (key, placeholder) =>
    `<input id="${prefix}-${key}" value="${e(loc[key])}" placeholder="${placeholder}" spellcheck="false">`;
  return `<div class="ruleLocation">
    ${field('协议', `<select id="${prefix}-scheme">${['','https','http'].map((k) =>
      opt(k, k || (target ? '原协议' : '任意'), loc.scheme || '')).join('')}</select>`)}
    ${field('主机', input('host', target ? '沿用原主机' : 'api.example.test'))}
    ${field('端口', input('port', target ? '默认' : '任意'))}
    ${field('路径', input('path', target ? '沿用原路径' : '留空匹配全部，支持 /api/*'))}
    ${field('查询参数', input('query', target ? '沿用原参数' : '留空匹配任意参数'))}</div>`;
}
function readLocation(prefix) {
  return Object.fromEntries(['scheme','host','port','path','query'].map((k) => [k, $('#' + prefix + '-' + k).value]));
}
function bodyDraft(part) {
  const binary = part.encoding === 'base64';
  const mime = part.headers?.find(([k]) => k.toLowerCase() === 'content-type')?.[1];
  const raw = part.body || '';
  return { body: binary ? raw : format(raw), encoding: binary ? 'base64' : 'text',
    mime: mime || (binary ? 'application/octet-stream' : 'application/json; charset=utf-8') };
}
function ruleDraft(d) {
  if (!d) return {};
  const url = new URL(d.url);
  const response = d.response || {};
  const request = d.request || {};
  const fallback = !response.body && !response.truncated && request.body && !request.truncated && request.encoding !== 'base64';
  const part = fallback ? request : response;
  return {
    method: d.method, from: { scheme: url.protocol.slice(0, -1), host: url.hostname,
      port: url.port || (url.protocol === 'https:' ? '443' : '80'), path: url.pathname, query: url.search.slice(1) },
    status: d.status || 200, ...bodyDraft(part),
    hint: response.truncated ? '响应已截断，请补全正文后保存' :
      fallback ? '没有响应正文，已填入请求文本' : !part.body ? '该记录没有正文' :
      part.encoding === 'base64' ? '已填入二进制响应' : '已填入选中记录的响应',
    truncated: !!response.truncated,
  };
}
function editRule(kind, index, d) {
  const creating = index == null;
  const item = creating ? ruleDraft(d) : ruleGroup(kind).items[index];
  const both = kind === 'local' && d?.response?.body && d.request?.body && !d.request.truncated;
  const extra = kind === 'remote' ?
    `<div class="sep"></div><b>To · 转发目标</b>${ruleLocation('to', item.to)}
     <div class="row mt">${toggle('preserveHost', '保留原 Host 请求头', item.preserve)}</div>
     <p class="muted mt">跨站转发会移除常见认证头。查询参数、自定义头和正文仍会发往目标，仅填写可信测试地址。</p>` :
    kind === 'local' ?
    `<div class="row localMeta">${field('状态码', `<input type="number" min="200" max="599" id="localStatus" value="${e(item.status || 200)}">`)}
     ${field('Content-Type', `<input id="localMime" value="${e(item.mime || 'application/json; charset=utf-8')}">`)}</div>
     <div class="row mt localTools"><b>响应正文</b>
     ${both ? '<select id="localSource" aria-label="预填来源"><option value="response">原响应</option><option value="request">原请求</option></select>' : ''}
     <small id="localHint" class="grow ${item.truncated ? 'bad' : ''}">${e(item.hint)}</small>
     <select id="localEncoding" aria-label="正文编码">${opt('text','文本',item.encoding)}${opt('base64','Base64',item.encoding)}</select>
     ${btn('expandBody', '大窗口编辑', 'pencil-line', 'small')}</div>
     <textarea id="localBody" spellcheck="false" placeholder="直接填写 JSON 或文本"></textarea>` :
    field('断点阶段', `<select id="breakPhase">${[['request','发送请求前'],['response','返回响应前'],['both','请求和响应']].map(([k,v]) =>
      opt(k,v,item.phase || 'both')).join('')}</select>`) +
    '<p class="muted mt">断点只暂停命中的记录，最长等待 120 秒。流式内容直接放行。</p>';
  modal((creating ? '新增 ' : '编辑 ') + ruleNames[kind], `<div class="ruleEditor">
    <div class="row"><b class="grow">From · 匹配来源</b><small>方法</small>
    <input id="ruleMethod" placeholder="全部" value="${e(item.method)}">
    ${toggle('caseSensitive','区分大小写',item.sensitive !== false)}</div>
    ${ruleLocation('from', item.from)}${extra}
    <div class="row mt">${toggle('itemEnabled','启用此规则',item.enabled !== false)}
    ${toggle('enableGroup','启用 ' + ruleNames[kind],ruleGroup(kind).enabled)}
    <span class="grow"></span><small>规则在本机保存，注意移除敏感数据</small></div></div>`,
    '保存', async () => {
      const rule = { from: readLocation('from'), method: $('#ruleMethod').value.trim(),
        enabled: $('#itemEnabled').checked, sensitive: $('#caseSensitive').checked };
      if (kind === 'remote') Object.assign(rule, { to: readLocation('to'), preserve: $('#preserveHost').checked });
      if (kind === 'local') {
        const body = $('#localBody').value;
        if (item.truncated && (!both || $('#localSource').value === 'response') && body === item.body) throw Error('响应已截断，请补全或替换正文后保存');
        Object.assign(rule, { status: $('#localStatus').value, mime: $('#localMime').value,
          body, encoding: $('#localEncoding').value });
      }
      if (kind === 'break') rule.phase = $('#breakPhase').value;
      await changeGroup(kind, (group) => {
        group.enabled = $('#enableGroup').checked;
        if (creating) group.items.unshift(rule);
        else group.items[index] = rule;
      });
      ruleList(kind);
    }, true);
  if (kind === 'local') $('#localBody').value = item.body ?? '';
  if (both) {
    const drafts = { response: { ...item }, request: bodyDraft(d.request) };
    let previous = 'response';
    $('#localSource').onchange = (event) => {
      const next = event.target.value;
      for (const [field, key] of [['#localBody','body'],['#localEncoding','encoding'],['#localMime','mime']]) {
        drafts[previous][key] = $(field).value;
        $(field).value = drafts[next][key];
      }
      $('#localHint').textContent = drafts[next].hint || '已填入选中记录的请求';
      previous = next;
    };
  }
}
function updateDebugStatus() {
  const badge = $('#debugRules');
  const num = Object.keys(ruleNames).filter((k) => ruleGroup(k).enabled).length;
  if (badge) badge.textContent = num ? '规则 · ' + num : '规则';
  const button = $('#breakQueue');
  if (button) {
    button.hidden = !breaks.size;
    button.textContent = '断点 · ' + breaks.size;
  }
}
function breakpointEvent(item, resolved) {
  if (resolved) {
    breaks.delete(item);
    if ($('#activeBreak')?.dataset.token === item) closeModal();
  } else breaks.set(item.token, item);
  updateDebugStatus();
  if (breaks.size && !$('#modal').open) showBreakpoint();
}
function showBreakpoint() {
  const item = breaks.values().next().value;
  if (!item) return;
  const request = item.phase === 'request';
  const headers = item.headers.map(([k,v]) => k + ': ' + v).join('\n');
  modal('Break · ' + (request ? '请求' : '响应') + ' · ' + item.source,
    `<div id="activeBreak" data-token="${item.token}"><div class="mono select url">${e(item.method)} ${e(item.url)}</div>
     ${request ? field('路径及查询参数', `<input id="bpPath" value="${e(item.path)}">`) :
       field('状态码', `<input type="number" id="bpStatus" value="${item.status}">`)}
     ${field('Headers · 每行一个字段', '<textarea id="bpHeaders" spellcheck="false"></textarea>')}
     ${item.body == null ? '<p class="muted mt">二进制或过大的正文仅原样传递</p>' :
        field('正文', '<textarea id="bpBody" spellcheck="false"></textarea>')}
     <p class="muted mt">关闭窗口后仍会暂停，可在抓包页继续处理。120 秒后自动放行。</p></div>`,
    '继续', async () => {
      const edit = {};
      if (request && $('#bpPath').value !== item.path) edit.path = $('#bpPath').value;
      if (!request && +$('#bpStatus').value !== item.status) edit.status = +$('#bpStatus').value;
      if ($('#bpHeaders').value !== headers)
        edit.headers = parseHeaders($('#bpHeaders').value).map((h) => [h.key, h.data]);
      if (item.body != null && $('#bpBody').value !== originalBody) edit.body = $('#bpBody').value;
      await rpc('resumeBreak', { token: item.token, edit });
    }, true, btn('dropBreak', '中止', 'x', 'danger', item.token) +
      btn('passBreak', '原样放行', '', 'ghost', item.token));
  $('#bpHeaders').value = headers;
  if (item.body != null) $('#bpBody').value = item.body;
  const originalBody = $('#bpBody')?.value;
}
function contextMenu(ev) {
  if (page !== 'capture' || $('#modal').open) return;
  const el = ev.target;
  if (el.closest('input,textarea')) return;
  ev.preventDefault();
  $('#requestMenu')?.remove();
  const row = el.closest('[data-action="row"],[data-action="switchRequest"]');
  const id = row?.dataset.key || (el.closest('#detail') && current?.id);
  const r = rows.get(id);
  if (!r) return;
  const menu = document.createElement('div');
  menu.id = 'requestMenu';
  menu.setAttribute('role', 'menu');
  const op = (name, title) => btn(name, title, '', '', id);
  menu.innerHTML = `<div class="tiny clip">${e(r.method)} · ${e(r.host)}</div>` +
    (['HTTP','HTTPS'].includes(r.protocol) ?
      op('repeat','重载 · 重新请求') + '<hr>' + op('mapRemote','Map Remote…') + op('mapLocal','Map Local…') +
      op('breakRule','Break · 添加断点…') + '<hr>' : '') +
    op('favorite', isFavorite(r) ? '取消收藏' : '收藏这条请求');
  document.body.append(menu);
  menu.style.left = Math.max(4, Math.min(ev.clientX, window.innerWidth - menu.offsetWidth - 6)) + 'px';
  menu.style.top = Math.max(4, Math.min(ev.clientY, window.innerHeight - menu.offsetHeight - 6)) + 'px';
}
document.addEventListener('contextmenu', contextMenu);
document.addEventListener('pointerdown', (ev) => {
  if (!ev.target.closest('#requestMenu')) $('#requestMenu')?.remove();
});
document.addEventListener('keydown', (ev) => {
  if (ev.key === 'Escape') $('#requestMenu')?.remove();
});
document.addEventListener('change', async (ev) => {
  const field = ev.target;
  const key = field.dataset.global || field.dataset.rule;
  if (!key) return;
  const [kind, index] = key.split(':');
  field.disabled = true;
  try {
    await changeGroup(kind, (group) => {
      if (index == null) group.enabled = field.checked;
      else group.items[index].enabled = field.checked;
    });
    if (index != null) ruleList(kind);
  } catch (err) {
    field.checked = !field.checked;
    toast(err.message, true);
  } finally {
    field.disabled = false;
  }
});
async function debugAction(op, key) {
  const [kind, index] = (key || '').split(':');
  switch (op) {
    case 'rules': return ruleList(kind || 'remote');
    case 'editRule': return editRule(kind, index);
    case 'ruleUp':
      await changeGroup(kind, ({ items }) => items.splice(index - 1, 0, ...items.splice(+index, 1)));
      return ruleList(kind);
    case 'deleteRule':
      return modal('删除规则', `<p class="select url">${e(ruleTitle(ruleGroup(kind).items[index].from))}</p>`,
        '确认删除', async () => {
          await changeGroup(kind, ({ items }) => items.splice(+index, 1));
          ruleList(kind);
        });
    case 'mapRemote':
    case 'mapLocal':
    case 'breakRule':
      return editRule({ mapRemote:'remote', mapLocal:'local', breakRule:'break' }[op], null,
        await rpc('detail', { id: key }));
    case 'expandBody': {
      const area = $('#localBody');
      const expanded = $('#modal').classList.toggle('bodyExpanded');
      $('[data-action="expandBody"]').textContent = expanded ? '完成编辑' : '大窗口编辑';
      area.focus();
      break;
    }
    case 'breakQueue': return showBreakpoint();
    case 'passBreak':
    case 'dropBreak': return rpc('resumeBreak', { token: key, drop: op === 'dropBreak' });
    case 'repeat': {
      const row = rows.get(key);
      if (!row) throw Error('该记录已清除');
      const repeat = async () => {
        const status = await rpc('repeat', { id: key });
        toast('重新请求完成 · HTTP ' + status);
      };
      if (['GET','HEAD','OPTIONS'].includes(row.method)) return repeat();
      modal('重新请求', `<p class="url select">${e(row.method)} ${e(row.url)}</p>
        <p class="muted">将再次执行请求，可能产生实际操作。常见认证头已移除。</p>`,
        '确认重发', () => { closeModal(); return repeat(); });
    }
  }
}
