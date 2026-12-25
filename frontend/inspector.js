'use strict';

// Keep only presentation state here. The bounded recorder owns the actual bodies.
let flowLayout = 'list',
  treeDefault = null,
  revealFlow = false;
const branchState = new Map(),
  openRequests = new Map();
let visibleIds = new Set(),
  detailGeneration = 0;

function splitEndpoint(row) {
  const match = /^(https?):\/\/([^/?#]+)([^?#]*)/i.exec(row.url || '');
  const root = match
    ? match[1].toLowerCase() + '://' + match[2].replace(/^.*@/, '').toLowerCase()
    : row.protocol + ' · ' + (row.host || row.source || '其他');
  // Never decode a slash inside a segment or mix distinct methods/ports.
  const path = match ? match[3] || '/' : (row.path || '/').split('?')[0];
  const parts = path.replace(/^\//, '').split('/');
  // A URL with thousands of slashes must not create thousands of levels.
  if (parts.length > 17) parts.push(parts.splice(16).join('/'));
  return { root, parts };
}
function querySuffix(row) {
  return (row.url || '').match(/\?[^#]+/)?.[0] || '';
}
function groupEndpoints(list) {
  const roots = new Map();
  let endpoints = 0;
  for (const row of list) {
    const { root, parts } = splitEndpoint(row);
    const name = parts.pop() || '/';
    let siblings = roots;
    let key = '';
    for (const [depth, label] of [root, ...parts].entries()) {
      key += '/' + label;
      if (!siblings.has(key))
        siblings.set(key, { key, label: label || '/', depth, count: 0, children: new Map() });
      const node = siblings.get(key);
      node.count++;
      node.active ||= row.id === focusId;
      siblings = node.children;
    }
    key += '?' + row.method + ' ' + name;
    if (!siblings.has(key)) {
      siblings.set(key, { key, label: name, depth: parts.length + 1, items: [] });
      endpoints++;
    }
    const group = siblings.get(key);
    group.items.push(row);
    group.active ||= row.id === focusId;
  }
  return { roots, endpoints };
}
function flattenEndpoints(nodes, result = []) {
  for (const n of nodes.values()) {
    if (n.items?.length === 1) {
      result.push({ row: n.items[0], label: n.label, depth: n.depth });
      continue;
    }
    if (revealFlow && n.active) branchState.set(n.key, true);
    const expanded = branchState.get(n.key) ?? treeDefault ?? !!n.children;
    result.push({ ...n, expanded });
    if (!expanded) continue;
    if (n.children) flattenEndpoints(n.children, result);
    else for (const row of n.items) result.push({ row, depth: n.depth + 1, instance: true });
  }
  return result;
}
function treeLine(n) {
  const indent = `style="padding-left:${8 + Math.min(n.depth, 10) * 13}px"`;
  if (n.row) {
    const r = n.row,
      error = r.phase === 'error';
    const param = querySuffix(r);
    const label = n.instance ? clock(r.ts) + ' · ' + r.source + (param ? '  ' + param : '') : n.label + param;
    const status =
      r.status || (error ? '失败' : r.phase === 'tunnel' ? '直通' : r.phase === 'pending' ? '…' : '—');
    const html = `<b class="mono ${methodStyle(r.method)}">${e(r.method)}</b><span class="clip grow">${e(label)}</span>
      <span class="code ${error || r.status >= 400 ? 'bad' : r.status ? 'mint' : ''}">${e(status)}</span>
      <span class="latency">${r.duration == null ? '—' : e(r.duration) + ' ms'}</span>`;
    return btn(
      'row',
      html,
      '',
      'treeLine hit' + (focusId === r.id ? ' chosen' : ''),
      r.id,
      `${indent} title="${e(r.url)} · ${e(r.source)} · ${clock(r.ts)}"`,
    );
  }
  const heading = n.items
    ? `<b class="mono ${methodStyle(n.items[0].method)}">${e(n.items[0].method)}</b>`
    : ic(n.depth ? 'folder' : 'globe', 15);
  return btn(
    'branch',
    ic(n.expanded ? 'chevron-down' : 'chevron-right', 13) +
      heading +
      `<span class="clip grow">${e(n.label)}</span><span class="quantity">${n.count || n.items.length}</span>`,
    '',
    'treeLine ' + (n.depth ? 'folderRow' : 'rootRow') + (n.active && !n.expanded ? ' ancestor' : ''),
    n.key,
    `${indent} aria-expanded="${n.expanded}" title="${e(n.label)}"`,
  );
}
function foldButtons(op) {
  return btn(op, '全部展开', '', '', 'expand') + btn(op, '全部折叠', '', '', 'collapse');
}
function drawTree(el, list) {
  const { roots, endpoints } = groupEndpoints(list);
  const lines = flattenEndpoints(roots);
  const header = $('#flowHeader');
  const summary = `${roots.size} 个主机 · ${endpoints} 个接口`;
  if (!$('#treeCount')?.textContent)
    header.innerHTML = `<div class="foldbar"><span class="grow clip" id="treeCount"></span>${foldButtons('foldTree')}</div>`;
  $('#treeCount').textContent = summary;
  if (!list.length) return;
  const h = 33;
  const draw = (top) => {
    const start = Math.max(0, Math.floor(top / h) - 6);
    const end = Math.min(lines.length, start + Math.ceil(el.clientHeight / h) + 14);
    el.innerHTML =
      `<div style="height:${start * h}px"></div>` +
      lines.slice(start, end).map(treeLine).join('') +
      `<div style="height:${(lines.length - end) * h}px"></div>`;
  };
  let offset = Math.min(el.scrollTop, Math.max(0, lines.length * h - el.clientHeight));
  if (revealFlow && focusId) {
    const i = lines.findIndex((n) => n.row?.id === focusId);
    if (i >= 0) offset = Math.max(0, i * h - el.clientHeight / 2);
  }
  revealFlow = false;
  draw(offset);
  el.scrollTop = offset;
  el.onscroll = () => draw(el.scrollTop);
}

function requestState(id) {
  if (!openRequests.has(id)) openRequests.set(id, { side: null, part: 'pretty', folds: {}, scroll: 0 });
  return openRequests.get(id);
}
function saveRequest() {
  if (!current || !openRequests.has(current.id)) return;
  Object.assign(openRequests.get(current.id), {
    side: tab,
    part: contentTab,
    scroll: $('#detail')?.scrollTop || 0,
  });
}
function renderRequestTabs() {
  const strip = $('#requestTabs');
  if (!strip) return;
  const ids = [...openRequests.keys()].filter((k) => visibleIds.has(k) && rows.has(k));
  const signature = JSON.stringify([focusId, ids]);
  if (strip.dataset?.signature === signature) return;
  if (strip.dataset) strip.dataset.signature = signature;
  const occurrences = new Map();
  strip.innerHTML = ids
    .map((id) => {
      const r = rows.get(id);
      const title = (splitEndpoint(r).parts.pop() || r.host) + querySuffix(r);
      const key = r.method + ' ' + title;
      const count = (occurrences.get(key) || 0) + 1;
      occurrences.set(key, count);
      const label = count === 1 ? title : '#' + count + ' ' + title;
      const text = `<b class="mono ${methodStyle(r.method)}">${e(r.method)}</b><span class="clip">${e(label)}</span>`;
      return `<span class="reqTab ${id === focusId ? 'active' : ''}">${btn(
        'switchRequest',
        text,
        '',
        '',
        id,
        `title="${e(r.url)} · ${clock(r.ts)} · ${e(r.source)}"`,
      )}${ib('closeRequest', '关闭标签 ' + label, 'x', id)}</span>`;
    })
    .join('');
  strip.querySelector?.('.active')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
}
async function closeRequest(id) {
  const ids = [...openRequests.keys()].filter((k) => visibleIds.has(k) && rows.has(k));
  const index = ids.indexOf(id);
  openRequests.delete(id);
  if (focusId !== id) return renderRequestTabs();
  const other = ids[index + 1] || ids[index - 1];
  if (other) {
    revealFlow = true;
    return details(other);
  }
  current = null;
  focusId = '';
  renderRows();
  detailPane();
}

async function copyCurl() {
  const d = current;
  if (!d || d.curlError) return toast(d?.curlError || '请先选择请求', true);
  const copy = async () => {
    const text = await rpc('curl', { id: d.id });
    await rpc('copy', { text });
    toast('已复制完整 cURL 请求 · 仅供本机调试');
  };
  if (
    d.request.headers.some(([k]) => /cookie|authorization|api[-_]?key|token|secret|session/i.test(k)) ||
    /[?&][^=&]*(token|key|session|secret|password)[^=&]*=|^https?:\/\/[^/]*@/i.test(d.url) ||
    /(?:password|secret|access[_-]?token|auth[_-]?token)["']?\s*[:=]/i.test(d.request.body || '')
  ) {
    modal(
      '复制完整 cURL 请求',
      '<p>该请求包含身份信息。命令会把原始请求头、参数和正文写入系统剪贴板，请勿分享给他人。</p>',
      '确认复制',
      async () => {
        await copy();
        closeModal();
      },
    );
  } else await copy();
}
// Validate first, then keep original tokens so large integers, repeated keys
// and escaped strings are not rounded, merged or re-serialized by the viewer.
function jsonNodes(text) {
  JSON.parse(text);
  const nodes = [],
    parents = [];
  let key = '';
  for (const match of text.matchAll(/"(?:\\.|[^"\\])*"\s*:?|[^\s,\[\]{}:]+|[\[\]{}]/g)) {
    const value = match[0].trimEnd();
    if (value.endsWith(':')) {
      key = value.slice(0, -1).trimEnd();
      continue;
    }
    if (value === '}' || value === ']') {
      parents.pop().end = nodes.length;
      continue;
    }
    const parent = parents.at(-1);
    if (parent?.value === '[') key = '[' + parent.count + ']';
    if (parent) parent.count++;
    const node = { value, key, depth: parents.length, count: 0, id: nodes.length };
    nodes.push(node);
    if (value === '{' || value === '[') parents.push(node);
    key = '';
  }
  return nodes;
}
function jsonState() {
  const state = requestState(current.id);
  return (state.folds[tab] ??= { all: null, flipped: new Set(), limit: 500 });
}
function jsonView(raw) {
  let nodes;
  try {
    nodes = jsonNodes(raw);
  } catch {
    return '<p class="muted">当前正文不是完整 JSON，可切换到「原文」查看。</p>';
  }
  const state = jsonState();
  const lines = [];
  let i = 0;
  while (i < nodes.length && lines.length < state.limit) {
    const n = nodes[i++];
    const label = n.key ? `<span class="jkey">${e(n.key)}</span><span class="dim">: </span>` : '';
    const indent = `style="padding-left:${8 + Math.min(20, n.depth) * 16}px"`;
    if (n.end) {
      const expanded = (state.all ?? n.depth < 2) !== state.flipped.has(n.id);
      const symbol = n.value === '[' ? '[]' : '{}';
      const summary = `${label}<span class="jbracket">${symbol}</span> <span class="tiny">${n.count} 项</span>`;
      lines.push(
        n.count
          ? btn(
              'jsonNode',
              summary,
              expanded ? 'chevron-down' : 'chevron-right',
              'jline',
              n.id,
              `${indent} aria-expanded="${expanded}"`,
            )
          : `<div class="jline" ${indent}><i></i>${summary}</div>`,
      );
      if (!expanded) i = n.end;
    } else {
      const cls = n.value.startsWith('"') ? 'mint' : /^[-0-9]/.test(n.value) ? 'gold' : 'violet';
      lines.push(
        `<div class="jline select" ${indent}><i></i>${label}<span class="${cls}">${e(n.value)}</span></div>`,
      );
    }
  }
  const more = i < nodes.length ? btn('jsonMore', '继续显示', '', 'small ghost') : '';
  return `<div class="foldbar jsonbar"><span class="grow">JSON · ${nodes.length} 个节点</span>${foldButtons('foldJson')}</div>
    <div class="jsonTree">${lines.join('')}${more}</div>`;
}
function updateJson(op, key) {
  if (!current || contentTab !== 'json') return;
  const state = jsonState();
  if (op === 'jsonNode') {
    if (!state.flipped.delete(+key)) state.flipped.add(+key);
  } else if (op === 'jsonMore') state.limit += 500;
  else {
    state.flipped.clear();
    state.all = key === 'expand';
    state.limit = 500;
  }
  const el = $('#bodyDetail');
  const scroll = $('#detail').scrollTop,
    left = el.querySelector?.('.jsonTree')?.scrollLeft || 0;
  el.innerHTML = jsonView(current[tab]?.body || '');
  const tree = el.querySelector?.('.jsonTree');
  if (tree) tree.scrollLeft = left;
  $('#detail').scrollTop = scroll;
}
