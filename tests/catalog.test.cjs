// Run with node --test tests/catalog.test.cjs. No network or DOM libraries required.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

function environment() {
  const requests = [];
  const fields = new Map(),
    timers = new Map();
  const field = (s) => {
    if (!fields.has(s)) fields.set(s, { scrollTop: 0 });
    return fields.get(s);
  };
  const noop = () => {};
  const ctx = vm.createContext({
    URL,
    document: { querySelector: field, querySelectorAll: () => [], addEventListener: noop },
    window: {
      webkit: { messageHandlers: { desktop: { postMessage: (m) => requests.push(m) } } },
      addEventListener: noop,
    },
    setTimeout(callback, delay) {
      timers.set(callback, delay);
      return callback;
    },
    clearTimeout(callback) {
      timers.delete(callback);
    },
    setInterval: noop,
  });
  const run = (code) => vm.runInContext(code, ctx);
  for (const name of ['icons.js', 'catalog.js', 'inspector.js', 'replay.js', 'debug.js', 'ios.js', 'app.js']) {
    run(fs.readFileSync(path.join(__dirname, '..', 'frontend', name), 'utf-8'));
  }
  return { run, requests, field, timers, receive: ctx.window.receive };
}

test('bundled directory can be searched before network or engine responds', () => {
  const { run, requests } = environment();
  assert.equal(requests[0].action, 'state');
  const count = (q) => run('images.filter(x => imageMatches(x,' + JSON.stringify(q) + ')).length');
  assert(count('13') > 0);
  for (const q of ['Android 13', '安卓13', 'API 33', 'api-33', '33']) assert.equal(count('13'), count(q));
  assert(count('Android 13 arm64') < count('13') && count('13 ARM64') > 0);
  assert.equal(count('API 13'), 0);
  assert.equal(count('13.0'), count('13'));
  assert.equal(count('Android 6.0'), count('API 23'));
  assert.equal(count('4.0.3'), count('API 15'));
  assert.equal(count('12L'), count('API 32'));
  assert.equal(count('android 9999'), 0);
  assert.equal(run('images.filter(x=>x.compatible).length'), 3);
  assert.equal(run('images.filter(x=>x.api === 33 && x.compatible).length'), 1);
  assert.equal(run('images.find(x=>x.api === 33 && x.compatible).abi'), 'arm64-v8a');
  assert.equal(run('images.some(x => x.url || x.archive || x.installed)'), false);
});

test('filter conflict reveals a way back without losing search', async () => {
  const { run, field } = environment();
  run("market(); imageQuery='12'; abiTab='arm'; imageRows()");
  assert.match(field('#imagelist').innerHTML, /显示匹配的官方镜像/);
  await run("action('allImages')");
  assert.equal(run('imageQuery'), '12');
  assert.equal(run('abiTab'), 'all');
  assert.match(field('#imagelist').innerHTML, /仅下载/);
  assert.doesNotMatch(field('#imagelist').innerHTML, /创建设备/);
  await run("action('runnable')");
  assert.match(field('#matches').textContent, /3 个可启动/);
});

test('slow sync does not block browsing, timeout permits retry and late replies are ignored', async () => {
  const { run, field, requests, timers, receive } = environment();
  const job = run("imageQuery='13'; market(); loadImages(true)");
  assert.equal(requests.at(-1).action, 'catalog');
  const id = requests.at(-1).id;
  assert.match(field('#imagelist').innerHTML, /Android 13/);
  assert.match(field('#syncStatus').innerHTML, /后台同步/);
  for (const [expire, ms] of timers) if (ms === 12000) expire();
  await job;
  assert.match(field('#syncStatus').innerHTML, /离线目录/);
  assert.equal(field('[data-action="refreshCatalog"]').disabled, false);
  const retry = run('loadImages(true)');
  receive({ id, value: { items: [], failed: [] } });
  receive({ id: requests.at(-1).id, value: { items: run('offlineCatalog'), failed: [], stale: false } });
  await retry;
  assert.match(field('#syncStatus').innerHTML, /已同步/);
  assert.match(field('#imagelist').innerHTML, /Android 13/);
});

