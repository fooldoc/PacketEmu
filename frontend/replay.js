'use strict';

// Split at wire delimiters first. An encoded "&" or "=" belongs to the value.
// Preserve each untouched component, including escape case and bare flags.
function decodeField(raw, plus = true) {
  const value = plus ? raw.replace(/\+/g, ' ') : raw;
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}
function encodeField(value, form) {
  const quoted = encodeURIComponent(value);
  return form
    ? quoted.replace(/%20/g, '+').replace(/[!'()~]/g, (c) => '%' + c.charCodeAt(0).toString(16).toUpperCase())
    : quoted;
}
function splitQuery(url) {
  const [, base, query, hash = ''] = /^([^?#]*)(?:\?([^#]*))?(#.*)?$/s.exec(url);
  return { base, query, hash };
}
function parseFields(raw) {
  if (!raw) return [];
  return raw.split('&').map((pair) => {
    const at = pair.indexOf('=');
    const name = at < 0 ? pair : pair.slice(0, at);
    const data = at < 0 ? '' : pair.slice(at + 1);
    return { name, data, bare: at < 0, key: decodeField(name), value: decodeField(data) };
  });
}
function wireFields(rows, form) {
  return rows
    .filter((row) => row.name !== undefined || row.key || row.value)
    .map(({ name, data, bare, key, value }) => {
      const part = (raw, text) => (raw != null && decodeField(raw) === text ? raw : encodeField(text, form));
      return part(name, key) + (bare && !value ? '' : '=' + part(data, value));
    })
    .join('&');
}

const hiddenHeader =
  /^(?:host|content-length|transfer-encoding|accept-encoding|content-encoding|connection|proxy-connection|cookie|set-cookie|authorization|proxy-authorization|x-api-key|x-auth-token)$/i;
function parseHeaders(text) {
  return text
    .split(/\r?\n/)
    .filter((line) => line.trim())
    .map((line) => {
      const at = line.indexOf(':');
      if (at < 1) throw Error('每行请求头须包含名称和冒号');
      const key = line.slice(0, at).trim();
      const data = line.slice(at + 1).trim();
      const value = decodeField(data, false);
      return { key, data, value, encoded: data !== value };
    });
}
function wireHeaders(rows) {
  return rows
    .filter((row) => row.key || row.value)
    .map(({ key, value, data, encoded }) => {
      key = key.trim();
      if (!/^[!#$%&'*+.^_\x60|~0-9A-Za-z-]+$/.test(key)) throw Error('请检查请求头名称');
      if (hiddenHeader.test(key)) throw Error('该请求头已由代理管理或属于认证信息，请移除 ' + key);
      let text = value;
      if (encoded)
        text = data != null && value === decodeField(data, false) ? data : encodeField(value, false);
      if (/[\r\n\0]/.test(text)) throw Error('请求头不能含有换行或空字符');
      if (/[^\x00-\xff]/.test(text)) throw Error('请为含中文等字符的请求头勾选 URL 编码');
      return [key, text];
    });
}
function formBody(headers, body) {
  const type = headers.find(([key]) => key.toLowerCase() === 'content-type')?.[1] || '';
  return /^application\/x-www-form-urlencoded(?:\s*;|$)/i.test(type) || (!type && /^[^\s&={\[]+=/.test(body));
}

function editor() {
  const d = current;
  const headers = (d.request?.headers || []).filter(
    ([key]) => !hiddenHeader.test(key) && !key.startsWith(':'),
  );
  const draft = {
    query: splitQuery(d.url).query || '',
    headers: headers.map(([key, value]) => key + ': ' + value).join('\n'),
    body: d.request?.body || '',
  };
  const labels = { query: 'URL 参数', headers: '请求头', body: '请求正文' };
  const raw = { query: false, headers: false, body: !formBody(headers, draft.body) };
  let part = draft.query ? 'query' : draft.body ? 'body' : 'headers';
  let fields = [];
  const methods = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'];
  if (!methods.includes(d.method)) throw Error('暂不支持重发该方法');
  modal(
    '编辑并重发',
    `<div class="editor">
      <div class="row replayAddress">
        <select aria-label="请求方法" id="method">${methods.map((k) => opt(k, k, d.method)).join('')}</select>
        <input class="grow mono" aria-label="请求地址" id="url" spellcheck="false" value="${e(d.url)}">
      </div>
      <div class="row replaySections">${Object.entries(labels)
        .map(([key, label]) => `<button data-section="${key}">${label}</button>`)
        .join('')}</div>
      <div id="replayFields"></div>
      <small class="replayNote">${ic('info', 14)} 仅发往原站，已移除常用认证头。请核对参数，重发可能再次执行操作。</small>
    </div>`,
    '确认发送',
    async () => {
      save();
      const params = {
        idx: d.id,
        method: $('#method').value,
        url: url.value,
        headers: wireHeaders(parseHeaders(draft.headers)),
        body: draft.body,
      };
      if (!env.proxy.active) await rpc('start');
      const status = await rpc('replay', params);
      closeModal();
      origin = protocol = query = '';
      pausedRows = null;
      capture();
      toast('已通过 Mac 通道重发 · HTTP ' + status);
    },
    true,
  );
  const root = $('#modal .editor');
  const pane = $('#replayFields');
  const url = $('#url');
  function syncQuery() {
    const old = splitQuery(url.value);
    if ((old.query || '') !== draft.query)
      url.value = old.base + (draft.query ? '?' + draft.query : '') + old.hash;
  }
  function save() {
    if (raw[part]) {
      const value = $('#replayRaw').value;
      if (part === 'headers') wireHeaders(parseHeaders(value));
      // Textareas normalize CRLF, but an untouched body must retain its bytes.
      if (value !== draft[part].replace(/\r\n?/g, '\n')) draft[part] = value;
    } else if (part === 'headers')
      draft.headers = wireHeaders(fields)
        .map(([k, v]) => k + ': ' + v)
        .join('\n');
    else draft[part] = wireFields(fields, part === 'body');
    if (part === 'query') syncQuery();
  }
  function rowHTML(row) {
    const header = part === 'headers';
    return `<div class="replayRow">
      <textarea rows="1" spellcheck="false" data-field="key" aria-label="名称" placeholder="名称"></textarea>
      <textarea rows="1" spellcheck="false" data-field="value" aria-label="值" placeholder="值"></textarea>
      ${header ? `<input type="checkbox" aria-label="URL 编码" title="勾选后发送时对值进行 URL 编码" data-field="encoded" ${row.encoded ? 'checked' : ''}>` : ''}
      <button class="icon" data-edit="remove" aria-label="删除此行" title="删除此行">${ic('x', 15)}</button></div>`;
  }
  function showRows() {
    const list = $('#replayRows');
    list.innerHTML = fields.map(rowHTML).join('');
    const inputs = [...list.querySelectorAll('textarea')];
    inputs.forEach((input, i) => {
      input.value = fields[Math.floor(i / 2)][input.dataset.field];
    });
    // Batch layout reads before changing row heights.
    const heights = inputs.map((input) => input.scrollHeight);
    inputs.forEach((input, i) => {
      input.rows = Math.min(5, Math.max(1, Math.ceil((heights[i] - 18) / 19)));
    });
  }
  function draw() {
    const header = part === 'headers';
    const canForm = part !== 'body' || formBody(wireHeaders(parseHeaders(draft.headers)), draft.body);
    // Avoid creating an unbounded number of text areas for machine-generated payloads.
    const oversized = (draft[part].match(header ? /\n/g : /&/g)?.length || 0) >= 1000;
    if (!canForm || oversized) raw[part] = true;
    if (!raw[part]) fields = header ? parseHeaders(draft.headers) : parseFields(draft[part]);
    for (const b of root.querySelectorAll('[data-section]'))
      b.setAttribute('aria-pressed', String(b.dataset.section === part));
    const hint = oversized
      ? '参数过多，使用原文编辑'
      : raw[part]
        ? header
          ? '每行一个请求头'
          : part === 'query'
            ? '查询串 · 不含 ?'
            : '正文原文'
        : header
          ? '已解码的值会按勾选状态发送'
          : '已解码 · 发送时自动 URL 编码';
    const mode = oversized
      ? ''
      : canForm
        ? `<div class="tabs">${['表单', '原文']
            .map(
              (name, i) =>
                `<button class="${raw[part] === !!i ? 'active' : ''}" data-edit="${i ? 'raw' : 'fields'}">${name}</button>`,
            )
            .join('')}</div>`
        : `<button class="small" data-edit="pretty">${ic('braces', 15)}格式化 JSON</button>`;
    pane.innerHTML =
      `<div class="row between"><small>${hint}</small>${mode}</div>` +
      (raw[part]
        ? `<textarea id="replayRaw" aria-label="${labels[part]}原文" spellcheck="false"></textarea>`
        : `<div class="replayGrid ${header ? 'headers' : ''}">
          <div class="replayRow colNames"><span>名称</span><span>值</span>${header ? '<span>URL 编码</span>' : ''}</div>
          <div id="replayRows"></div>
          <button class="small ghost" data-edit="add">${ic('plus', 14)}添加${header ? '请求头' : '参数'}</button>
        </div>`);
    if (raw[part]) $('#replayRaw').value = draft[part];
    else showRows();
  }
  url.oninput = () => {
    draft.query = splitQuery(url.value).query || '';
    if (part === 'query') draw();
  };
  pane.oninput = ({ target }) => {
    $('#modalError').textContent = '';
    const key = target.dataset.field;
    if (key) {
      const index = Array.from($('#replayRows').children).indexOf(target.closest('.replayRow'));
      fields[index][key] = key === 'encoded' ? target.checked : target.value;
    }
    if (part === 'query') save();
  };
  root.onclick = (ev) => {
    const b = ev.target.closest('button');
    if (!b) return;
    $('#modalError').textContent = '';
    try {
      const op = b.dataset.edit;
      if (op === 'remove' || op === 'add') {
        if (op === 'add') fields.push({ key: '', value: '' });
        else fields.splice(Array.from($('#replayRows').children).indexOf(b.closest('.replayRow')), 1);
        showRows();
        if (part === 'query') save();
        if (op === 'add') $('#replayRows .replayRow:last-child textarea').focus();
        return;
      }
      if (op === 'pretty') {
        const box = $('#replayRaw');
        box.value = format(box.value);
        return;
      }
      save();
      if (b.dataset.section) part = b.dataset.section;
      else raw[part] = op === 'raw';
      draw();
    } catch (err) {
      $('#modalError').textContent = err.message;
    }
  };
  draw();
}
