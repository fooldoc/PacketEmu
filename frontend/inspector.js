'use strict';

// Keep only presentation state here. The bounded recorder owns the actual bodies.
let flowLayout = 'list',
  revealFlow = false,
  favoritesOnly = false,
  contentFilter = null,
  contentTimer;
const openRequests = new Map();
const mainTree = { branches: new Map(), expanded: null };
const flowTree = () => contentFilter?.tree ?? mainTree;
let visibleIds = new Set(),
  detailGeneration = 0;

const favoriteIds = new Set();
const isFavorite = (r) => favoriteIds.has(r.id);
const starMark = (r) => isFavorite(r) ? `<span class="starMark">${ic('star', 12)}</span>` : '';
function starButton(op, label, active) {
  const title = op === 'favorite' ? (active ? '取消收藏请求' : '收藏请求') : '只看收藏请求';
  return btn(
    op, label, 'star', 'icon starButton', '',
    `title="${title}" aria-label="${title}" aria-pressed="${!!active}"`,
  );
}

function setContentQuery(value) {
  clearTimeout(contentTimer);
  if (value === (contentFilter?.query ?? '')) return;
  contentFilter = value ? {
    query: value, hits: new WeakMap(), find: new WeakMap(),
    tree: { branches: new Map(), expanded: true },
  } : null;
  renderRows();
  if (!value) detailPane();
}
function bindContentSearch() {
  const input = $('#qcontent');
  input.maxLength = 512;
  input.title = '搜索当前记录的请求和响应正文、Headers、URL 参数，按 Esc 清空';
  const change = () => {
    clearTimeout(contentTimer);
    if (!input.value) setContentQuery('');
    else contentTimer = setTimeout(() => setContentQuery(input.value), 180);
  };
  input.oninput = (event) => {
    if (!event.isComposing) change();
  };
  input.oncompositionend = change;
  input.onkeydown = (event) => {
    if (event.isComposing) return;
    if (event.key === 'Escape') input.value = '';
    else if (event.key !== 'Enter') return;
    event.preventDefault();
    setContentQuery(input.value);
  };
}

