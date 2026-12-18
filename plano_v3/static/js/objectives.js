import {$, esc, api, send, duration, dialog, toast} from './api.js';
import {icon} from './icons.js';
import {ObjectiveEditor} from './objective-editor.js';

document.body.classList.add('objectives-page');
const root = $('#objectives-app');
const labels = {not_started:'Não iniciado', in_progress:'Em andamento', completed:'Concluído'};
const kinds = {subject:'Disciplina', topic:'Conteúdo', project:'Projeto', step:'Etapa de projeto'};
let current = null, objectives = [], currentKind = 'all', busy = false, stageFilter = '', stateFilter = '', requestSequence = 0;
let batchMode = false, batchSelect = new Set();
const tasks = () => current?.stages.flatMap(s => s.tasks) || [];
const progress = value => `<progress class="objective-progress" max="100" value="${value}" aria-label="${value}% concluído">${value}%</progress>`;
const hours = value => value ? duration(value) : '0 h';
const badge = t => `<span class="objective-status ${t.status}">${labels[t.status]}</span>`;
const sourceLabel = s => `${kinds[s.kind]}: ${s.name}${s.parent ? ' · '+s.parent : ''}`;
const sourceLink = s => s.url ? `<a href="${esc(s.url)}">↗ ${esc(sourceLabel(s))}</a>` : esc(sourceLabel(s));
function deadlineStatus(o) {
  if (o.plan_kind !== 'project' || !o.deadline) return '';
  const days = Number(o.days_remaining);
  const cls = days < 0 ? 'deadline-late' : days <= 7 ? 'deadline-soon' : 'deadline-ok';
  const label = days < 0 ? `Atrasado ${Math.abs(days)} ${Math.abs(days) === 1 ? 'dia' : 'dias'}`
    : days === 0 ? 'Prazo hoje' : `${days} ${days === 1 ? 'dia restante' : 'dias restantes'}`;
  return `<span class="plan-deadline ${cls}">${esc(label)}</span>`;
}
function formattedDeadline(value) {
  if (!value) return '';
  const [year, month, day] = value.split('-');
  return `${day}/${month}/${year}`;
}

