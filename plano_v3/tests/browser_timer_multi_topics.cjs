const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const net = require('node:net');
const {spawn, spawnSync} = require('node:child_process');
const {chromium} = require('C:/Users/jeanm/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');

const root = path.resolve(__dirname, '..');
const out = fs.mkdtempSync(path.join(os.tmpdir(), 'plano-multi-topics-'));
const database = path.join(out, 'test.db');
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
function query(sql, params = []) {
  const code = 'import json,sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.row_factory=sqlite3.Row; rows=[dict(r) for r in c.execute(sys.argv[2],json.loads(sys.argv[3]))]; c.commit(); print(json.dumps(rows))';
  const result = spawnSync(process.env.PLANO_TEST_PYTHON || 'python', ['-c', code, database, sql, JSON.stringify(params)], {cwd: root, encoding: 'utf8'});
  assert.equal(result.status, 0, result.stderr);
  return JSON.parse(result.stdout);
}

(async () => {
  const probe = net.createServer();
  await new Promise(resolve => probe.listen(0, '127.0.0.1', resolve));
  const port = probe.address().port;
  await new Promise(resolve => probe.close(resolve));
  const base = `http://127.0.0.1:${port}`;
  const seed = `from tracker import db\nfrom app import create_app\nimport sys\ndb.initialize(sys.argv[1])\ncreate_app(sys.argv[1]).run(host='127.0.0.1',port=int(sys.argv[2]),debug=False,use_reloader=False)`;
  const log = fs.openSync(path.join(out, 'server.log'), 'w');
  const server = spawn(process.env.PLANO_TEST_PYTHON || 'python', ['-u', '-c', seed, database, String(port)], {cwd: root, windowsHide: true, stdio: ['ignore', log, log], env: {...process.env, PYTHONUTF8: '1'}});
  let browser;
  try {
    let ready = false;
    for (let attempt = 0; attempt < 100; attempt++) {
      try { if ((await fetch(`${base}/api/diagnostics`)).ok) { ready = true; break; } } catch {}
      await pause(100);
    }
    assert(ready, 'isolated server did not start');
    browser = await chromium.launch({channel: 'msedge', headless: true});
    const context = await browser.newContext({viewport: {width: 1440, height: 1000}});
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const course = await (await context.request.post(`${base}/api/courses`, {data: {name: 'Curso de teste'}})).json();
    const subject = await (await context.request.post(`${base}/api/subjects`, {data: {course_id: course.id, name: 'Circuitos'}})).json();
    const first = await (await context.request.post(`${base}/api/topics`, {data: {subject_id: subject.id, name: 'Lei de Ohm'}})).json();
    const second = await (await context.request.post(`${base}/api/topics`, {data: {subject_id: subject.id, name: 'Circuito série'}})).json();
    const now = new Date().toISOString();
    query('INSERT INTO study_routes(subject_id,title,content_signature,created_at,updated_at) VALUES (?,?,?,?,?)', [subject.id, 'Roteiro de teste', 'test-signature', now, now]);
    const routeId = query('SELECT id FROM study_routes WHERE subject_id=?', [subject.id])[0].id;
    const moduleA = query('INSERT INTO study_route_modules(route_id,module_key,title,position) VALUES (?,?,?,?) RETURNING id', [routeId, 'fundamentos', 'Fundamentos', 0])[0].id;
    const moduleB = query('INSERT INTO study_route_modules(route_id,module_key,title,position) VALUES (?,?,?,?) RETURNING id', [routeId, 'aplicacoes', 'Aplicações', 1])[0].id;
    query('INSERT INTO study_route_items(module_id,topic_id,item_key,position) VALUES (?,?,?,?)', [moduleA, first.id, 'lei_de_ohm', 0]);
    query('INSERT INTO study_route_items(module_id,topic_id,item_key,position) VALUES (?,?,?,?)', [moduleB, second.id, 'circuito_serie', 0]);

    await page.goto(`${base}/`);
    await page.locator('#activity-kind').selectOption('study');
    await page.locator('#today-course').selectOption(String(course.id));
    await page.locator('#today-subject').selectOption(String(subject.id));
    await page.waitForSelector('.topic-multi-picker .topic-select-group');
    assert.equal(await page.locator('.topic-select-group legend').allTextContents().then(xs => xs.join('|')), 'Fundamentos|Aplicações');
    await page.locator(`[data-topic-choice=""][value="${first.id}"]`).check();
    await page.locator(`[data-topic-choice][value="${second.id}"]`).check();
    await page.locator('#start-button').click();
    await page.waitForFunction(async () => (await (await fetch('/api/timer')).json())?.status === 'running');
    const running = await (await context.request.get(`${base}/api/timer`)).json();
    assert.deepEqual(running.topic_ids, [first.id, second.id]);
    await pause(1300);
    await page.locator('#timer-actions [data-action="finish"]').click();
    await page.waitForSelector('#common-dialog .finish-tasks');
    assert.equal(await page.locator('#common-dialog .finish-task-row').count(), 2);
    await page.locator(`#common-dialog [name="topic-${first.id}-completed"]`).selectOption('true');
    await page.locator('#common-dialog button[type="submit"]').click();
    await page.locator('#common-dialog').waitFor({state: 'hidden'});
    const recent = (await (await context.request.get(`${base}/api/sessions/recent`)).json())[0];
    assert.equal(recent.effective_seconds >= 1, true);
    const linked = query('SELECT topic_id FROM session_topic_links WHERE session_id=? ORDER BY position', [recent.id]);
    assert.deepEqual(linked.map(row => row.topic_id), [first.id, second.id]);
    const rows = query('SELECT id,completed,needs_review FROM topics WHERE id IN (?,?) ORDER BY id', [first.id, second.id]);
    assert.deepEqual(rows.map(row => [row.completed, row.needs_review]), [[1, 0], [0, 0]]);
    assert.deepEqual(errors, []);
    console.log('PASS: roteiro agrupado, seleção múltipla, finalização individual e preservação do total.');
  } finally {
    if (browser) await browser.close();
    server.kill();
    fs.closeSync(log);
    fs.rmSync(out, {recursive: true, force: true});
  }
})().catch(error => { console.error(error); process.exit(1); });
