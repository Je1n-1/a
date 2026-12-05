// Phase 3: the legacy page redirects while project APIs remain available.
const assert=require('node:assert/strict');
const os=require('node:os');
const path=require('node:path');
const net=require('node:net');
const {spawn,spawnSync}=require('node:child_process');
const {chromium}=require('C:/Users/jeanm/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');

const root=path.resolve(__dirname,'..');
const out=fsPath=>path.join(os.tmpdir(),fsPath);
const testDir=require('node:fs').mkdtempSync(out('plano-project-redirect-'));
const database=path.join(testDir,'test.db');
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));

(async()=>{
  const probe=net.createServer();
  await new Promise(resolve=>probe.listen(0,'127.0.0.1',resolve));
  const port=probe.address().port;
  await new Promise(resolve=>probe.close(resolve));
  const base=`http://127.0.0.1:${port}`;
  const seed=`from tracker import db\nfrom app import create_app\nimport sys\ndb.initialize(sys.argv[1])\ncreate_app(sys.argv[1]).run(host='127.0.0.1',port=int(sys.argv[2]),debug=False,use_reloader=False)`;
  const log=require('node:fs').openSync(path.join(testDir,'server.log'),'w');
  const server=spawn(process.env.PLANO_TEST_PYTHON||'python',['-u','-c',seed,database,String(port)],{
    cwd:root,windowsHide:true,stdio:['ignore',log,log],env:{...process.env,PYTHONUTF8:'1'},
  });
  let browser;
  try{
    let ready=false;
    for(let i=0;i<100;i++){
      try{const response=await fetch(base+'/api/diagnostics');if(response.ok){ready=true;break;}}catch{}
      await pause(100);
    }
    assert(ready,'test server did not start');
    browser=await chromium.launch({channel:'msedge',headless:true});
    const context=await browser.newContext({viewport:{width:1280,height:900}});
    const page=await context.newPage();
    const projectResponse=await context.request.post(base+'/api/projects',{data:{name:'Projeto preservado'}});
    assert(projectResponse.ok(),await projectResponse.text());
    const project=await projectResponse.json();
    const stepResponse=await context.request.post(base+`/api/projects/${project.id}/steps`,{data:{name:'Etapa de teste'}});
    assert(stepResponse.ok(),await stepResponse.text());
    const step=await stepResponse.json();

    const legacy=await context.request.get(base+`/projects?project=${project.id}`,{maxRedirects:0});
    assert.equal(legacy.status(),301);
    assert.equal(legacy.headers().location,'/objectives');
    await page.goto(base+`/projects?project=${project.id}`);
    await page.waitForURL('**/objectives');
    assert.equal(await page.getByRole('heading',{name:'Plano.',exact:true}).innerText(),'Plano.');
    assert.deepEqual(await page.locator('nav a').allTextContents(),['Hoje','Plano','Disciplinas','Análises']);

    const projects=await (await context.request.get(base+'/api/projects')).json();
    assert(projects.some(item=>item.id===project.id));
    const detail=await (await context.request.get(base+`/api/projects/${project.id}`)).json();
    assert.equal(detail.steps[0].id,step.id);
    assert.deepEqual(await page.locator('.project-card').count(),0);
    console.log(JSON.stringify({passed:true,redirect:legacy.status(),projectApiPreserved:true}));
  }finally{
    if(browser)await browser.close();
    if(server.exitCode===null)spawnSync('taskkill',['/PID',String(server.pid),'/T','/F'],{windowsHide:true,stdio:'ignore'});
  }
})().catch(error=>{console.error(error);process.exitCode=1;});
