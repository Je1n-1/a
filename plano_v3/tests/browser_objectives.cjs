// End-to-end checks use an isolated database and a private port only.
const assert=require('node:assert/strict'),fs=require('node:fs'),os=require('node:os'),path=require('node:path'),net=require('node:net');
const {spawn,spawnSync}=require('node:child_process');
const {chromium}=require('C:/Users/jeanm/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const root=path.resolve(__dirname,'..'),out=fs.mkdtempSync(path.join(os.tmpdir(),'plano-objectives-'));
const database=path.join(out,'test.db'),pause=ms=>new Promise(r=>setTimeout(r,ms));
(async()=>{
 const probe=net.createServer();await new Promise(r=>probe.listen(0,'127.0.0.1',r));const port=probe.address().port;await new Promise(r=>probe.close(r));const base=`http://127.0.0.1:${port}`;
 const seed=`from tracker import db\nfrom app import create_app\nimport sys\ndb.initialize(sys.argv[1])\ncreate_app(sys.argv[1]).run(host='127.0.0.1',port=int(sys.argv[2]),debug=False,use_reloader=False)`;
 const log=fs.openSync(path.join(out,'server.log'),'w');const server=spawn(process.env.PLANO_TEST_PYTHON||'python',['-u','-c',seed,database,String(port)],{cwd:root,windowsHide:true,stdio:['ignore',log,log],env:{...process.env,PYTHONUTF8:'1'}});let browser;
 try{
  let ready=false;for(let i=0;i<100;i++){try{const r=await fetch(base+'/api/diagnostics');if(r.ok){ready=true;break;}}catch{}await pause(100);}assert(ready,'Server did not start');
  browser=await chromium.launch({channel:'msedge',headless:true});const ctx=await browser.newContext({viewport:{width:1440,height:1100}});const page=await ctx.newPage(),errors=[];page.setDefaultTimeout(10000);page.on('pageerror',e=>errors.push(e.message));
  const post=async(route,data)=>{const r=await ctx.request.post(base+'/api'+route,{data});assert(r.ok(),await r.text());return r.json();};
  const course=await post('/courses',{name:'Eletrotécnica'}),subject=await post('/subjects',{name:'Circuitos elétricos',course_id:course.id,academic_status:'completed'}),topic=await post('/topics',{subject_id:subject.id,name:'Sensores'});
  await post('/sessions/manual',{mode:'duration',date:'2026-11-04',duration_seconds:1500,subject_id:subject.id,topic_id:topic.id,operation_key:'seed-session'});
  const doc={schema_version:1,objective:{title:'Desenvolver uma automação funcional',description:'Construir, testar e documentar uma solução para um problema real.',stages:[{key:'definicao',title:'Definir o problema e o resultado esperado',description:'Entender a necessidade e definir o resultado.',tasks:[{key:'base',title:'Reaproveitar fundamentos elétricos',description:'Conhecimentos já concluídos no curso.',planned_minutes:120,source:{kind:'subject',id:subject.id},requires:[]},{key:'necessidade',title:'Descrever a necessidade',description:'Escolher o cenário de aplicação.',planned_minutes:60,source:null,requires:[]}]},{key:'construir',title:'Escolher componentes e desenhar o funcionamento',description:'Organizar os conhecimentos e desenvolver a solução.',tasks:[{key:'sensores',title:'Revisar opções de sensores',description:'Comparar alternativas.',planned_minutes:90,source:{kind:'topic',id:topic.id},requires:['base']},{key:'prototipo',title:'Construir o protótipo',description:'Aplicar os conhecimentos e registrar o funcionamento.',planned_minutes:240,source:null,requires:['sensores']}]},{key:'validar',title:'Testar e documentar',tasks:[{key:'testes',title:'Conferir os cenários previstos',description:'Registrar os resultados e os ajustes.',planned_minutes:120,source:null,requires:['prototipo']}]}]}};
  await page.goto(base+'/objectives');
  await page.getByRole('heading',{name:'O que você quer ser capaz de fazer?'}).waitFor();
  assert.deepEqual(await page.locator('nav a').allTextContents(),['Hoje','Plano','Disciplinas','Análises']);
  await page.locator('.page-heading [data-action="new-main"]').click();
  await page.locator('#objective-intention').fill('Quero desenvolver uma automação funcional.');
  await page.locator('.objective-extra').first().locator('summary').click();
  await page.locator('#objective-experience').fill('Conheço a lei de Ohm.');
  await page.locator('#objective-constraints').fill('Três horas por semana.');
  await page.locator('[data-action="prompt"]').click();
  await page.locator('#objective-prompt-panel').waitFor({state:'visible'});
  assert.match(await page.locator('#objective-prompt').inputValue(),/Circuitos elétricos/);
  assert.match(await page.locator('#objective-prompt').inputValue(),/Três horas/);
  await page.locator('#objective-file').setInputFiles({name:'objetivo.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify(doc))});
  await page.locator('#objective-review-panel').waitFor({state:'visible'});
  assert.equal(await page.locator('.objective-draft-task').count(),5);
  assert.equal(await page.locator('#objective-draft-stages input').count(),0);
  assert.equal(await page.locator('.objective-draft-stage[open]').count(),0);
  for(const width of [768,375,320]){
    await page.setViewportSize({width,height:1000});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'Import preview overflows at '+width);
  }
  await page.setViewportSize({width:1440,height:1100});
  await page.screenshot({path:path.join(out,'import.png'),fullPage:true});
  // Reload restores the unsaved AI conversation and preview without creating a goal.
  await page.reload();await page.locator('#objective-review-panel').waitFor({state:'visible'});
  assert.equal(await page.locator('#objective-constraints').inputValue(),'Três horas por semana.');
  assert.equal((await (await ctx.request.get(base+'/api/objectives')).json()).length,0);
  await page.locator('.objective-draft-stage summary').first().click();
  await page.locator('[data-action="draft-task"][data-key="necessidade"]').click();
  await page.locator('#common-dialog textarea[name="description"]').fill('Identificar uma situação real para automatizar.');
  await page.locator('#common-dialog button[type=submit]').click();
  await page.locator('#common-dialog').waitFor({state:'hidden'});
  await page.locator('[data-action="confirm"]').click();
  await page.locator('#objective-detail').waitFor({state:'visible'});
  await page.locator('#notifications').filter({hasText:'Objetivo salvo'}).waitFor();
  assert.equal(await page.locator('.objective-task').count(),5);
  assert.equal(await page.locator('.objective-task select').count(),0);
  const goalId=new URL(page.url()).searchParams.get('objective');
  const project=await post('/projects',{name:'Protótipo de automação',objective:'Construir a solução do objetivo'});
  const step=await post(`/projects/${project.id}/steps`,{name:'Montagem do protótipo'});
  await post('/sessions/manual',{mode:'duration',date:'2026-11-04',duration_seconds:600,project_id:project.id,step_id:step.id,operation_key:'linked-project-session'});
  const objectiveHoursBefore=(await page.locator('.objective-summary').innerText()).match(/25 min/);
  await page.locator('[data-action="manage-projects"]').click();
  await page.locator(`#common-dialog input[name="project_${project.id}"]`).check();
  const linkRequest=page.waitForRequest(req=>req.url().endsWith(`/api/objectives/${goalId}/projects`)&&req.method()==='PUT');
  await page.locator('#common-dialog button[type=submit]').click();
  assert.deepEqual(JSON.parse((await linkRequest).postData()).project_ids,[project.id]);
  await page.locator('#common-dialog').waitFor({state:'hidden'});
  await page.locator('.objective-linked-project').filter({hasText:'Protótipo de automação'}).waitFor();
  assert.match(await page.locator('.objective-linked-project').innerText(),/10 min registrados/);
  assert.equal((await page.locator('.objective-summary').innerText()).match(/25 min/)?.[0],objectiveHoursBefore?.[0]);
  const progressBeforeContents=await page.locator('.objective-summary').innerText();
  await page.locator('[data-action="manage-contents"]').click();
  await page.locator(`#common-dialog input[name="subject_${subject.id}"]`).check();
  await page.locator(`#common-dialog input[name="topic_${topic.id}"]`).check();
  const contentsRequest=page.waitForRequest(req=>req.url().endsWith(`/api/objectives/${goalId}/contents`)&&req.method()==='PUT');
  await page.locator('#common-dialog button[type=submit]').click();
  const contentsBody=JSON.parse((await contentsRequest).postData());
  assert.deepEqual(contentsBody.items,[{kind:'subject',id:subject.id},{kind:'topic',id:topic.id}]);
  await page.locator('#common-dialog').waitFor({state:'hidden'});
  await page.locator('.objective-content-row').filter({hasText:'Circuitos elétricos'}).waitFor();
  await page.locator('.objective-content-row').filter({hasText:'Sensores'}).waitFor();
  assert.equal(await page.locator('.objective-summary').innerText(),progressBeforeContents);
  const archiveProject=await ctx.request.patch(base+`/api/projects/${project.id}`,{data:{version:1,archived:true}});
  assert(archiveProject.ok(),await archiveProject.text());
  await page.reload();
  await page.locator('.objective-project-status.inactive').filter({hasText:'Arquivado'}).waitFor();
  await page.locator('[data-action="expand"]').click();
  const firstTask=page.locator('.objective-task').filter({hasText:'Descrever a necessidade'});
  await firstTask.locator('[data-complete]').check();
  await page.locator('#objective-detail .objective-summary').filter({hasText:'40%'}).waitFor();
  const linked=page.locator('.objective-task').filter({hasText:'Revisar opções de sensores'}).first();
  await linked.locator('[data-action="task"]').click();
  assert.equal(await page.locator('#common-dialog select[name="status"]').count(),0);
  await page.locator('#common-dialog input[name="needs_review"]').check();
  await page.locator('#common-dialog button[type=submit]').click();
  await page.locator('#common-dialog').waitFor({state:'hidden'});
  const topicRows=await (await ctx.request.get(base+'/api/topics')).json();
  assert.equal(topicRows[0].needs_review,1);
  await page.locator('#objective-state-filter').selectOption('review');
  assert.equal(await page.locator('.objective-task').count(),1);
  assert.equal(await page.locator('.objective-stage[open]').count(),1);
  await page.locator('#objective-state-filter').selectOption('');
  await page.locator('[data-action="expand"]').click();
  await page.screenshot({path:path.join(out,'detail.png'),fullPage:true});
  // Clicking a dependency reveals it even if its stage was collapsed.
  await page.locator('.objective-task').filter({hasText:'Construir o protótipo'}).first().locator('.objective-requirement').click();
  assert(await page.locator('.objective-highlight').isVisible());
  // Follow the exact linked topic and change it at the source.
  const sourceUrl=await linked.locator('.objective-source a').getAttribute('href');
  const sourcePage=await ctx.newPage();await sourcePage.goto(base+sourceUrl);
  await sourcePage.locator('#common-dialog [data-topic-id="'+topic.id+'"]').first().waitFor();
  await Promise.all([
    sourcePage.waitForResponse(r=>r.url().includes('/api/topics?')),
    sourcePage.locator('#common-dialog [data-topic-id="'+topic.id+'"][data-field="completed"]').check()
  ]);
  await sourcePage.close();
  await page.reload();
  await page.locator('#objective-detail .objective-summary').filter({hasText:'60%'}).waitFor();
  assert(await page.locator('.objective-task').filter({hasText:'Revisar opções de sensores'}).first().locator('.objective-review-flag').isVisible());
  // Add separate fixture goals only in this isolated test database.
  for(const [i,title] of ['Reaprender matemática para engenharia','Dominar eletrônica básica','Preparar-me para ensinar Física'].entries()){
    const other=structuredClone(doc);other.objective.title=title;
    await post('/objectives',{document:other,operation_key:'extra-'+i});
  }
  await page.locator('[data-action="home"]:visible').click();
  await page.locator('#objectives-overview').waitFor({state:'visible'});
  assert.equal(await page.locator('.objective-card').count(),4);
  for(const width of [768,375,320]){
    await page.setViewportSize({width,height:1000});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'Overview overflows at '+width);
  }
  await page.setViewportSize({width:1440,height:1100});
  await page.screenshot({path:path.join(out,'overview.png'),fullPage:true});
  await page.locator('[data-action="detail"]').click();
  await page.locator('[data-action="revise"]').click();
  await page.locator('#objective-review-panel').waitFor({state:'visible'});
  await page.locator('[data-action="draft-metadata"]').click();
  await page.locator('#common-dialog input[name="title"]').fill('Automação · caminho revisado');
  await page.locator('#common-dialog button[type=submit]').click();
  await page.locator('#common-dialog').waitFor({state:'hidden'});
  await page.locator('[data-action="confirm"]').click();
  await page.locator('#objective-detail h1').filter({hasText:'caminho revisado'}).waitFor();
  assert(await page.locator('.objective-task').filter({hasText:'Descrever a necessidade'}).locator('[data-complete]').isChecked());
  for(const width of [1440,768,375,320]){
    await page.setViewportSize({width,height:1000});
    const d=await page.evaluate(()=>({w:innerWidth,s:document.documentElement.scrollWidth}));
    assert(d.s<=d.w+1,JSON.stringify(d));
  }
  await page.locator('[data-action="expand"]').click();
  await page.screenshot({path:path.join(out,'mobile.png'),fullPage:true});
  await page.locator('.objective-task').last().scrollIntoViewIfNeeded();
  assert(await page.locator('.objective-task').last().isVisible());
  await page.setViewportSize({width:1440,height:1100});
  const beforeBatch=await (await ctx.request.get(base+`/api/objectives/${goalId}`)).json();
  const batchTaskId=key=>beforeBatch.stages.flatMap(stage=>stage.tasks).find(task=>task.task_key===key).id;
  await page.locator('[data-action="batch-toggle"]').click();
  assert.equal(await page.locator('.batch-check').count(),3);
  assert.equal(await page.locator(`.objective-task[data-task="${batchTaskId('base')}"] .batch-check`).count(),0);
  await page.locator(`.objective-task[data-task="${batchTaskId('prototipo')}"] .batch-check`).check();
  await page.locator(`.objective-task[data-task="${batchTaskId('testes')}"] .batch-check`).check();
  assert.match(await page.locator('#batch-count').innerText(),/2 afazeres selecionados/);
  await page.locator('#batch-status').selectOption('in_progress');
  assert.equal(await page.locator('#batch-apply').isDisabled(),false);
  await page.locator('#batch-apply').click();
  await page.locator('#batch-bar').waitFor({state:'detached'});
  const batchGoal=await (await ctx.request.get(base+`/api/objectives/${goalId}`)).json();
  assert.equal(batchGoal.stages.flatMap(stage=>stage.tasks).find(task=>task.task_key==='prototipo').status,'in_progress');
  assert.equal(batchGoal.stages.flatMap(stage=>stage.tasks).find(task=>task.task_key==='testes').status,'in_progress');
  await page.locator('[data-action="batch-toggle"]').click();
  await page.locator(`.objective-task[data-task="${batchTaskId('prototipo')}"] .batch-check`).check();
  await page.locator('#batch-cancel').click();
  await page.locator('#batch-bar').waitFor({state:'detached'});
  const afterCancel=await (await ctx.request.get(base+`/api/objectives/${goalId}`)).json();
  assert.equal(afterCancel.stages.flatMap(stage=>stage.tasks).find(task=>task.task_key==='prototipo').status,'in_progress');
  await page.locator('[data-action="options"]').click();
  await page.locator('#common-dialog button[type=submit]').click();
  await page.locator('#objectives-overview').waitFor({state:'visible'});
  // Archived direct links survive reload instead of selecting an unrelated goal.
  await page.goto(base+'/objectives?objective='+goalId+'&view=detail');
  await page.locator('#objective-detail').waitFor({state:'visible'});
  assert.match(await page.locator('#objective-detail .eyebrow').innerText(),/ARQUIVADO/);
  assert.match(await page.locator('#objective-detail h1').innerText(),/caminho revisado/);
  assert.equal(await page.locator('#objective-detail [data-action="manage-contents"]').count(),0);
  assert.equal(await page.locator('#objective-detail [data-action="manage-projects"]').count(),0);
  await page.locator('[data-action="options"]').click();
  await page.locator('#common-dialog button[type=submit]').click();
  await page.locator('#objectives-overview').waitFor({state:'visible'});
  // Back/forward returns to the objective screen rather than leaving the app.
  await page.locator('[data-action="detail"]').click();
  await page.locator('#objective-detail').waitFor({state:'visible'});
  await page.waitForURL(/view=detail/);await page.goBack();
  await page.locator('#objectives-overview').waitFor({state:'visible'});
  for(const url of ['/','/subjects','/projects','/analytics']){
    await page.goto(base+url);await page.locator('nav').waitFor();
    assert(await page.locator('nav a[href="/objectives"]').isVisible());
  }
  const treeParent=await post('/objectives',{document:doc,operation_key:'tree-parent'});
  const childDoc={schema_version:1,objective:{title:'Praticar a montagem do circuito',description:'Aplicar os fundamentos em uma etapa prática.',stages:[{key:'pratica',title:'Montagem prática',description:'Montar e observar o circuito.',tasks:[{key:'montar',title:'Montar o circuito de teste',description:'Conferir a ligação dos componentes.',planned_minutes:90,source:null,requires:[]}]}]}};
  await page.goto(base+'/objectives');
  const parentGroup=page.locator('.objective-tree-group').filter({hasText:'Desenvolver uma automação funcional'}).first();
  await parentGroup.locator('[data-add-child]').click();
  await page.locator('#objective-intention').fill('Praticar a montagem do circuito como parte da automação.');
  await page.locator('[data-action="prompt"]').click();
  await page.locator('#objective-json').evaluate(el=>{el.closest('details').open=true;});
  await page.locator('#objective-json').fill(JSON.stringify(childDoc));
  await page.locator('[data-action="preview"]').click();
  await page.locator('#objective-review-panel').waitFor({state:'visible'});
  await page.locator('#objective-confirm').click();
  await page.locator('#objective-detail').waitFor({state:'visible'});
  const childId=Number(new URL(page.url()).searchParams.get('objective'));
  assert.equal((await (await ctx.request.get(base+`/api/objectives/${childId}`)).json()).parent_id,treeParent.id);
  const childState=await (await ctx.request.get(base+`/api/objectives/${childId}`)).json();
  const childTask=childState.stages.flatMap(s=>s.tasks).find(t=>t.task_key==='montar');
  const completedChild=await ctx.request.patch(base+`/api/objectives/${childId}/tasks/${childTask.id}`,{data:{version:childState.version,status:'completed'}});
  assert(completedChild.ok(),await completedChild.text());
  await page.locator('[data-action="home"]:visible').click();
  const selectedParent=page.locator('.objective-tree-group').filter({hasText:'Desenvolver uma automação funcional'}).first();
  assert.equal(await selectedParent.locator('[data-add-child]').getAttribute('data-add-child'),String(treeParent.id));
  await selectedParent.locator(`.objective-card-child[data-select="${childId}"]`).waitFor();
  assert(await selectedParent.evaluate(el=>el.open));
  assert.equal(await selectedParent.locator(`.objective-card-child[data-select="${childId}"]`).getAttribute('aria-pressed'),'true');
  await selectedParent.locator('summary[data-select-main]').click();
  await page.waitForFunction(()=>document.querySelector('#objective-selected .objective-progress-large strong')?.textContent.trim()==='50%');
  assert.match(await page.locator('#objective-selected .objective-progress-large').innerText(),/3 de 6 afazeres \(incluindo subobjetivos\)/);
  await selectedParent.locator(`.objective-card-child[data-select="${childId}"]`).click();
  await page.waitForFunction(()=>document.querySelector('#objective-selected .objective-progress-large strong')?.textContent.trim()==='100%');
  assert.equal((await page.locator('#objective-selected .objective-progress-large strong').innerText()).trim(),'100%');
  assert.equal(await page.locator('#objective-selected .objective-progress-large small').count(),0);
  for(const width of [1440,768,375,320]){
    await page.setViewportSize({width,height:1000});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'Objective tree overflows at '+width);
  }
  await page.setViewportSize({width:1440,height:1000});
  await page.screenshot({path:path.join(out,'tree.png'),fullPage:true});
  await selectedParent.locator('summary[data-select-main]').click();
  await page.locator('.objective-tree-group[open]').filter({hasText:'Desenvolver uma automação funcional'}).waitFor();
  assert.deepEqual(errors,[]);console.log(JSON.stringify({passed:true,out,errors}));

 }finally{if(browser)await browser.close();if(server.exitCode===null)spawnSync('taskkill',['/PID',String(server.pid),'/T','/F'],{windowsHide:true,stdio:'ignore'});fs.closeSync(log);}
})().catch(e=>{console.error(e);process.exitCode=1;});
