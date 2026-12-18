const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const net = require('node:net');
const {spawn} = require('node:child_process');
const {chromium} = require('C:/Users/jeanm/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');

const root = path.resolve(__dirname, '..');
const out = fs.mkdtempSync(path.join(os.tmpdir(), 'plano-analytics-items-'));
const database = path.join(out, 'test.db');
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

(async () => {
  const probe = net.createServer();
  await new Promise(resolve => probe.listen(0, '127.0.0.1', resolve));
  const port = probe.address().port;
  await new Promise(resolve => probe.close(resolve));
  const base = `http://127.0.0.1:${port}`;
  const code = `from tracker import db\nfrom app import create_app\nimport sys\ndb.initialize(sys.argv[1])\ncreate_app(sys.argv[1]).run(host='127.0.0.1',port=int(sys.argv[2]),debug=False,use_reloader=False)`;
  const log = fs.openSync(path.join(out, 'server.log'), 'w');
  const server = spawn(process.env.PLANO_TEST_PYTHON || 'python', ['-u', '-c', code, database, String(port)], {
    cwd: root, windowsHide: true, stdio: ['ignore', log, log], env: {...process.env, PYTHONUTF8:'1'},
  });
  let browser;
  try {
    let ready=false;
    for(let i=0;i<100;i++){try{if((await fetch(`${base}/api/diagnostics`)).ok){ready=true;break;}}catch{} await pause(100);}
    assert(ready,'isolated server did not start');
    browser=await chromium.launch({channel:'msedge',headless:true});
    const context=await browser.newContext({viewport:{width:1440,height:1000}});
    const page=await context.newPage();
    const errors=[]; page.on('pageerror',error=>errors.push(error.message));
    const create=async(path,data)=>{const response=await context.request.post(`${base}/api${path}`,{data});assert(response.ok(),await response.text());return response.json();};
    const objective=await create('/objectives',{operation_key:'browser-analytics',document:{schema_version:1,objective:{title:'Automação',description:'',stages:[{key:'base',title:'Fundamentos',tasks:[
      {key:'a',title:'Afazer A',planned_minutes:90,source:null},{key:'b',title:'Afazer B',planned_minutes:60,source:null},{key:'c',title:'Afazer C',planned_minutes:30,source:null},
    ]}]}}});
    const course=await create('/courses',{name:'Curso'});
    const subject=await create('/subjects',{course_id:course.id,name:'Circuitos'});
    const topic=await create('/topics',{subject_id:subject.id,name:'Lei de Ohm'});
    await create('/sessions/manual',{operation_key:'browser-analytics-session',mode:'duration',date:new Date().toISOString().slice(0,10),duration_seconds:10800,
      subject_id:subject.id,topic_id:topic.id,objective_id:objective.id,objective_stage_key:'base',objective_task_keys:['a','b','c'],
      time_split:{mode:'manual',items:[{kind:'task',key:'a',minutes:90},{kind:'task',key:'b',minutes:60},{kind:'task',key:'c',minutes:30},{kind:'topic',key:topic.id,minutes:90}]}});
    const day=new Date().toISOString().slice(0,10);
    await page.goto(`${base}/analytics?start=${day}&end=${day}&objective_id=${objective.id}&task_key=b`);
    await page.locator('.analysis-disclosure').nth(2).locator(':scope > summary').click();
    await page.locator('#history-body tr[data-session-id]').waitFor();
    assert.match(await page.locator('#filter-context').textContent(),/Afazer B/);
    assert.match(await page.locator('#history-body').textContent(),/Automação.*Fundamentos/s);
    assert.match(await page.locator('#history-body').textContent(),/Afazeres: Afazer B/);
    assert.equal((await page.locator('#metric-period').textContent()).trim(),'01:00:00');
    await page.locator('.analysis-filter-disclosure > summary').click();
    await page.locator('#analytics-task').selectOption('');
    await page.locator('#analytics-filters button[type="submit"]').click();
    await page.locator('#history-body tr[data-session-id]').waitFor();
    await page.locator('.history-actions summary').click();
    await page.locator('[data-split]').click();
    const splitDialog=page.locator('#common-dialog');
    await splitDialog.locator('[name="time_split_mode"][value="manual"]').check();
    await splitDialog.locator('button[type="submit"]').click();
    await splitDialog.waitFor({state:'hidden'});
    const savedSession=await (await context.request.get(`${base}/api/sessions/1`)).json();
    assert.deepEqual(savedSession.task_links.map(item=>item.allocated_seconds),[5400,3600,1800]);
    await page.setViewportSize({width:360,height:900});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'analytics page overflows at 360px');
    await page.locator('.analysis-disclosure').nth(1).locator(':scope > summary').click();
    await page.locator('#breakdown').selectOption('task');
    assert.match(await page.locator('#subject-chart').textContent(),/Afazer B/);
    assert.deepEqual(errors,[]);
    console.log('Analytics item filters: OK at 1440px and 360px');
  } finally {
    if(browser) await browser.close();
    server.kill();
    fs.closeSync(log);
    fs.rmSync(out,{recursive:true,force:true});
  }
})().catch(error=>{console.error(error);process.exitCode=1;});
