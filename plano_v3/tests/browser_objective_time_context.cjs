const assert=require('node:assert/strict'),fs=require('node:fs'),os=require('node:os'),path=require('node:path'),net=require('node:net');
const {spawn}=require('node:child_process');
const {chromium}=require('C:/Users/jeanm/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const root=path.resolve(__dirname,'..'),out=fs.mkdtempSync(path.join(os.tmpdir(),'plano-objective-context-'));
const database=path.join(out,'test.db'),pause=ms=>new Promise(r=>setTimeout(r,ms));
(async()=>{
 const probe=net.createServer();await new Promise(r=>probe.listen(0,'127.0.0.1',r));const port=probe.address().port;await new Promise(r=>probe.close(r));const base=`http://127.0.0.1:${port}`;
 const seed=`from tracker import db\nfrom app import create_app\nimport sys\ndb.initialize(sys.argv[1])\ncreate_app(sys.argv[1]).run(host='127.0.0.1',port=int(sys.argv[2]),debug=False,use_reloader=False)`;
 const log=fs.openSync(path.join(out,'server.log'),'w'),server=spawn(process.env.PLANO_TEST_PYTHON||'python',['-u','-c',seed,database,String(port)],{cwd:root,windowsHide:true,stdio:['ignore',log,log],env:{...process.env,PYTHONUTF8:'1'}});let browser;
 try{
  let ready=false;for(let i=0;i<100;i++){try{const r=await fetch(base+'/api/diagnostics');if(r.ok){ready=true;break;}}catch{}await pause(100);}assert(ready,'isolated server did not start');
  browser=await chromium.launch({channel:'msedge',headless:true});const ctx=await browser.newContext({viewport:{width:1440,height:1000}}),page=await ctx.newPage(),errors=[];page.setDefaultTimeout(10000);page.on('pageerror',e=>errors.push(e.message));
  const post=async(route,data)=>{const r=await ctx.request.post(base+'/api'+route,{data});assert(r.ok(),await r.text());return r.json();};
 const doc=title=>({schema_version:1,objective:{title,description:'',stages:[{key:'etapa',title:'Etapa',tasks:[{key:'tarefa',title:'Tarefa',planned_minutes:60,source:null},{key:'segunda',title:'Segunda tarefa',planned_minutes:30,source:null},{key:'bloqueada',title:'Tarefa bloqueada',planned_minutes:15,source:null,requires:['tarefa']}]}]}});
  const main=await post('/objectives',{document:doc('Meta profissional'),operation_key:'main'}),sub=await post('/objectives',{document:doc('Fundamentos elétricos'),operation_key:'sub',parent_id:main.id});
  await page.goto(base+'/');await page.locator('#today-objective').waitFor();
  assert.equal(await page.locator('#objective-context').isVisible(),true);
  assert.match(await page.locator('#today-objective').locator('option').allTextContents().then(x=>x.join(' | ')),/Meta profissional.*Fundamentos elétricos/);
  await page.locator('[data-queue-free]').click();await page.locator('#today-objective').selectOption(String(sub.id));await page.locator('#today-objective-stage').selectOption('etapa');await page.locator('[data-objective-task="tarefa"]').waitFor();await page.locator('[data-objective-task="tarefa"]').check();await page.locator('[data-objective-task="segunda"]').check();assert.equal(await page.locator('[data-objective-task="bloqueada"]').isDisabled(),true);await page.locator('#start-button').click();
  await page.locator('.active-objective').filter({hasText:'Fundamentos elétricos'}).waitFor();await page.getByText('Afazer: Tarefa').waitFor();await page.waitForTimeout(1200);
  await page.locator('[data-action="finish"]').click();await page.locator('#common-dialog textarea[name="note"]').fill('Sessão visual');await page.locator('#common-dialog button[type="submit"]').click();await page.locator('#common-dialog').waitFor({state:'hidden'});
  const recent=await (await ctx.request.get(base+'/api/sessions/recent')).json();assert.equal(recent[0].objective_title,'Fundamentos elétricos');
  const detail=await (await ctx.request.get(base+`/api/objectives/${sub.id}`)).json(),stage=detail.stages[0];assert.ok(stage.tasks.find(t=>t.task_key==='tarefa').effective_seconds>0);assert.ok(stage.tasks.find(t=>t.task_key==='segunda').effective_seconds>0);assert.equal(stage.tasks.find(t=>t.task_key==='bloqueada').effective_seconds,0);
  await page.goto(base+'/analytics');await page.locator('.analysis-disclosure').filter({hasText:'Histórico de atividades'}).locator('summary').first().click();await page.locator('#history-body').filter({hasText:'Fundamentos elétricos'}).waitFor();
  await page.goto(base+'/');await page.locator('#manual-session').click();await page.locator('#common-dialog [name="objective_id"]').selectOption(String(main.id));await page.locator('#common-dialog [name="objective_stage_key"]').selectOption('etapa');await page.locator('#common-dialog [name="objective_task_key"]').selectOption('tarefa');await page.locator('#common-dialog [name="minutes"]').fill('2');await page.locator('#common-dialog button[type="submit"]').click();await page.locator('#common-dialog').waitFor({state:'hidden'});
  const sessions=await (await ctx.request.get(base+'/api/sessions/recent')).json();assert.equal(sessions[0].objective_title,'Meta profissional');assert.equal(sessions[0].objective_task_title,'Tarefa');assert.equal(sessions[1].objective_title,'Fundamentos elétricos');assert.equal(sessions[1].objective_task_title,'Tarefa');
  assert.deepEqual(errors,[]);
  console.log('Browser objective context: multi-task checklist, blocked task, timer attribution, hierarchy selector, manual session and no page errors.');
 }finally{await browser?.close();server.kill();fs.closeSync(log);fs.rmSync(out,{recursive:true,force:true});}
})().catch(e=>{console.error(e);process.exitCode=1;});