function fail(error) {
  $('#objectives-error').textContent = error.message || String(error);
  $('#objectives-error').scrollIntoView({block:'nearest'});
}
function show(view, scroll = true) {
  for (const name of ['overview','detail','create']) $('#objective'+(name==='overview'?'s-overview':'-'+name)).hidden = name !== view;
  $('#objectives-error').textContent = '';
  if (scroll) window.scrollTo({top:0});
}
function navigate(view, id = current?.id, replace = false) {
  const params = new URLSearchParams();
  if (id) params.set('objective', id);
  if (view !== 'overview') params.set('view', view);
  if ($('#objectives-archived').checked) params.set('archived', '1');
  if (currentKind !== 'all') params.set('kind', currentKind);
  history[replace ? 'replaceState' : 'pushState'](null, '', '/objectives'+(params.size?'?'+params:''));
  show(view);
}
function renderTree() {
  const total = objectives.reduce((count, objective) => count + 1 + (objective.children?.length || 0), 0);
  $('#objective-count').textContent = total;
  $('#plan-kind-filter').querySelectorAll('[data-kind]').forEach(button => {
    const active = button.dataset.kind === currentKind;
    button.classList.toggle('active', active);
    button.setAttribute('aria-pressed', String(active));
  });
  if (!objectives.length) {
    const noun = currentKind === 'project' ? 'projeto' : currentKind === 'objective' ? 'objetivo' : 'caminho';
    $('#objective-tree').innerHTML = '<p class="muted">'+($('#objectives-archived').checked?'Nenhum item arquivado.':`Nenhum ${noun} nesta lista.`)+'</p>';
    return;
  }
  $('#objective-tree').innerHTML = objectives.map(o => {
    const isSelected = current?.id === o.id;
    const hasChildren = o.children?.length > 0;
    const childOpen = hasChildren && o.children.some(child => child.id === current?.id);
    const childrenHtml = hasChildren ? o.children.map(child => {
      const selected = current?.id === child.id;
      return `<button class="objective-card objective-card-child" data-select="${child.id}" aria-pressed="${selected}">
        <span class="objective-card-body"><strong>${esc(child.title)}</strong>
          <span class="objective-kind-label">${child.plan_kind==='project'?'Projeto':'Objetivo'}</span><span class="objective-card-meta">${child.completed}/${child.task_count} afazeres · ${child.progress}%</span>${deadlineStatus(child)}${progress(child.progress)}</span>
        <span class="objective-card-percent">${child.progress}%</span>
      </button>`;
    }).join('') : '';
    const addButton = !o.archived_at
      ? `<button class="button secondary small objective-add-child" data-add-child="${o.id}">＋ Subobjetivo</button>` : '';
    return `<details class="objective-tree-group" ${isSelected || childOpen ? 'open' : ''}>
      <summary class="objective-card objective-card-main ${isSelected?'is-selected':''}" data-select-main="${o.id}">
        <span class="objective-card-icon" aria-hidden="true">${icon(o.progress===100?'check':'target')}</span>
        <span class="objective-card-body"><strong>${esc(o.title)}</strong>
          <span class="objective-kind-label">${o.plan_kind==='project'?'Projeto':'Objetivo'}</span><span class="objective-card-meta">${o.completed}/${o.task_count} afazeres · ${hours(o.planned_minutes*60)} previstas</span>${deadlineStatus(o)}${progress(o.progress)}</span>
        <span class="objective-card-percent">${o.progress}%</span>
      </summary>
      <div class="objective-children">${childrenHtml}${addButton}</div>
    </details>`;
  }).join('');
  $('#objective-tree').querySelectorAll('summary[data-select-main]').forEach(el => {
    el.addEventListener('click', async event => {
      event.preventDefault();
      if (busy) return;
      busy = true;
      try { await select(Number(el.dataset.selectMain)); }
      catch (error) { fail(error); }
      finally { busy = false; }
    });
  });
}
function nextTask(o) {
  const task = o.next_task;
  if (!task) return `<strong class="objective-next">${o.blocked_count?'Nenhum próximo afazer sugerido':'Caminho concluído'}</strong>`;
  const stage = o.stages.find(s => s.id === task.stage_id);
  return `<button class="objective-next" data-action="jump" data-task-id="${task.id}">${esc(task.title)}</button><span class="objective-next-note">${task.needs_review?'Revisão pendente':`Etapa ${(stage?.position||0)+1} · ${esc(stage?.title||'')}`}</span>`;
}
function timeExplanation() {
  return '<details class="objective-explanation"><summary>Como o progresso e as horas são calculados</summary><p>O percentual considera afazeres concluídos. A revisão é uma marca separada. Itens vinculados acompanham o estado na disciplina ou no projeto.</p><p>O total do objetivo conta cada sessão uma vez. Quando a sessão tem vários afazeres, cada afazer mostra sua fatia do mesmo tempo; por isso, totais de itens ou etapas com vínculos sobrepostos não devem ser somados. As Análises também exibem essas fatias sem criar sessões adicionais.</p></details>';
}
function renderSelected() {
  const panel = $('#objective-selected'), o = current;
  if (!o) {
    panel.innerHTML = `<div class="objective-empty"><span class="empty-symbol" aria-hidden="true">◎</span><p class="eyebrow">SEU PRÓXIMO PASSO</p><h2>O que você quer ser capaz de fazer?</h2><p>Transforme essa intenção em etapas e afazeres. Aproveite seus estudos atuais ou crie um caminho independente.</p><button class="button primary" data-action="new-main">＋ Criar meu primeiro objetivo</button><span class="small-note muted">Você conversa com a IA que preferir e importa a proposta aqui.</span></div>`;
    return;
  }
  const activity = tasks().filter(t => t.status !== 'not_started' || t.needs_review).slice(0,3);
  const prog = o.aggregate_progress ?? o.progress;
  const progNote = (o.aggregate_task_count && o.aggregate_task_count !== o.task_count)
    ? `<small class="muted">${o.aggregate_completed} de ${o.aggregate_task_count} afazeres (incluindo subobjetivos)</small>`
    : '';
  panel.innerHTML = `<p class="eyebrow">${o.plan_kind==='project'?'PROJETO':'OBJETIVO'} SELECIONADO</p><h2 class="objective-selected-title">${esc(o.title)}</h2><p class="muted">${esc(o.description)}</p>
    <div class="objective-progress-large"><p class="eyebrow">${o.plan_kind==='project'?'PROGRESSO DO PROJETO':'PROGRESSO DO OBJETIVO'}</p><div><strong>${prog}%</strong>${progress(prog)}</div>${progNote}</div>
    <div class="objective-metrics"><div><small>HORAS PREVISTAS</small><strong>${hours(o.planned_minutes*60)}</strong></div><div><small>HORAS REGISTRADAS</small><strong>${hours(o.effective_seconds)}</strong></div><div><small>PRÓXIMO AFAZER</small>${nextTask(o)}</div></div>
    ${o.plan_kind==='project'&&o.deadline?`<div class="objective-deadline-summary"><div><small>PRAZO</small><strong>${esc(formattedDeadline(o.deadline))}</strong></div><div><small>SITUAÇÃO DO PRAZO</small>${deadlineStatus(o)}</div></div>`:''}
    <button class="button primary" data-action="detail">Ver ${o.plan_kind==='project'?'projeto':'objetivo'} completo <span aria-hidden="true">→</span></button>
    <div class="objective-recent"><p class="eyebrow">${activity.length?'SEU AVANÇO NO CAMINHO':'POR ONDE COMEÇAR'}</p>${activity.length?activity.map(t=>`<div class="objective-recent-row"><span>${t.status==='completed'?'✓':'○'} &nbsp; ${esc(t.title)}</span>${t.needs_review?'<span class="objective-review-flag">Revisar</span>':badge(t)}</div>`).join(''):`<p class="muted">${esc(o.next_task?.description || 'Abra o objetivo para conferir as etapas e seus requisitos.')}</p>`}</div>${timeExplanation()}`;
}
function taskRow(t) {
  const requires = t.requires.map(key=>tasks().find(x=>x.task_key===key)).filter(Boolean);
  const linked = !!t.source;
  const check = t.source
    ? `<span class="objective-check ${t.status==='completed'?'done':''}" title="Conclusão acompanhada no registro vinculado" aria-label="${labels[t.status]} na origem">${t.status==='completed'?'✓':''}</span>`
    : batchMode
      ? `<input type="checkbox" class="batch-check" data-task-id="${t.id}" aria-label="Selecionar ${esc(t.title)}" ${batchSelect.has(t.id)?'checked':''}>`
      : `<input type="checkbox" data-complete="${t.id}" aria-label="Concluir ${esc(t.title)}" ${t.status==='completed'?'checked':''} ${current.archived_at?'disabled':''}>`;
  return `<article class="objective-task ${batchMode&&!linked?'batch-selectable':''}" id="objective-task-${t.id}" data-task="${t.id}" tabindex="-1">${check}
    <div><h3>${esc(t.title)}</h3><p>${esc(t.description)}</p></div>
    <div class="objective-source">${t.source?sourceLink(t.source):'<span class="muted">Afazer independente</span>'}${t.source&&t.status==='completed'?'<span class="source-completed">✓ Concluído na origem</span>':''}${requires.map(r=>`<button class="objective-requirement ${t.pending_requires.includes(r.task_key)?'pending':''}" data-action="jump" data-task-id="${r.id}" title="Ir para o afazer recomendado">${t.pending_requires.includes(r.task_key)?'Recomendado antes':r.needs_review?'Revisar':'✓ Pré-requisito'}: ${esc(r.title)}</button>`).join('')}</div>
    <div class="task-time"><small>Previstas</small>${hours(t.planned_minutes*60)}</div><div class="task-time"><small>Registradas</small>${t.source||t.effective_seconds?hours(t.effective_seconds):'—'}</div>
    <div class="objective-task-controls"><button class="objective-status ${t.status}" data-action="task" data-task-id="${t.id}" aria-label="Estado e revisão de ${esc(t.title)}" ${batchMode?'disabled':''}>${labels[t.status]} <span aria-hidden="true">⌄</span></button>${t.needs_review?'<span class="objective-review-flag">⚑ Revisar depois</span>':''}</div></article>`;
}
function linkedProjectsSection(o) {
  const projects = o.projects || [];
  const rows = projects.map(p => {
    const count = Number(p.step_count) || 0;
    const completed = Number(p.completed_steps) || 0;
    const pct = count ? Math.round(100 * completed / count) : 0;
    const statusText = p.deleted_at ? 'Na lixeira' : p.archived_at ? 'Arquivado' : labels[p.status] || p.status;
    const statusClass = p.deleted_at || p.archived_at ? 'inactive' : p.status;
    const url = p.plan_objective_id
      ? `/objectives?${p.plan_archived_at?'archived=1&':''}${p.plan_objective_kind==='project'?'kind=project&':''}objective=${p.plan_objective_id}&view=detail`
      : '/objectives?kind=project';
    return `<article class="objective-linked-project">
      <div class="objective-linked-project-heading"><div><h3>${esc(p.name)}</h3><span class="objective-project-status ${statusClass}">${esc(statusText)}</span></div>
        <a class="text-button" href="${url}">Abrir projeto ↗</a></div>
      <div class="objective-project-meta"><span>${completed} de ${count} etapas concluídas</span><strong>${duration(p.effective_seconds)} registrados</strong></div>
      <progress max="100" value="${pct}" aria-label="${pct}% das etapas do projeto concluídas"></progress>
    </article>`;
  }).join('');
  return `<section class="objective-linked-projects" aria-labelledby="objective-projects-title">
    <div class="section-heading"><div><h2 id="objective-projects-title">Projetos</h2><p class="muted">Projetos que contribuem para este objetivo.</p></div>
      ${!o.archived_at ? '<button class="button secondary small" data-action="manage-projects">Gerenciar</button>' : ''}</div>
    ${rows || '<p class="muted objective-project-empty">Nenhum projeto vinculado a este objetivo.</p>'}
    ${projects.some(p => p.archived_at || p.deleted_at) ? '<p class="field-help">Projetos arquivados ou na lixeira continuam vinculados e voltarão às opções quando forem restaurados.</p>' : ''}
    <p class="field-help">O tempo vem das sessões do relógio. Ele é informativo e não altera o progresso do objetivo.</p>
  </section>`;
}
function linkedContentsSection(o) {
  const contents = o.contents || [];
  const rows = contents.map(item => {
    const kind = item.kind === 'subject' ? 'Disciplina' : 'Tópico';
    const status = labels[item.status] || item.status || '';
    return `<article class="objective-content-row">
      <span class="objective-content-kind">${kind}</span>
      <div class="objective-content-name"><a href="${esc(item.url)}">${esc(item.name)}</a><small>${esc(item.parent || '')}</small></div>
      ${status ? `<span class="objective-content-status ${esc(item.status)}">${esc(status)}</span>` : ''}
    </article>`;
  }).join('');
  return `<section class="objective-linked-contents" aria-labelledby="objective-contents-title">
    <div class="section-heading"><div><h2 id="objective-contents-title">Conhecimentos necessários</h2><p class="muted">Disciplinas e tópicos relevantes para este objetivo.</p></div>
      ${!o.archived_at ? '<button class="button secondary small" data-action="manage-contents">Gerenciar</button>' : ''}</div>
    <div class="objective-content-list">${rows || '<p class="muted objective-content-empty">Nenhum conhecimento vinculado.</p>'}</div>
  </section>`;
}
function renderDetail(reset = false) {
  const o = current, panel = $('#objective-detail');
  if (!o) return;
  const opened = new Set([...panel.querySelectorAll('details[open][data-stage]')].map(x=>x.dataset.stage));
  const fresh = reset || panel.dataset.objective !== String(o.id);
  panel.dataset.objective = o.id;
  panel.innerHTML = `<a class="text-button" href="/objectives?objective=${o.id}" data-action="home">← Meus objetivos</a>
    <header class="page-heading"><div><p class="eyebrow">${o.archived_at?'OBJETIVO ARQUIVADO':'OBJETIVO DE ESTUDO'}</p><h1>${esc(o.title)}<span>.</span></h1><p class="muted">${esc(o.description)}</p></div><div class="actions"><button class="button secondary" data-action="metadata">Editar</button><button class="button secondary small" data-action="batch-toggle" ${!tasks().some(t=>!t.source)||o.archived_at?'disabled':''}>${batchMode?'Sair da seleção':'Selecionar afazeres'}</button><button class="button primary" data-action="revise" ${o.archived_at?'disabled':''}>↻ Revisar caminho</button><button class="icon-button" data-action="options" aria-label="Mais opções do objetivo">⋯</button></div></header>
    <div class="card objective-summary"><div><small>Progresso do objetivo</small><div class="summary-progress"><strong>${o.progress}%</strong>${progress(o.progress)}</div></div><div><small>Horas previstas</small><strong>${hours(o.planned_minutes*60)}</strong></div><div><small>Horas registradas</small><strong>${hours(o.effective_seconds)}</strong></div><div><small>Próximo afazer</small>${nextTask(o)}</div></div>
    <div class="objective-tools"><h2>Etapas do objetivo</h2><div class="actions"><button class="text-button" data-action="expand">Expandir todas</button><label class="sr-only" for="objective-stage-filter">Filtrar etapa</label><select id="objective-stage-filter"><option value="">Todas as etapas</option>${o.stages.map(s=>`<option value="${s.id}" ${stageFilter===String(s.id)?'selected':''}>${esc(s.title)}</option>`).join('')}</select><label class="sr-only" for="objective-state-filter">Filtrar estado</label><select id="objective-state-filter"><option value="">Todos os estados</option>${Object.entries({...labels,review:'Revisar depois',blocked:'Requisitos pendentes'}).map(([key,title])=>`<option value="${key}" ${stateFilter===key?'selected':''}>${title}</option>`).join('')}</select></div></div>
    <div id="objective-stage-list">${o.stages.filter(s=>!stageFilter||stageFilter===String(s.id)).map(s=>{
      const filtered = s.tasks.filter(t=>!stateFilter || (stateFilter==='review'?t.needs_review:stateFilter==='blocked'?t.pending_requires.length>0&&t.status!=='completed':t.status===stateFilter));
      if (!filtered.length) return '';
      const isOpen = stageFilter||stateFilter||(fresh?s.completed<s.tasks.length||s.tasks.some(t=>t.needs_review):opened.has(String(s.id)));
      return `<details class="objective-stage" data-stage="${s.id}" ${isOpen?'open':''}><summary><span class="objective-stage-number ${s.completed===s.tasks.length?'done':''}">${s.completed===s.tasks.length?'✓':s.position+1}</span><div><h3>${s.position+1}. ${esc(s.title)}</h3><p>${esc(s.description)}</p></div><small><b>${s.completed} de ${s.tasks.length} afazeres</b><span>${hours(s.effective_seconds)} / ${hours(s.planned_minutes*60)}</span></small></summary><div class="objective-task-list">${filtered.map(taskRow).join('')}</div></details>`;
    }).join('') || '<p class="muted">Nenhum afazer neste filtro.</p>'}</div>${linkedContentsSection(o)}${linkedProjectsSection(o)}${timeExplanation()}`;
}
async function loadList() {
  const params = new URLSearchParams();
  if ($('#objectives-archived').checked) params.set('archived','1');
  if (currentKind !== 'all') params.set('kind',currentKind);
  objectives = await api('/objectives'+(params.size?'?'+params:''));
}
async function select(id, view='overview', push=true) {
  if (batchMode && current?.id !== id) exitBatchMode();
  const sequence = ++requestSequence;
  const value = await api('/objectives/'+id);
  if (sequence!==requestSequence) return;
  current = value;
  $('#objectives-archived').checked = !!value.archived_at;
  await loadList();
  renderTree();renderSelected();renderDetail(true);
  if (push) navigate(view); else show(view);
}
async function home(push=true) {
  await loadList();
  const all = objectives.flatMap(objective=>[objective,...(objective.children||[])]);
  const id = all.find(objective=>objective.id===current?.id)?.id || objectives[0]?.id;
  if (id) await select(id,'overview',push);
  else {current=null;renderTree();renderSelected();if(push)navigate('overview',null);else show('overview');}
  editor.resumeBanner();
}
function jump(id) {
  stageFilter='';stateFilter='';renderDetail();
  if ($('#objective-detail').hidden) navigate('detail');
  const row = $('#objective-task-'+id);
  if (!row) return;
  row.closest('details').open=true;
  row.scrollIntoView({block:'center',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'});
  row.focus({preventScroll:true});row.classList.add('objective-highlight');
}
async function refresh(value) {
  current=value;await loadList();renderTree();renderSelected();renderDetail();
}
function exitBatchMode() {
  batchMode = false;
  document.body.classList.remove('batch-mode');
  batchSelect.clear();
  $('#batch-bar')?.remove();
  renderDetail();
}
function enterBatchMode() {
  if (!current || current.archived_at || !tasks().some(t => !t.source)) return;
  batchMode = true;
  document.body.classList.add('batch-mode');
  batchSelect.clear();
  renderDetail();
  $('#batch-bar')?.remove();
  const bar = document.createElement('div');
  bar.id = 'batch-bar';
  bar.className = 'batch-bar';
  bar.innerHTML = `<span id="batch-count" role="status">0 afazeres selecionados</span>
    <div class="batch-actions"><label class="sr-only" for="batch-status">Novo estado dos afazeres selecionados</label>
      <select id="batch-status"><option value="">Novo estado…</option><option value="in_progress">Marcar em andamento</option><option value="completed">Marcar como concluído</option><option value="not_started">Marcar como não iniciado</option></select>
      <button class="button primary small" id="batch-apply" disabled>Aplicar</button><button class="button ghost small" id="batch-cancel">Cancelar</button></div>`;
  document.body.appendChild(bar);
  $('#batch-cancel').onclick = exitBatchMode;
  $('#batch-status').onchange = () => {
    $('#batch-apply').disabled = !$('#batch-status').value || !batchSelect.size;
  };
  $('#batch-apply').onclick = async () => {
    const status = $('#batch-status').value;
    if (!status || !batchSelect.size || !current || busy) return;
    const selectedCount = batchSelect.size;
    busy = true;
    $('#batch-apply').disabled = true;
    try {
      const value = await send(`/objectives/${current.id}/tasks`, {
        updates: [...batchSelect].map(task_id => ({task_id, status})),
        version: current.version,
      }, 'PATCH');
      await refresh(value);
      exitBatchMode();
      toast(`${selectedCount} afazer(es) atualizado(s).`);
    } catch (caught) {
      let error = caught;
      if (error.status === 409) {
        try {
          await refresh(await api('/objectives/'+current.id));
          exitBatchMode();
          error.message = 'Este objetivo mudou em outra aba. O caminho foi atualizado; selecione novamente os afazeres que deseja alterar.';
        } catch (refreshError) { error = refreshError; }
      }
      fail(error);
    } finally {
      busy = false;
      const apply = $('#batch-apply');
      if (apply) apply.disabled = !$('#batch-status').value || !batchSelect.size;
    }
  };
}
async function mutateTask(t, values) {
  const id=current.id, version=current.version;
  try {await refresh(await send(`/objectives/${id}/tasks/${t.id}`,{version,...values},'PATCH'));}
  catch(e) {
    if (e.status===409) {
      await refresh(await api('/objectives/'+id));
      e.message='Este item mudou em outra aba. O caminho foi atualizado; reabra o item para conferir antes de alterar.';
    }
    throw e;
  }
}
function editTask(t) {
  const source = t.source, archived=!!current.archived_at;
  const el=dialog(t.title,`${source?`<div class="task-origin">${sourceLink(source)}<p>O estado vem deste registro: <strong>${labels[t.status]}</strong>.</p></div>`:`<label>Estado<select name="status" ${archived?'disabled':''}>${Object.entries(labels).map(([v,l])=>`<option value="${v}" ${t.status===v?'selected':''}>${l}</option>`).join('')}</select></label>`}<p class="muted">${esc(t.description)}</p><label class="check-line"><input type="checkbox" name="needs_review" ${t.needs_review?'checked':''} ${archived?'disabled':''}> Revisar depois</label><p class="field-help">Marcar revisão mantém a conclusão.${source?.kind==='topic'?' A revisão também aparece no conteúdo da disciplina.':''}</p>`,archived?null:async values=>{
    await mutateTask(t,{...(!source?{status:values.status}:{}),needs_review:values.needs_review==='on',source_version:source?.version});
    toast('Afazer atualizado.');
  });
  return el;
}
function editMetadata() {
  const id=current.id, version=current.version;
  dialog('Editar objetivo',`<label>Objetivo<input name="title" value="${esc(current.title)}" maxlength="200" required></label><label>Resultado esperado<textarea name="description" maxlength="5000">${esc(current.description)}</textarea></label>`,async values=>refresh(await send('/objectives/'+id,{...values,version},'PATCH')));
}
async function openManageProjects() {
  const obj = current;
  let projects;
  try { projects = await api('/projects'); }
  catch (error) { toast(error.message); return; }
  const linked = new Set((obj.projects || []).filter(p => !p.archived_at && !p.deleted_at).map(p => p.id));
  const options = projects.map(p => `<label class="objective-project-option"><input type="checkbox" name="project_${p.id}" value="${p.id}" ${linked.has(p.id)?'checked':''}><span>${esc(p.name)}</span>${p.status?`<small>${esc(labels[p.status]||p.status)}</small>`:''}</label>`).join('');
  const inactive = (obj.projects || []).filter(p => p.archived_at || p.deleted_at);
  const content = `<p class="field-help">Selecione os projetos ligados a <strong>${esc(obj.title)}</strong>. Sessões e etapas continuam registradas na origem.</p>
    <div class="objective-project-picker">${options || '<p class="muted">Nenhum projeto ativo disponível.</p>'}</div>
    ${inactive.length?`<p class="field-help">${inactive.length} projeto(s) arquivado(s) ou na lixeira permanecem vinculados e não podem ser selecionados até serem restaurados.</p>`:''}`;
  dialog('Projetos do objetivo', content, async values => {
    const project_ids = projects.filter(p => {
      const selected = values[`project_${p.id}`];
      return selected === 'on' || selected === String(p.id);
    }).map(p => p.id);
    await refresh(await send(`/objectives/${obj.id}/projects`, {project_ids, version:obj.version}, 'PUT'));
    toast('Projetos atualizados.');
  });
}
async function openManageContents() {
  const obj = current;
  let sources;
  try { sources = (await api('/objectives/context')).sources; }
  catch (error) { toast(error.message); return; }
  const subjects = sources.filter(source => source.kind === 'subject');
  const topics = sources.filter(source => source.kind === 'topic');
  const linked = new Set((obj.contents || []).map(item => `${item.kind}:${item.source_id ?? (item.kind === 'subject' ? item.subject_id : item.topic_id)}`));
  const options = (items, kind) => items.map(item => {
    const key = `${kind}:${item.id}`;
    const selected = linked.has(key);
    return `<label class="objective-content-option"><input type="checkbox" name="${kind}_${item.id}" value="${item.id}" ${selected?'checked':''}>
      <span><strong>${esc(item.name)}</strong><small>${esc(item.parent || '')}${item.course?' · '+esc(item.course):''}</small></span>
      <small>${esc(labels[item.status] || item.status || '')}</small></label>`;
  }).join('');
  const content = `<p class="field-help">Marque as disciplinas e os tópicos que serão necessários para este objetivo. Eles não criam afazeres nem alteram o progresso.</p>
    <div class="objective-content-picker">
      <section class="objective-content-group"><h3>Disciplinas</h3>${options(subjects,'subject') || '<p class="muted">Nenhuma disciplina cadastrada.</p>'}</section>
      <section class="objective-content-group"><h3>Tópicos</h3>${options(topics,'topic') || '<p class="muted">Nenhum tópico cadastrado.</p>'}</section>
    </div>`;
  dialog('Conhecimentos necessários', content, async values => {
    const items = [
      ...subjects.filter(item => values[`subject_${item.id}`] === 'on' || values[`subject_${item.id}`] === String(item.id)).map(item => ({kind:'subject',id:item.id})),
      ...topics.filter(item => values[`topic_${item.id}`] === 'on' || values[`topic_${item.id}`] === String(item.id)).map(item => ({kind:'topic',id:item.id})),
    ];
    await refresh(await send(`/objectives/${obj.id}/contents`, {items,version:obj.version}, 'PUT'));
    toast('Conhecimentos atualizados.');
  });
}
function options() {
  const id=current.id, version=current.version, archived=!current.archived_at;
  dialog(archived?'Arquivar objetivo':'Restaurar objetivo',`<p>${archived?'O caminho sai da lista principal. Os afazeres e seus vínculos permanecem guardados.':'O caminho voltará à lista principal.'}</p>`,async()=>{
    await send('/objectives/'+id,{version,archived},'PATCH');$('#objectives-archived').checked=false;await home();
  },archived?'Arquivar':'Restaurar');
}
const editor = new ObjectiveEditor({
  show:()=>navigate('create'), fail,
  saved:async value=>{current=value;currentKind=value.plan_kind||'objective';$('#objectives-archived').checked=false;await loadList();renderTree();renderSelected();stageFilter='';stateFilter='';renderDetail(true);navigate('detail');toast(value.plan_kind==='project'?'Projeto salvo.':'Objetivo salvo.');},
});
root.addEventListener('click',async event=>{
  const button=event.target.closest('[data-action],[data-select],[data-add-child],[data-kind]');
  if(!button||busy)return;
  event.preventDefault();busy=true;
  $('#objectives-error').textContent='';
  try {
    if(button.dataset.kind!==undefined){currentKind=button.dataset.kind;current=null;await home();return;}
    if(button.dataset.select){await select(Number(button.dataset.select));return;}
    if(button.dataset.addChild){await editor.start({parent_id:Number(button.dataset.addChild)});return;}
    const action=button.dataset.action;
    if(action==='new'||action==='new-main')await editor.start();
    else if(action==='new-project')await editor.start({plan_kind:'project'});
    else if(action==='home'){if(batchMode)exitBatchMode();await home();}
    else if(action==='detail'){await select(current.id,'detail');}
    else if(action==='jump')jump(Number(button.dataset.taskId));
    else if(action==='expand')$('#objective-detail').querySelectorAll('details[data-stage]').forEach(el=>el.open=true);
    else if(action==='metadata')editMetadata();
    else if(action==='manage-projects')await openManageProjects();
    else if(action==='manage-contents')await openManageContents();
    else if(action==='options')options();
    else if(action==='batch-toggle'){if(batchMode)exitBatchMode();else enterBatchMode();return;}
    else if(action==='task')editTask(tasks().find(t=>t.id===Number(button.dataset.taskId)));
    else if(action==='revise')await editor.revise(current);
    else await editor.action(action,button);
  }catch(e){fail(e);}finally{busy=false;}
});
root.addEventListener('change',async event=>{
  const el=event.target;
  if(el.matches('.batch-check')&&batchMode){
    const id=Number(el.dataset.taskId);
    if(el.checked)batchSelect.add(id);else batchSelect.delete(id);
    $('#batch-count').textContent=`${batchSelect.size} afazeres selecionados`;
    $('#batch-apply').disabled=!$('#batch-status').value||!batchSelect.size;
    return;
  }
  if(el.id==='objective-stage-filter'){stageFilter=el.value;renderDetail();return;}
  if(el.id==='objective-state-filter'){stateFilter=el.value;renderDetail();return;}
  if(el.id==='objectives-archived'){try{current=null;await home();}catch(e){fail(e);}return;}
  if(!el.dataset.complete)return;
  if(busy){renderDetail();return;}
  busy=true;
  try{const t=tasks().find(t=>t.id===Number(el.dataset.complete));await mutateTask(t,{status:el.checked?'completed':'not_started'});}
  catch(e){renderDetail();fail(e);}finally{busy=false;}
});
async function route() {
  if(batchMode)exitBatchMode();
  const q=new URLSearchParams(location.search),id=Number(q.get('objective'));
  currentKind=['objective','project'].includes(q.get('kind'))?q.get('kind'):'all';
  $('#objectives-archived').checked=q.get('archived')==='1';
  if(q.get('view')==='create' && editor.hasDraft())await editor.resume(false);
  else if(id)await select(id,q.get('view')==='detail'?'detail':'overview',false);
  else await home(false);
  editor.resumeBanner();
}
window.addEventListener('popstate',()=>route().catch(fail));
document.addEventListener('visibilitychange',async()=>{
  if(document.hidden||busy||!$('#objective-create').hidden||$('#common-dialog').open||!current)return;
  try {await refresh(await api('/objectives/'+current.id));}catch(e){fail(e);}
});
route().catch(fail);
