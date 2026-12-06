// Phase 4 browser checks use only a temporary database and a random local port.
const assert=require('node:assert/strict'),fs=require('node:fs'),os=require('node:os'),path=require('node:path'),net=require('node:net');
const {spawn,spawnSync}=require('node:child_process');
const {chromium}=require('C:/Users/jeanm/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const root=path.resolve(__dirname,'..'),out=fs.mkdtempSync(path.join(os.tmpdir(),'plano-plan-kind-'));
const database=path.join(out,'test.db'),wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));

(async()=>{
  const probe=net.createServer();await new Promise(resolve=>probe.listen(0,'127.0.0.1',resolve));
  const port=probe.address().port;await new Promise(resolve=>probe.close(resolve));
  const base=`http://127.0.0.1:${port}`;
  const seed=`from tracker import db\nfrom app import create_app\nimport sys\ndb.initialize(sys.argv[1])\ncreate_app(sys.argv[1]).run(host='127.0.0.1',port=int(sys.argv[2]),debug=False,use_reloader=False)`;
  const log=fs.openSync(path.join(out,'server.log'),'w');
  const server=spawn(process.env.PLANO_TEST_PYTHON||'python',['-u','-c',seed,database,String(port)],{cwd:root,windowsHide:true,stdio:['ignore',log,log],env:{...process.env,PYTHONUTF8:'1'}});
  let browser;
  try{
    let ready=false;for(let i=0;i<100;i++){try{if((await fetch(base+'/api/diagnostics')).ok){ready=true;break;}}catch{}await wait(100);}assert(ready,'test server did not start');
    browser=await chromium.launch({channel:'msedge',headless:true});
    const context=await browser.newContext({viewport:{width:1360,height:1000}}),page=await context.newPage(),errors=[];
    page.on('pageerror',error=>errors.push(error.message));page.setDefaultTimeout(10000);
    const post=async(route,data)=>{const response=await context.request.post(base+'/api'+route,{data});assert(response.ok(),await response.text());return response.json();};
    const doc=title=>({schema_version:1,objective:{title,description:`Organizar e concluir ${title.toLowerCase()}.`,stages:[{key:'execucao',title:'Executar o caminho',description:'Realizar e conferir os afazeres.',tasks:[{key:'primeiro-passo',title:'Concluir o primeiro passo',description:'Registrar a execução e conferir o resultado.',planned_minutes:90,source:null,requires:[]}]}]}});
    const existingObjective=await post('/objectives',{document:doc('Objetivo de estudo'),operation_key:'objective-kind'});
    const existingProject=await post('/objectives',{document:doc('Projeto cadastrado'),operation_key:'project-kind',plan_kind:'project',deadline:'2099-12-31'});
    const onlyProjects=await (await context.request.get(base+'/api/objectives?kind=project')).json();
    const onlyObjectives=await (await context.request.get(base+'/api/objectives?kind=objective')).json();
    assert.deepEqual(onlyProjects.map(item=>item.id),[existingProject.id]);
    assert.deepEqual(onlyObjectives.map(item=>item.id),[existingObjective.id]);

    await page.goto(base+'/objectives');
    await page.locator('#objective-tree .objective-card-main').first().waitFor();
    assert.equal(await page.locator('a[href^="/projects"]:visible').count(),0);
    await page.locator('[data-kind="project"]').click();
    await page.locator('#objective-tree .objective-card-main').filter({hasText:'Projeto cadastrado'}).waitFor();
    await page.waitForFunction(()=>document.querySelectorAll('#objective-tree .objective-card-main').length===1);
    assert.match(await page.locator('#objective-tree .plan-deadline').innerText(),/^\d+ dias restantes$/);
    await page.locator('#objective-tree [data-select-main]').click();
    await page.locator('.objective-deadline-summary').waitFor();
    assert.match(await page.locator('.objective-deadline-summary').innerText(),/31\/12\/2099/);
    assert.match(await page.locator('.objective-deadline-summary').innerText(),/dias restantes/);
    assert.equal(new URL(page.url()).searchParams.get('kind'),'project');

    await page.locator('[data-kind="objective"]').click();
    await page.locator('#objective-tree .objective-card-main').filter({hasText:'Objetivo de estudo'}).waitFor();
    assert.equal(await page.locator('#objective-tree .objective-card-main').count(),1);
    assert.match(await page.locator('#objective-tree .objective-card-main').innerText(),/Objetivo de estudo/);
    await page.locator('[data-action="new-main"]').last().click();
    await page.locator('#objective-deadline-field').waitFor({state:'hidden'});
    await page.locator('#objective-create').getByRole('button',{name:'← Voltar para Objetivos'}).click();

    await page.locator('[data-kind="all"]').click();
    await page.locator('#objective-tree .objective-card-main').filter({hasText:'Projeto cadastrado'}).waitFor();
    await page.locator('[data-action="new-project"]').click();
    await page.locator('#objective-deadline-field').waitFor({state:'visible'});
    assert.match(await page.locator('#objective-create-title').innerText(),/Novo projeto com IA/);
    await page.locator('#objective-deadline').fill('2099-12-31');
    await page.locator('#objective-intention').fill('Quero construir um projeto de automação funcional.');
    await page.locator('[data-action="prompt"]').click();
    await page.locator('#objective-json').evaluate(element=>{element.closest('details').open=true;});
    await page.locator('#objective-json').fill(JSON.stringify(doc('Automação de teste')));
    await page.locator('[data-action="preview"]').click();
    await page.locator('#objective-review-panel').waitFor({state:'visible'});
    await page.locator('[data-action="confirm"]').click();
    await page.locator('#objective-detail').waitFor({state:'visible'});
    await page.locator('#objective-detail [data-action="home"]').click();
    await page.locator('#objectives-overview').waitFor({state:'visible'});
    await page.locator('.objective-deadline-summary').waitFor();
    assert.match(await page.locator('.objective-deadline-summary').innerText(),/31\/12\/2099/);
    assert.equal(new URL(page.url()).searchParams.get('kind'),'project');
    const saved=await (await context.request.get(base+'/api/objectives?kind=project')).json();
    assert(saved.some(item=>item.title==='Automação de teste'&&item.plan_kind==='project'&&item.deadline==='2099-12-31'));
    await post('/projects',{name:'Registro legado do relógio'});
    await page.goto(base+'/');
    await page.locator('#start-button').waitFor();
    await page.locator('#activity-kind').selectOption('project');
    const manageLink=page.locator('#project-choice a');
    await manageLink.waitFor();
    assert.equal(await manageLink.getAttribute('href'),'/objectives?kind=project');
    assert.equal(await page.locator('a[href^="/projects"]:visible').count(),0);
    assert.deepEqual(errors,[]);
    console.log(JSON.stringify({passed:true,filters:true,projectCreation:true,deadline:true,out}));
  }finally{
    if(browser)await browser.close();if(server.exitCode===null)spawnSync('taskkill',['/PID',String(server.pid),'/T','/F'],{windowsHide:true,stdio:'ignore'});fs.closeSync(log);
  }
})().catch(error=>{console.error(error);process.exitCode=1;});