test('engine timeout shows retry rather than an endless connecting page', async () => {
  const { timers, field } = environment();
  for (const [expire, ms] of timers) if (ms === 20000) expire();
  await new Promise((resolve) => setImmediate(resolve));
  assert.match(field('#page').innerHTML, /重新连接/);
});

function captureFixture() {
  const ui = environment();
  ui.field('#records').clientHeight = 408;
  ui.field('#records').dataset = {};
  ui.field('#filterOrigin').dataset = {};
  ui.run(`
    env = {proxy: {active:true},raw:{active:false}};
    devices = [{name:'Phone_A'}, {name:'Phone_B'}];
    for (let i=0;i<100;i++) {
      const row = {id: String(i), method: 'GET', status: 200, protocol:'HTTPS',
        source: i===0 ? 'Phone_A' : 'Phone_B', url:'https://example.test/'+i,
        host:'example.test', path:'/'+i, size: 18, ts: 1000, response: {body:'{"ok":true}'}};
      rows.set(row.id,row);
    }
    renderRows();
  `);
  return ui;
}

test('filtering to another device resets the virtual list and clears unrelated details', () => {
  const { run, field } = captureFixture();
  const el = field('#records');
  el.scrollTop = 3500;
  el.onscroll();
  run("current=rows.get('50'); focusId='50'; detailPane(); origin='Phone_A'; renderRows()");
  assert.match(el.innerHTML, /Phone_A/);
  assert.doesNotMatch(field('#detail').innerHTML, /Phone_B/);
  assert.equal(run('focusId'), '');
  assert.match(field('#total').textContent, /1 \/ 100 条记录/);
});

test('a queued scroll after a zero-match search cannot redraw old traffic', () => {
  const { run, field } = captureFixture();
  const el = field('#records');
  el.scrollTop = 2600;
  el.onscroll();
  run("query='no-such-flow'; renderRows()");
  el.scrollTop = 0;
  el.onscroll?.();
  assert.match(el.innerHTML, /没有匹配的会话/);
  assert.doesNotMatch(el.innerHTML, /example.test/);
});

test('the selected HTTPS response renders as formatted JSON and switches to raw', async () => {
  const { run, field } = captureFixture();
  run("origin='Phone_A';protocol='HTTPS';current=rows.get('0');focusId='0';renderRows();detailPane()");
  assert.match(field('#detail').innerHTML, /  &quot;ok&quot;: true/);
  await run("action('part','raw')");
  assert.match(field('#detail').innerHTML, /&quot;ok&quot;:true/);
});

test('pause freezes the list during search and detail selection until resume', async () => {
  const { run, field, requests, receive } = captureFixture();
  run("page='capture'");
  const records = field('#records');
  records.scrollTop = 136;
  await run("action('pause')");
  assert.equal(records.scrollTop, 136);
  const extra = { ...run("rows.get('0')"), id: '100', url: 'https://new.test/', host: 'new.test' };
  receive({ event: 'rows', data: { remove: [], items: [extra] } });
  run("origin='Phone_A'; renderRows()");
  assert.match(field('#total').textContent, /1 \/ 100 条记录/);
  const select = run("action('row', '0')");
  receive({ id: requests.at(-1).id, value: run("rows.get('0')") });
  await select;
  assert.doesNotMatch(records.innerHTML, /new.test/);
  assert.match(field('#total').textContent, /1 \/ 100 条记录/);
  run("query='new.test';renderRows()");
  assert.match(field('#total').textContent, /0 \/ 100 条记录/);
  await run("action('pause')");
  assert.match(field('#total').textContent, /1 \/ 101 条记录/);
  assert.match(records.innerHTML, /new.test/);
});

test('clearing a paused capture also clears its frozen rows', async () => {
  const { run, field, requests, receive } = captureFixture();
  await run("action('pause')");
  const clearing = run("action('clear')");
  receive({ id: requests.at(-1).id, value: true });
  await clearing;
  assert.match(field('#total').textContent, /0 \/ 0 条记录/);
  await run("action('pause')");
  assert.doesNotMatch(field('#records').innerHTML, /example.test/);
});

