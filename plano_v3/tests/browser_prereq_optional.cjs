const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const net = require('node:net');
const { spawn } = require('node:child_process');
const { chromium } = require('C:/Users/jeanm/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');

const root = path.resolve(__dirname, '..');
const out = fs.mkdtempSync(path.join(os.tmpdir(), 'plano-prereq-optional-'));
const database = path.join(out, 'test.db');
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

(async () => {
  const probe = net.createServer();
  await new Promise(resolve => probe.listen(0, '127.0.0.1', resolve));
  const port = probe.address().port;
  await new Promise(resolve => probe.close(resolve));
  const base = `http://127.0.0.1:${port}`;
  const seed = `from tracker import db\nfrom app import create_app\nimport sys\ndb.initialize(sys.argv[1])\ncreate_app(sys.argv[1]).run(host='127.0.0.1',port=int(sys.argv[2]),debug=False,use_reloader=False)`;
  const log = fs.openSync(path.join(out, 'server.log'), 'w');
  const server = spawn(process.env.PLANO_TEST_PYTHON || 'python', ['-u', '-c', seed, database, String(port)], {
    cwd: root, windowsHide: true, stdio: ['ignore', log, log], env: { ...process.env, PYTHONUTF8: '1' },
  });
  let browser;
  try {
    let ready = false;
    for (let attempt = 0; attempt < 100; attempt++) {
      try {
        const response = await fetch(`${base}/api/diagnostics`);
        if (response.ok) { ready = true; break; }
      } catch {}
      await pause(100);
    }
    assert(ready, 'isolated server did not start');
    browser = await chromium.launch({ channel: 'msedge', headless: true });
    const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const response = await context.request.post(`${base}/api/objectives`, {
      data: { operation_key: 'browser-prereq-objective', document: {
        schema_version: 1,
        objective: { title: 'Objetivo de teste', description: '', stages: [{
          key: 'etapa', title: 'Etapa', tasks: [
            { key: 'base', title: 'Revisar a base', planned_minutes: 30, source: null },
            { key: 'aplicar', title: 'Aplicar o conteúdo', planned_minutes: 60, source: null, requires: ['base'] },
          ],
        }] },
      } },
    });
    assert(response.ok(), await response.text());
    const objective = await response.json();

    await page.goto(`${base}/`);
    await page.locator('#activity-kind').selectOption('task');
    await page.locator('#today-objective').selectOption(String(objective.id));
    await page.waitForFunction(() => Array.from(document.querySelector('#today-objective-stage')?.options || [])
      .some(option => option.value === 'etapa'));
    await page.locator('#today-objective-stage').selectOption('etapa');
    const checkbox = page.locator('[data-objective-task="aplicar"]');
    await checkbox.waitFor();
    assert.equal(await checkbox.isDisabled(), false);
    assert.match(await checkbox.evaluate(element => element.closest('label').innerText), /Recomendado antes: Revisar a base/);
    await checkbox.check();
    assert.equal(await checkbox.isChecked(), true);
    assert.deepEqual(errors, []);
    console.log('Browser optional prerequisites: task remains selectable and shows its recommended prerequisite.');
  } finally {
    await browser?.close();
    server.kill();
    fs.closeSync(log);
    fs.rmSync(out, { recursive: true, force: true });
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