// Each update replaces its summary object. Cache both hits and misses against
// that object, so only new or changed rows need another pass through the worker.
async function searchContent(filter, batch) {
  filter.busy = true;
  try {
    const result = await rpc('searchContent', { query: filter.query, ids: batch.map((r) => r.id) });
    if (filter !== contentFilter) return;
    for (const r of batch) filter.hits.set(r, result[r.id] ?? null);
  } catch (err) {
    if (filter !== contentFilter) return;
    if ($('#qcontent')) $('#qcontent').value = '';
    setContentQuery('');
    toast(err.message, true);
    return;
  } finally {
    filter.busy = false;
  }
  renderRows();
}
function hitPreview(row, compact = false) {
  const hit = contentFilter?.hits.get(row);
  if (!hit) return '';
  const label = hit.part === 'params' ? '参数' :
    (hit.side === 'request' ? '请求' : '响应') + (hit.part === 'headers' ? '头' : '');
  const preview = `<mark>${e(hit.match)}</mark>`;
  return `<span class="clip hitPreview">${label} · ${compact ? preview : e(hit.before) + preview + e(hit.after)}</span>`;
}
function revealContentHit() {
  if (!current || !contentFilter) return false;
  const hit = contentFilter.hits.get((pausedRows ?? rows).get(current.id));
  const state = requestState(current.id);
  if (!hit || contentFilter.find.has(state)) return false;
  tab = hit.side;
  contentTab = hit.part;
  if (hit.part === 'raw' && format(current[tab]?.body || '').includes(hit.match)) contentTab = 'pretty';
  contentFilter.find.set(state, { query: contentFilter.query, index: 0, count: 0 });
  return true;
}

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
    const tree = flowTree();
    if (revealFlow && n.active) tree.branches.set(n.key, true);
    const expanded = tree.branches.get(n.key) ?? tree.expanded ?? !!n.children;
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
    const label = n.instance ? clock(r.ts) + ' · ' + iosSourceLabel(r.source) + (param ? '  ' + param : '') : n.label + param;
    const status =
      r.status || (error ? '失败' : r.phase === 'tunnel' ? '直通' : r.phase === 'pending' ? '…' : '—');
    const html = `${starMark(r)}<b class="mono ${methodStyle(r.method)}">${e(r.method)}</b><span class="clip grow">${e(label)}</span>${hitPreview(r, true)}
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
function jsonView(raw, matches) {
  let nodes;
  try {
    nodes = jsonNodes(raw);
  } catch {
    return '<p class="muted">当前正文不是完整 JSON，可切换到「原文」查看。</p>';
  }
  const state = jsonState();
  // Scan the entire payload, including descendants hidden by folds or pagination.
  let target = -1;
  if (matches?.pattern) {
    for (const node of nodes) {
      node.keyStart = matches.scan(node.key);
      node.valueStart = matches.scan(node.end ? '' : node.value);
      if (node.keyStart <= matches.index && matches.index < matches.count) target = node.id;
    }
  }
  const token = (text, first) => (first == null ? e(text) : matches.render(text, first));
  const lines = [];
  let i = 0;
  let skipped = false;
  while (i < nodes.length && (lines.length < state.limit || i <= target)) {
    const n = nodes[i++];
    const ancestor = n.id < target && target < n.end;
    // For distant hits, render the path without materializing thousands of DOM rows.
    if (lines.length >= state.limit && !ancestor && n.id !== target) {
      if (!skipped) lines.push('<div class="jline dim">　…</div>');
      skipped = true;
      if (n.end && n.end <= target) i = n.end;
      continue;
    }
    const label = n.key
      ? `<span class="jkey">${token(n.key, n.keyStart)}</span><span class="dim">: </span>`
      : '';
    const indent = `style="padding-left:${8 + Math.min(20, n.depth) * 16}px"`;
    if (n.end) {
      const expanded = ancestor || (state.all ?? n.depth < 2) !== state.flipped.has(n.id);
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
        `<div class="jline select" ${indent}><i></i>${label}<span class="${cls}">${token(n.value, n.valueStart)}</span></div>`,
      );
    }
  }
  const more = skipped || i < nodes.length ? btn('jsonMore', '继续显示', '', 'small ghost') : '';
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
  if (findState().query) {
    detailPane();
    return;
  }
  const el = $('#bodyDetail');
  const scroll = $('#detail').scrollTop,
    left = el.querySelector?.('.jsonTree')?.scrollLeft || 0;
  el.innerHTML = jsonView(current[tab]?.body || '');
  const tree = el.querySelector?.('.jsonTree');
  if (tree) tree.scrollLeft = left;
  $('#detail').scrollTop = scroll;
}

// The divider belongs to the workspace, not to an individual request.
let splitRatio = 0.5;
function splitBounds(width) {
  const min = Math.min(275, width * 0.39);
  return [min, width - Math.min(348, width * 0.49)];
}
function bindDivider() {
  const bar = $('#divider');
  const panel = bar.parentElement;
  if (!panel) return;
  const resize = (position) => {
    const width = panel.clientWidth - bar.offsetWidth;
    if (!width) return;
    const [min, max] = splitBounds(width);
    const left = Math.max(min, Math.min(max, position ?? width * splitRatio));
    if (position != null) splitRatio = left / width;
    panel.style.setProperty('--left-pane', left + 'px');
    for (const [attr, value] of [
      ['min', min],
      ['max', max],
      ['now', left],
    ])
      bar.setAttribute('aria-value' + attr, Math.round((value * 100) / width));
  };
  let offset = 0;
  bar.onpointerdown = (ev) => {
    if (ev.button !== 0 || !ev.isPrimary) return;
    offset = ev.clientX - bar.getBoundingClientRect().left;
    bar.setPointerCapture(ev.pointerId);
    panel.classList.add('resizing');
    ev.preventDefault();
  };
  bar.onpointermove = (ev) => {
    if (bar.hasPointerCapture(ev.pointerId)) resize(ev.clientX - panel.getBoundingClientRect().left - offset);
  };
  bar.onlostpointercapture = bar.onpointerup = bar.onpointercancel = () => panel.classList.remove('resizing');
  bar.ondblclick = () => {
    splitRatio = 0.5;
    resize();
  };
  bar.onkeydown = (ev) => {
    const left = panel.firstElementChild.offsetWidth;
    const delta = ev.shiftKey ? 50 : 16;
    const pos = { ArrowLeft: left - delta, ArrowRight: left + delta, Home: 0, End: panel.clientWidth };
    if (ev.key in pos) {
      ev.preventDefault();
      resize(pos[ev.key]);
    }
  };
  bar.resizePanes = resize;
  resize();
}

// Count literal matches before escaping HTML. Only mark a bounded number of
// ranges in dense payloads. The current match is always included.
class DetailMatches {
  constructor(state) {
    this.count = 0;
    this.index = state.index;
    const needle = state.query;
    if (needle) this.pattern = new RegExp(needle.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'giu');
  }
  scan(text) {
    const first = this.count;
    if (this.pattern) {
      this.pattern.lastIndex = 0;
      while (this.pattern.exec(text)) this.count++;
    }
    return first;
  }
  render(text, start = this.scan(text)) {
    if (!this.pattern) return e(text);
    let result = '',
      last = 0;
    for (const match of text.matchAll(this.pattern)) {
      const active = start === this.index;
      if (start++ >= 600 && !active) continue;
      result +=
        e(text.slice(last, match.index)) +
        (active ? '<mark id="activeMatch">' : '<mark>') +
        e(match[0]) +
        '</mark>';
      last = match.index + match[0].length;
    }
    return result + e(text.slice(last));
  }
}
function findState() {
  const state = requestState(current.id);
  return contentFilter?.find.get(state) ?? (state.find ??= { query: '', index: 0, count: 0 });
}
function findToolbar() {
  return `<div id="findBar" class="row" hidden>
    <div class="search grow">${ic('search', 14)}<input id="detailQuery" autocomplete="off" spellcheck="false" maxlength="512"
      aria-label="搜索当前详情" placeholder="搜索当前详情　⌘F"><small id="matchCount" aria-live="polite"></small></div>
    ${ib('findPrev', '上一个匹配 (⇧Enter)', 'chevron-down') + ib('findNext', '下一个匹配 (Enter)', 'chevron-down') + ib('findClear', '清空搜索 (Esc)', 'x')}
  </div>`;
}
function findChange(delta = 0) {
  if (!current) return;
  const state = findState();
  if (delta && state.count) state.index = (state.index + delta + state.count) % state.count;
  else {
    state.query = $('#detailQuery').value;
    state.index = 0;
  }
  detailPane(true);
}
function bindFind() {
  const field = $('#detailQuery');
  field.oninput = (ev) => {
    if (!ev.isComposing) findChange();
  };
  field.oncompositionstart = () => {
    field.composing = true;
  };
  field.oncompositionend = () => {
    field.composing = false;
    findChange();
  };
  field.onkeydown = (ev) => {
    if (ev.isComposing) return;
    if (ev.key === 'Enter') findChange(ev.shiftKey ? -1 : 1);
    else if (ev.key === 'Escape') {
      field.value = '';
      findChange();
    } else return;
    ev.preventDefault();
  };
}
function refreshFind(matches, reveal) {
  const state = findState();
  state.count = matches.count;
  const field = $('#detailQuery');
  if (field.value !== state.query && !field.composing) field.value = state.query;
  const count = $('#matchCount');
  count.textContent = !state.query ? '' : state.count ? `${state.index + 1} / ${state.count}` : '无匹配';
  for (const action of ['findPrev', 'findNext', 'findClear'])
    $('#findBar [data-action="' + action + '"]').disabled =
      action === 'findClear' ? !state.query : !state.count;
  if (reveal && state.query) $('#activeMatch')?.scrollIntoView?.({ block: 'center', inline: 'nearest' });
}
