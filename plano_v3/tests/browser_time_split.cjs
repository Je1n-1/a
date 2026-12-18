const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const net = require('node:net');
const {spawn, spawnSync} = require('node:child_process');
const {chromium} = require('C:/Users/jeanm/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');

const root = path.resolve(__dirname, '..');
const out = fs.mkdtempSync(path.join(os.tmpdir(), 'plano-time-split-'));
const database = path.join(out, 'test.db');
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

function query(sql, params = []) {
  const code = 'import json,sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.row_factory=sqlite3.Row; print(json.dumps([dict(r) for r in c.execute(sys.argv[2],json.loads(sys.argv[3]))]))';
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
  const server = spawn(process.env.PLANO_TEST_PYTHON || 'python', ['-u', '-c', seed, database, String(port)], {
    cwd: root, windowsHide: true, stdio: ['ignore', log, log], env: {...process.env, PYTHONUTF8: '1'},
  });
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
    const response = await context.request.post(`${base}/api/objectives`, {data: {
      operation_key: 'browser-time-split-objective', document: {
        schema_version: 1,
        objective: {title: 'Divisão de tempo', description: '', stages: [{key: 'etapa', title: 'Etapa', tasks: [
          {key: 'a', title: 'Afazer A', planned_minutes: 90, source: null},
          {key: 'b', title: 'Afazer B', planned_minutes: 60, source: null},
          {key: 'c', title: 'Afazer C', planned_minutes: 30, source: null},
        ]}]},
      },
    }});
    assert(response.ok(), await response.text());
    const objective = await response.json();
    const courseResponse = await context.request.post(`${base}/api/courses`, {data: {name: 'Curso teste'}});
    assert(courseResponse.ok(), await courseResponse.text());
    const course = await courseResponse.json();
    const subjectResponse = await context.request.post(`${base}/api/subjects`, {data: {course_id: course.id, name: 'Circuitos'}});
    assert(subjectResponse.ok(), await subjectResponse.text());
    const subject = await subjectResponse.json();
    const topicResponse = await context.request.post(`${base}/api/topics`, {data: {subject_id: subject.id, name: 'Lei de Ohm'}});
    assert(topicResponse.ok(), await topicResponse.text());
    const topic = await topicResponse.json();

    await page.goto(`${base}/`);
    await page.locator('#activity-kind').selectOption('task');
    await page.locator('#today-objective').selectOption(String(objective.id));
    await page.waitForFunction(() => Array.from(document.querySelector('#today-objective-stage')?.options || [])
      .some(option => option.value === 'etapa'));
    await page.locator('#today-objective-stage').selectOption('etapa');
    for (const key of ['a', 'b', 'c']) await page.locator(`[data-objective-task="${key}"]`).check();
    await page.locator('#start-button').click();
    await page.waitForFunction(async () => {
      const response = await fetch('/api/timer');
      return (await response.json())?.status === 'running';
    });
    await pause(1500);
    await page.locator('#timer-actions [data-action="finish"]').click();
    const finishSplit = page.locator('#common-dialog [data-time-split]');
    await finishSplit.waitFor();
    assert.equal(await finishSplit.locator('[name="time_split_mode"][value="equal"]').isChecked(), true);
    await finishSplit.locator('[name="time_split_mode"][value="manual"]').check();
    for (const [key, minutes] of [['a', 90], ['b', 60], ['c', 30]]) {
      await finishSplit.locator(`[data-split-minutes][data-kind="task"][data-key="${key}"]`).fill(String(minutes));
    }
    await page.setViewportSize({width: 360, height: 900});
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), 'finish dialog overflows at 360px');
    await page.locator('#common-dialog button[type="submit"]').click();
    await page.locator('#common-dialog').waitFor({state: 'hidden'});
    const timerSession = (await (await context.request.get(`${base}/api/sessions/recent`)).json())[0];
    assert(timerSession.id);
    const timerRows = query('SELECT task_key,allocated_seconds FROM session_task_links WHERE session_id=? ORDER BY task_key', [timerSession.id]);
    const timerSeconds = query('SELECT effective_seconds FROM study_sessions WHERE id=?', [timerSession.id])[0].effective_seconds;
    assert.equal(timerRows.reduce((sum, row) => sum + row.allocated_seconds, 0), timerSeconds);

    await page.setViewportSize({width: 1440, height: 1000});
    await page.locator('#manual-session').click();
    await page.locator('#common-dialog [name="subject_id"]').selectOption(String(subject.id));
    await page.waitForFunction(id => Array.from(document.querySelector('#common-dialog [data-topic]')?.options || [])
      .some(option => option.value === String(id)), topic.id);
    await page.locator('#common-dialog [data-topic]').selectOption(String(topic.id));
    await page.locator('#common-dialog [name="objective_id"]').selectOption(String(objective.id));
    await page.locator('#common-dialog [name="objective_stage_key"]').selectOption('etapa');
    await page.locator('#common-dialog [name="objective_task_key"]').selectOption('a');
    const manualSplit = page.locator('#common-dialog [data-time-split]');
    await manualSplit.waitFor();
    await page.locator('#common-dialog [name="minutes"]').fill('60');
    await manualSplit.locator('[name="time_split_mode"][value="manual"]').check();
    await manualSplit.locator('[data-kind="task"][data-key="a"]').fill('90');
    await manualSplit.locator(`[data-kind="topic"][data-key="${topic.id}"]`).fill('30');
    await page.locator('#common-dialog button[type="submit"]').click();
    await page.locator('#common-dialog').waitFor({state: 'hidden'});
    const manualSession = (await (await context.request.get(`${base}/api/sessions/recent`)).json())[0];
    assert.equal(manualSession.source, 'manual');
    const taskSeconds = query('SELECT allocated_seconds FROM session_task_links WHERE session_id=? AND task_key=?', [manualSession.id, 'a'])[0].allocated_seconds;
    const topicSeconds = query('SELECT allocated_seconds FROM session_topic_links WHERE session_id=? AND topic_id=?', [manualSession.id, topic.id])[0].allocated_seconds;
    assert.equal(taskSeconds, manualSession.effective_seconds);
    assert.equal(topicSeconds, manualSession.effective_seconds);
    assert.deepEqual(errors, []);
    console.log('Browser time split: timer finish, manual registration, proportional weights, and 360px layout passed.');
  } finally {
    await browser?.close();
    server.kill();
    fs.closeSync(log);
    fs.rmSync(out, {recursive: true, force: true});
  }
})().catch(error => {console.error(error); process.exitCode = 1;});