test('resume refreshes a selected response that completed during pause', async () => {
  const { run, requests, field, receive } = captureFixture();
  run("page='capture'; origin='Phone_A'; current=rows.get('0'); focusId='0'; renderRows()");
  await run("action('pause')");
  const completed = { ...run("rows.get('0')"), response: { body: '{"complete":true}' } };
  receive({ event: 'rows', data: { remove: [], items: [completed] } });
  assert.doesNotMatch(field('#detail').innerHTML, /complete/);
  const resume = run("action('pause')");
  assert.equal(requests.at(-1).action, 'detail');
  receive({ id: requests.at(-1).id, value: completed });
  await resume;
  assert.match(field('#detail').innerHTML, /complete/);
});

test('tree groups queries but separates method, scheme, port, encoded slash and trailing slash', async () => {
  const { run, field, receive } = captureFixture();
  run(`rows.clear();page='capture';
    for (const [i, path] of ['a/b?q=1', 'a/b?q=2','a/b?q=3','a/b','a/b','a%2Fb','a/b/', 'a/<img>'].entries()){
      const url=(i===3?'http':'https')+'://example.test'+(i===4?':8443':'')+'/'+path;
      rows.set(String(i),{id:String(i),method:i===2?'POST':'GET',url,source:'Mac',ts:10,protocol:'HTTPS'});
    }
    flowLayout='tree';renderRows()`);
  const el = field('#records');
  assert.equal(field('#treeCount').textContent, '3 个主机 · 7 个接口');
  assert.match(el.innerHTML, /&lt;img&gt;/);
  assert.doesNotMatch(el.innerHTML, /<img>|q=1/);
  await run("action('foldTree','expand')");
  assert.match(el.innerHTML, /q=1/);
  assert.match(el.innerHTML, /q=2/);
  await run("action('foldTree','collapse')");
  assert.doesNotMatch(el.innerHTML, /q=1/);
  receive({ event: 'rows', data: { items: [{ ...run("rows.get('0')"), id: '8' }], remove: [] } });
  assert.doesNotMatch(el.innerHTML, /q=1/);
  run("query='never-matches'; renderRows()");
  assert.equal(el.onscroll, null);
  assert.match(el.innerHTML, /没有匹配/);
});

test('JSON structure keeps exact tokens, empty containers, escaped keys, huge numbers and duplicate keys', () => {
  const { run, field } = captureFixture();
  const raw = '{"a":[{"b":9007199254740993,"b":"<img>"}],"c":[],"d":{},"\\\"":null}';
  run(`focusId='0';current=rows.get('0');tab='response';contentTab='json';
    current.response.body=${JSON.stringify(raw)};detailPane()`);
  assert.doesNotMatch(field('#detail').innerHTML, /9007199254740993/);
  run("updateJson('jsonNode','2')");
  const tree = field('#bodyDetail').innerHTML;
  assert.match(tree, /9007199254740993/);
  assert.match(tree, /&lt;img&gt;/);
  assert.equal(tree.match(/&quot;b&quot;/g).length, 2);
  assert.doesNotMatch(tree, /<img>/);
  run("updateJson('foldJson','collapse')");
  assert.doesNotMatch(field('#bodyDetail').innerHTML, /9007199254740993/);
  assert.match(run("jsonView('not json')"), /完整 JSON/);
  assert.match(run('jsonView(JSON.stringify(Array(1200).fill(1)))').toString(), /JSON/);
  run("updateJson('foldJson','expand')");
  assert.match(run('jsonView(JSON.stringify(Array(1200).fill(1)))'), /继续显示/);
});

test('tab switching preserves separate request and response folds, filters and scroll', async () => {
  const { run, requests, field, receive } = captureFixture();
  run("page='capture';flowLayout='tree'");
  const select = async (id, op = 'row') => {
    const pending = run(`action('${op}','${id}')`);
    const row = run(`rows.get('${id}')`);
    receive({
      id: requests.at(-1).id,
      value: { ...row, request: { body: '{"payload":[1,2]}' }, response: { body: '{"data":[3,4]}' } },
    });
    await pending;
  };
  await select('0');
  await run("action('part','json');action('jsonNode','1')");
  assert.doesNotMatch(field('#bodyDetail').innerHTML, /\[0\]/);
  field('#detail').scrollTop = 81;
  await select('1');
  assert.equal(run('contentTab'), 'pretty');
  await select('0', 'switchRequest');
  assert.equal(run('openRequests.size'), 2);
  assert.equal(field('#detail').scrollTop, 81);
  assert.equal(run('contentTab'), 'json');
  assert.doesNotMatch(field('#detail').innerHTML, /\[0\]/);
  await run("action('side','request')");
  assert.match(field('#detail').innerHTML, /\[0\]/);
  await run("action('closeRequest','1')");
  assert.equal(run('focusId'), '0');
  await run("action('closeRequest','0')");
  assert.equal(run('focusId'), '');
  assert.equal(run('openRequests.size'), 0);
  assert.equal(run('rows.size'), 100);
});

test('content hits filter list and tree, reveal details, ignore stale searches and scan updates only', async () => {
  const { run, requests, receive, field } = captureFixture();
  const hit = { side: 'response', part: 'raw', before: '<tag>', match: 'ok', after: ':true' };
  run("page='capture';setContentQuery('old')");
  const old = requests.at(-1).id;
  run("setContentQuery('ok')");
  assert.equal(requests.at(-1).action, 'searchContent');
  assert.equal(requests.at(-1).p.ids.length, 100);
  receive({ id: requests.at(-1).id, value: { 0: hit, 1: hit } });
  receive({ id: old, value: {} });
  await new Promise((resolve) => setImmediate(resolve));
  assert.match(field('#records').innerHTML, /&lt;tag&gt;<mark>ok<\/mark>/);
  assert.equal(run('visibleIds.size'), 2);
  run("origin='Phone_A';flowLayout='tree';renderRows()");
  assert.equal(run('visibleIds.size'), 1);
  assert.match(field('#records').innerHTML, /响应 · <mark>ok<\/mark>/);
  const select = run("action('row','0')");
  receive({ id: requests.at(-1).id, value: run("rows.get('0')") });
  await select;
  assert.match(field('#detail').innerHTML, /id="activeMatch">ok/);
  const changed = { ...run("rows.get('1')"), response: { body: 'changed' } };
  receive({ event: 'rows', data: { items: [changed], remove: [] } });
  assert.deepEqual([...requests.at(-1).p.ids], ['1']);
  receive({ id: requests.at(-1).id, value: {} });
  await new Promise((resolve) => setImmediate(resolve));
  run("origin='';renderRows()");
  assert.equal(run('visibleIds.size'), 1);
  run("setContentQuery('')");
  assert.equal(run('visibleIds.size'), 100);
  assert.equal(field('#detailQuery').value, '');
});

test('favorite tracks only one row, even for identical requests, and expires with it', async () => {
  const { run, field, receive } = captureFixture();
  run(`current=rows.get('0');focusId='0';rows.set('1',{...current,id:'1'});
    const filterButton={setAttribute() {}}; detailPane()`);
  await run("action('favorite')");
  await run("action('favoritesOnly','',filterButton)");
  assert.equal(run('visibleIds.size'), 1);
  assert.match(field('#detail').innerHTML, /取消收藏请求/);
  await run("action('favorite')");
  assert.equal(run('visibleIds.size'), 0);
  assert.equal(run('current'), null);
  await run("action('favorite','1')");
  receive({ event: 'rows', data: { items: [], remove: ['1'] } });
  assert.equal(run('favoriteIds.size'), 0);
});

test('copy cURL exports the selected original request from a response and never calls replay', async () => {
  const { run, requests, receive } = captureFixture();
  const promise = run("current=rows.get('0');current.request={headers:[]};tab='response';action('copyCurl')");
  assert.equal(requests.at(-1).action, 'curl');
  assert.equal(requests.at(-1).p.id, '0');
  const demo = "curl --url 'https://example.test/'";
  receive({ id: requests.at(-1).id, value: demo });
  await new Promise((r) => setImmediate(r));
  assert.equal(requests.at(-1).action, 'copy');
  assert.equal(requests.at(-1).p.text, demo);
  receive({ id: requests.at(-1).id, value: true });
  await promise;
  assert(!requests.some((r) => r.action === 'replay'));
});

test('a late response cannot overwrite the newly selected tab; history eviction prunes it', async () => {
  const { run, requests, receive } = captureFixture();
  run("page='capture'");
  const first = run("action('row','1')"),
    id1 = requests.at(-1).id;
  const next = run("action('row','2')"),
    id2 = requests.at(-1).id;
  receive({ id: id2, value: run("rows.get('2')") });
  receive({ id: id1, value: run("rows.get('1')") });
  await Promise.all([first, next]);
  assert.equal(run('current.id'), '2');
  receive({ event: 'rows', data: { items: [], remove: ['2'] } });
  assert.equal(run('current'), null);
  assert.equal(run('openRequests.size'), 1);
});

test('independent engine filters do not mark a downloaded Google image as a QEMU device', async () => {
  const { run, field } = environment();
  run(
    "env={sdk:{qemu:true, emulator:true},images:[],googleImages:['system-images;android-35;default;arm64-v8a']};imageQuery='API 23';imageTab='installed';abiTab='arm';market()",
  );
  await run("action('engineTab','google')");
  assert.equal(run('imageQuery'), '');
  run("imageQuery='Android 15';imageTab='installed';imageRows()");
  assert.match(field('#imagelist').innerHTML, /创建设备/);
  assert.doesNotMatch(field('#imagelist').innerHTML, /ReDroid|x86/);
  assert.equal(run("forEngine('qemu').some(x=>x.api===35 && x.installed)"), false);
  assert.equal(run("forEngine('google').every(x=>x.compatible && x.abi==='arm64-v8a' && x.api>=30)"), true);
  await run("action('engineTab','qemu')");
  assert.equal(run('imageQuery'), 'API 23');
  assert.equal(run('imageTab'), 'installed');
  await run("action('engineTab','google')");
  assert.equal(run('imageQuery'), 'Android 15');
  assert.equal(run('imageTab'), 'installed');
});

test('Google installation selects its own core and the private ADB without changing QEMU', async () => {
  const { run, requests, receive } = environment();
  const job = run(
    "env={sdk:{qemu:true,emulator:false},missing:['platform-tools']};install(['system-images;android-35;default;arm64-v8a'],null,'google')",
  );
  assert.equal(requests.at(-1).action, 'terms');
  assert.deepEqual(Array.from(requests.at(-1).p.keys), [
    'platform-tools',
    'emulator',
    'system-images;android-35;default;arm64-v8a',
  ]);
  receive({ id: requests.at(-1).id, error: 'cancel' });
  await assert.rejects(job, /cancel/);
  assert.equal(run('downloading'), false);
});

test('divider follows drag, clamps both sides, keeps the ratio and resets on double click', () => {
  const { run, field } = captureFixture();
  let left;
  const panel = {
    clientWidth: 1010,
    style: {
      setProperty: (_, value) => {
        left = parseFloat(value);
      },
    },
    classList: { add() {}, remove() {} },
    getBoundingClientRect: () => ({ left: 120 }),
    get firstElementChild() {
      return { offsetWidth: left };
    },
  };
  const bar = Object.assign(field('#divider'), {
    parentElement: panel,
    offsetWidth: 10,
    setAttribute() {},
    getBoundingClientRect: () => ({ left: 120 + left }),
    setPointerCapture() {},
    hasPointerCapture: () => true,
  });
  run('bindDivider()');
  assert.equal(left, 500);
  bar.onpointerdown({ button: 0, isPrimary: true, clientX: 624, preventDefault() {} });
  bar.onpointermove({ clientX: 524 });
  assert.equal(left, 400);
  run('bindDivider()');
  assert.equal(left, 400);
  bar.onpointermove({ clientX: 0 });
  assert.equal(left, 275);
  bar.onkeydown({ key: 'End', preventDefault() {} });
  assert.equal(left, 652);
  bar.ondblclick();
  assert.equal(left, 500);
});

test('detail find is literal, case insensitive, escaped, bidirectional and scoped to the tab', async () => {
  const { run, field } = captureFixture();
  run(`current=rows.get('0');focusId='0';current.response.body='A.[+ <img> a.[+';detailPane()`);
  field('#detailQuery').value = 'a.[+';
  run('findChange()');
  assert.equal(field('#matchCount').textContent, '1 / 2');
  assert.match(field('#detail').innerHTML, /id="activeMatch">A\.\[\+/);
  assert.match(field('#detail').innerHTML, /&lt;img&gt;/);
  await run("action('findPrev')");
  assert.equal(field('#matchCount').textContent, '2 / 2');
  await run("action('findNext')");
  assert.equal(field('#matchCount').textContent, '1 / 2');
  run("current=rows.get('1'); detailPane()");
  assert.equal(field('#detailQuery').value, '');
  run("current=rows.get('0'); detailPane()");
  assert.equal(field('#detailQuery').value, 'a.[+');
  assert.equal(run('query'), '');
  field('#detailQuery').value = 'missing';
  run('findChange()');
  assert.equal(field('#matchCount').textContent, '无匹配');
  assert.doesNotMatch(field('#detail').innerHTML, /<mark/);
});

test('find reaches deep JSON beyond the first page without discarding folds', async () => {
  const { run, field } = captureFixture();
  run(`current=rows.get('0');focusId='0';contentTab='json';
    current.response.body=JSON.stringify(Array.from({length:900},(_,i)=>({child:i===850?'unique-value':'n'})));
    detailPane()`);
  field('#detailQuery').value = 'unique-value';
  run('findChange()');
  assert.match(field('#detail').innerHTML, /id="activeMatch">unique-value/);
  assert.match(field('#detail').innerHTML, /\[850\]/);
  assert.equal(run('jsonState().flipped.size'), 0);
  field('#detailQuery').value = '';
  run('findChange()');
  assert.doesNotMatch(field('#detail').innerHTML, /unique-value/);
  assert.match(field('#detail').innerHTML, /继续显示/);
});

test('headers and decoded URL parameters can be searched without touching other requests', async () => {
  const { run, field } = captureFixture();
  run(`current=rows.get('0');focusId='0';current.url+='?name=%E6%B5%8B%E8%AF%95';
    current.response.headers=[['X-Demo','测试']];contentTab='headers';detailPane()`);
  field('#detailQuery').value = '测试';
  run('findChange()');
  assert.match(field('#detail').innerHTML, /id="activeMatch">测试/);
  await run("action('part','params')");
  assert.match(field('#detail').innerHTML, /id="activeMatch">测试/);
  await run("action('part','raw')");
  assert.equal(field('#matchCount').textContent, '无匹配');
});

test('URL and form round trips preserve repeated names, malformed escapes and bare flags', () => {
  const { run } = environment();
  const wire = 'v=a%2bb&v=a+b&flag&empty=&x=%252B&check=a=b&&odd=%FF&';
  run(`var fields=parseFields(${JSON.stringify(wire)})`);
  assert.equal(run('fields[0].value'), 'a+b');
  assert.equal(run('fields[1].value'), 'a b');
  assert.equal(run('fields[4].value'), '%2B');
  assert.equal(run('wireFields(fields,false)'), wire);
  run("fields[1].value='测试 +&='");
  assert.equal(run('wireFields(fields,true)'), wire.replace('a+b', '%E6%B5%8B%E8%AF%95+%2B%26%3D'));
  assert.equal(run('wireFields(fields,false)'), wire.replace('a+b', '%E6%B5%8B%E8%AF%95%20%2B%26%3D'));
  assert.equal(run("splitQuery('https://a.test/a?x=a?b#frag').query"), 'x=a?b');
  assert.equal(
    run("formBody([['Content-Type','application/x-www-form-urlencoded; charset=UTF-8']], '')"),
    true,
  );
  assert.equal(run("formBody([['Content-Type','application/json']], '{\"a\":\"a=b\"}')"), false);
});

test('header editor preserves literal plus, repeated headers and protected header restrictions', () => {
  const { run } = environment();
  run("var headers=parseHeaders('X-Test: b%3dread+me\\nX-Test: plain:two')");
  assert.equal(run('headers[0].value'), 'b=read+me');
  assert.equal(run('wireHeaders(headers)[0][1]'), 'b%3dread+me');
  run("headers[0].value='值 +&'");
  assert.equal(run('wireHeaders(headers)[0][1]'), '%E5%80%BC%20%2B%26');
  assert.equal(run('wireHeaders(headers)[1][1]'), 'plain:two');
  for (const key of ['Cookie', 'Authorization', 'Content-Length', 'bad name'])
    assert.throws(() => run(`wireHeaders([{key:'${key}',value:'x'}])`));
  assert.throws(() => run("wireHeaders([{key:'X-Test',value:'x\\r\\nY: z'}])"));
});

test('right-click rule draft keeps the selected URL fields, status and text and distinguishes binary previews', () => {
  const { run } = captureFixture();
  const draft = run(`ruleDraft({method:'POST',url:'https://example.test:8443/v1/a%2Fb?a=1&a=2',
    status:202,response:{headers:[['Content-Type','text/plain']],body:'demo'}})`);
  assert.deepEqual({ ...draft.from }, {
    scheme:'https',host:'example.test',port:'8443',path:'/v1/a%2Fb',query:'a=1&a=2',
  });
  assert.equal(draft.body, 'demo');
  assert.equal(draft.status, 202);
  assert.equal(draft.mime, 'text/plain');
  assert.equal(run("ruleDraft({url:'https://example.test',response:{encoding:'base64',body:'AAE='}}).body"), 'AAE=');
  const json = '{"id":9007199254740999,"n":[{},true],"id":"x,y"}';
  const pretty = '{\n  "id": 9007199254740999,\n  "n": [\n    {},\n    true\n  ],\n  "id": "x,y"\n}';
  for (const side of ['request','response']) {
    assert.equal(run(`ruleDraft({url:'https://example.test',${side}:{body:'${json}'}}).body`), pretty);
  }
  assert.equal(run("ruleDraft({url:'https://example.test',response:{body:'abc',truncated:true}}).truncated"), true);
});

test('reload dispatches repeat for the context row, does not clear the list', async () => {
  const { run, requests, receive } = captureFixture();
  const request = run("current=rows.get('0'); action('repeat','4')");
  assert.equal(requests.at(-1).action, 'repeat');
  assert.equal(requests.at(-1).p.id, '4');
  receive({id:requests.at(-1).id,value:200});
  await request;
  assert.equal(run('rows.size'), 100);
  assert.equal(run('current.id'), '0');
});

test('iOS runtime tab is independent of the Android catalog and offers compatible devices', async () => {
  const { run, requests, receive, field } = captureFixture();
  run("page='images';selectLibrary('ios');market()");
  assert.equal(requests.at(-1).action, 'iosList');
  receive({id:requests.at(-1).id,value:{developer:'Xcode.app',devices:[],
    runtimes:[{id:'rt',name:'iOS 26.5',types:[{id:'model',name:'iPhone'}]}]}});
  await new Promise((resolve) => setImmediate(resolve));
  assert.match(field('#iosList').innerHTML, /iOS 26.5/);
  assert.match(field('#iosList').innerHTML, /iosNew/);
  assert.doesNotMatch(field('#iosList').innerHTML, /Android/);
});

test('clean launch, switching Android libraries and opening components never request downloads', async () => {
  const { run, receive, requests, field } = environment();
  receive({id:requests[0].id,value:{devices:[],sdk:{qemu:true},missing:['platform-tools'],images:[],
    googleImages:[],iosAvailable:true,settings:{},raw:{},proxy:{}}});
  await new Promise(resolve => setImmediate(resolve));
  assert.match(field('#page').innerHTML,/只使用网络抓包/);
  assert.equal(run('engineTab'), '');
  await run("action('go','images')");
  assert.equal((field('#page').innerHTML.match(/data-action="chooseEngine"/g) || []).length,3);
  await run("action('chooseEngine','google')");
  await run("action('engineTab','qemu')");
  field('#modal').showModal = () => {};
  await run("action('repair')");
  assert.deepEqual(requests.map(x=>x.action),['state']);
  await run("action('engineTab','ios')");
  assert.deepEqual(requests.map(x=>x.action),['state','iosList']);
});

test('cloning starts unchecked and one boot action targets one exact device', async () => {
  const { run, requests, field } = environment();
  field('#modal').showModal = () => {};
  run(`const image='system-images;android-33;default;arm64-v8a';
    devices=['Pixel_1','Pixel_13'].map(name=>({name,engine:'google',key:image,model:'pixel_4',api:33}));
    models=[{id:'pixel_4',name:'Pixel 4'}];
    env={sdk:{emulator:true},missing:[],images:[],googleImages:[image],settings:{auto:true}};`);
  field('#model').value = '';
  await run("createDialog(dev('Pixel_13'))");
  assert.match(field('#modal').innerHTML,/id="bootnow"\s*>/);
  run("action('boot','Pixel_1'); action('boot','Pixel_1')");
  assert.deepEqual(requests.filter(x=>x.action==='boot').map(x=>x.p.name),['Pixel_1']);
  assert.equal(run("busy.Pixel_13"), undefined);
  assert.equal(run("busy.Pixel_1"), '启动中');
});

test('deletion confirms once without typing and targets the displayed device', async () => {
  for (const ios of [false, true]) {
    const { run, field, requests } = environment();
    const modal = field('#modal');
    modal.showModal = () => { modal.open = true; };
    modal.close = () => { modal.open = false; };
    run(`devices = [{name:'Pixel_1', deviceId:'original'}];
      iosInfo.devices = [{id:'A',name:'Demo',state:'Shutdown'}, {id:'B',name:'Demo',state:'Shutdown'}];
      renderIOS = () => {};`);
    const open = ios ? "action('iosDelete','B')" : "action('deleteDevice','Pixel_1')";
    await run(open);
    assert.match(modal.innerHTML, ios ? /删除设备 Demo/ : /删除设备 Pixel_1/);
    assert.match(modal.innerHTML, /确定删除/);
    assert.doesNotMatch(modal.innerHTML, /<input|disabled/);
    await run("action('dismiss')");
    assert.equal(requests.length, 1);
    await run(open);
    run("action('submit', '', document.querySelector('#modal [data-action=\"submit\"]'))");
    assert.equal(requests.length, 2);
    assert.equal(requests[1].action, ios ? 'iosDelete' : 'deleteDevice');
    assert.deepEqual({ ...requests[1].p }, ios ? {id:'B',name:'Demo'} : {name:'Pixel_1',deviceId:'original'});
  }
});

test('global capture switch needs no host or iOS device and selects the system stream', async () => {
  const { run, receive, requests } = environment();
  run("env={}; page='devices'; var switchInput = {checked:true,dataset:{globalCapture:''}}");
  const start = run("changeGlobalCapture(switchInput)");
  assert.equal(requests.at(-1).action, 'globalCapture');
  assert.deepEqual({...requests.at(-1).p}, {enabled:true,confirmed:true});
  receive({id:requests.at(-1).id,value:{global:true,name:'Wi-Fi',hosts:[]}});
  await start;
  assert.equal(run('origin'), '系统代理 · Mac 与模拟器');
  assert.match(run('globalSwitch()'),/checked/);
  const stop = run("switchInput.checked=false; changeGlobalCapture(switchInput)");
  receive({id:requests.at(-1).id,value:null});
  await stop;
  assert.equal(run('origin'), '');
  assert.doesNotMatch(run('globalSwitch()'),/checked/);
});
