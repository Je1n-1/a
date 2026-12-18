import {projectPicker} from './project-picker.js';
import {icon} from './icons.js';
import {enableBreakSound} from './break-alarm.js';
import {
  topicPicker
} from './topics.js';
import {loadStudyRoute} from './study-routes.js';
import {timeSplitMarkup, bindTimeSplit, collectTimeSplit} from './time-split.js';
import {
  publishTimer,
  notifySessionChange
} from './active-session.js';
import {
  $,
  esc,
  api,
  send,
  toast,
  dialog,
  duration,
  labels,
  validateTimer
} from './api.js';
import {
  clock,
  localInput
} from './study-format.js';
let subjects = [],
  reviewSubjects = new Set(),
  courses = [],
  objectivesList = [],
  suggestions = [],
  deadlineAlerts = [],
  timer = null,
  received = 0,
  busy = false,
  operationKey = crypto.randomUUID(),
  generation = 0,
  routeGeneration = 0,
  objectivePathGeneration = 0,
  objectiveDetails = null,
  stageTasksCache = {},
  selectedTaskKeys = new Set(),
  routeContext = null,
  routeSubjectId = null,
  queueOpen = new Map(),
  summaryBase = {today: {effective_seconds: 0}, week: {effective_seconds: 0}},
  summaryReceived = performance.now(),
  loaded = false;
const picker = topicPicker($('#start-topics'), {allowBulk: true});
const workPicker = projectPicker($('#project-choice'));
const isProject = () => $('#activity-kind').value === 'project';
const isTask = () => $('#activity-kind').value === 'task';
function updateStartAvailability() {
  if (isProject()) {
    const project = $('#project-choice [data-project]');
    $('#start-button').disabled = !project?.value || !!project?.disabled;
  } else if (isTask()) {
    $('#start-button').disabled = !$('#today-objective').value;
  } else {
    $('#start-button').disabled = !$('#today-subject').value;
  }
}
function activityMode() {
  const mode = $('#activity-kind').value;
  $('#study-choice').hidden = mode !== 'study';
  $('#project-choice').hidden = !isProject();
  $('#task-choice').hidden = !isTask();
  $('#study-choice').querySelectorAll('input,select,button').forEach(x=>x.disabled=mode !== 'study');
  $('#project-choice').querySelectorAll('input,select').forEach(x=>x.disabled=!isProject());
  $('#objective-context').hidden = !isTask();
  $('#start-button').innerHTML = icon('play') + (isProject() ? ' Iniciar trabalho' : isTask() ? ' Iniciar execução' : ' Iniciar estudo');
  paintSuggestions();
  updateStartAvailability();
}
$('#activity-kind').onchange = async () => {
  activityMode();
  operationKey = crypto.randomUUID();
  stageTasksCache = {};
  selectedTaskKeys.clear();
  if (isProject()) await workPicker.load();
  else if (!isTask()) await prepareTopic();
  updateStartAvailability();
};
activityMode();
$('#project-choice').addEventListener('change',updateStartAvailability);
$('#suggestions-list').addEventListener('click', async e => {
  const button = e.target.closest('[data-suggestion]');
  if (!button) return;
  const suggestion = JSON.parse(button.dataset.suggestion);
  $('#activity-kind').value = 'task';
  activityMode();
  operationKey = crypto.randomUUID();
  stageTasksCache = {};
  selectedTaskKeys.clear();
  populateObjectives(suggestion.objective_id);
  await loadObjectivePath(suggestion.objective_id, suggestion.stage_key, [suggestion.task_key]);
  $('#selection-card').scrollIntoView({behavior:'smooth',block:'start'});
  updateStartAvailability();
});
const liveSeconds = () => Math.max(0, Math.floor((performance.now() - received) / 1000));
const elapsed = () => timer ? timer.effective_seconds + (timer.status === 'running' ? liveSeconds() : 0) : 0;
const pauses = () => timer ? timer.break_seconds + (timer.status === 'paused' && !timer.rest_active ? liveSeconds() : 0) : 0;
const rests = () => timer ? (timer.rest_seconds || 0) + (timer.rest_active ? liveSeconds() : 0) : 0;
const isActive = data => data && ['running', 'paused'].includes(data.status);

function accept(data) {
  validateTimer(data);
  timer = isActive(data) ? data : null;
  received = performance.now();
  paint();
}

function tick() {
  const seconds = elapsed();
  $('#elapsed').textContent = [Math.floor(seconds / 3600), Math.floor(seconds % 3600 / 60), seconds % 60].map(n => String(n).padStart(2, '0')).join(':');
  $('#effective').textContent = duration(seconds);
  $('#breaks').textContent = duration(pauses());
  $('#rests').textContent = duration(rests());
  $('#clock-progress').style.strokeDashoffset = String(898.5 * (1 - (seconds % 3600) / 3600));
  paintLiveTotals();
}

function paintLiveTotals() {
  const addsFocus = timer?.status === 'running' && !timer.rest_active && !timer.recovery_required && timer.open_interval?.kind === 'focus';
  const extra = addsFocus ? Math.max(0, Math.floor((performance.now() - summaryReceived) / 1000)) : 0;
  $('#today-total').textContent = clock(summaryBase.today.effective_seconds + extra);
  $('#week-total').textContent = clock(summaryBase.week.effective_seconds + extra);
  $('#today-total-note').textContent = summaryBase.today.active_seconds || extra ? 'Inclui relógio em andamento' : 'Tempo líquido concluído';
  $('#week-total-note').textContent = summaryBase.week.active_seconds || extra ? 'Inclui relógio em andamento' : 'Segunda-feira até hoje';
}

function paintSuggestions() {
  const card = $('#suggestions-card'), list = $('#suggestions-list');
  if (!suggestions.length || timer || !isTask()) {
    card.hidden = true;
    return;
  }
  card.hidden = false;
  list.innerHTML = suggestions.map(s => {
    const data = JSON.stringify({
      objective_id: s.objective_id, stage_key: s.stage_key,
      task_key: s.task_key, label: s.stage_title || s.objective_title,
    });
    return `<div class="suggestion-row"><div class="suggestion-info">
      <span class="suggestion-objective">${esc(s.parent_title ? `${s.parent_title} › ${s.objective_title}` : s.objective_title)}</span>
      <strong class="suggestion-task">${esc(s.task_title)}</strong>
      ${s.stage_title ? `<small class="muted">${esc(s.stage_title)}</small>` : ''}
    </div><button type="button" class="button secondary small suggestion-start" data-suggestion="${esc(data)}">Iniciar</button></div>`;
  }).join('');
}

function paintDeadlines() {
  const card = $('#deadline-card'), count = $('#deadline-count'), list = $('#deadline-list');
  if (!deadlineAlerts.length) {
    card.hidden = true;
    return;
  }
  card.hidden = false;
  count.textContent = `${deadlineAlerts.length} ${deadlineAlerts.length===1?'prazo':'prazos'}`;
  list.innerHTML = deadlineAlerts.map(deadline => {
    const days = Number(deadline.days_remaining);
    const cls = days < 0 ? 'deadline-late' : days === 0 ? 'deadline-today' : 'deadline-soon';
    const label = days < 0
      ? `Atrasado ${Math.abs(days)} ${Math.abs(days)===1?'dia':'dias'}`
      : days === 0 ? 'Hoje' : `Em ${days} ${days===1?'dia':'dias'}`;
    return `<a class="deadline-item ${cls}" href="/objectives?objective=${Number(deadline.id)}&view=detail"><span>${esc(deadline.title)}</span><strong>${label}</strong></a>`;
  }).join('');
}

function paint() {
  publishTimer(timer);
  $('#timer-status').textContent = timer ? (timer.rest_active ? 'Em intervalo' : timer.status === 'paused' ? 'Em pausa curta' : timer.project_id ? 'Em trabalho' : 'Em estudo') : 'Pronto para começar';
  $('#timer-status').classList.toggle('green', timer?.status === 'running');
  $('#clock-hint').textContent = timer ? (timer.rest_active ? 'Descanso programado. Retome quando voltar.' : timer.status === 'paused' ? 'Pausa curta em andamento.' : 'Um minuto de cada vez.') : 'Seu próximo passo começa aqui.';
  const activeTopicNames = timer?.topics?.length ? timer.topics.map(item => item.topic_name) : (timer?.topic_name ? [timer.topic_name] : []);
  $('#active-title').innerHTML = timer ? `<strong>${timer.project_id?'Projeto · ':''}${esc(timer.title)}</strong>${timer.objective_title?`<span class="active-objective">↳ Objetivo: ${esc(timer.objective_title)}</span>`:''}${timer.objective_stage_title?`<span class="active-objective">Etapa: ${esc(timer.objective_stage_title)}</span>`:''}${timer.objective_task_title?`<span class="active-objective">Afazer: ${esc(timer.objective_task_title)}</span>`:''}${(activeTopicNames.length||timer.step_name)?`<span class="active-topic">${activeTopicNames.length?activeTopicNames.map(esc).join(' · '):esc(timer.step_name)} · ${timer.project_id?'Trabalho':timer.session_kind==='review'?'Revisão':'Estudo'}</span>`:''}<small>${esc(timer.course_name||(timer.project_id?'Projeto independente':'Estudo avulso'))}</small>` : '';
  $('#selection-card').hidden = !!timer;
  const needsReview = timer?.recovery_required;
  $('#recovery-notice').hidden = !needsReview;
  $('#recovery-notice').textContent = needsReview ? 'Esta sessão está aberta há 8 horas ou mais desde a última confirmação. Revise o período antes de retomar ou finalizar.' : '';
  $('#timer-actions').innerHTML = timer ? `
  <button class="button secondary" data-action="${timer.status==='paused'?'resume':'pause'}" ${needsReview&&timer.status==='paused'?'disabled':''}>${timer.status==='paused'?'▶ Retomar':'Ⅱ Pausa curta'}</button>
  ${timer.rest_active?'<button class="button ghost" data-action="pause">Trocar para pausa curta</button>':''}
  <button class="button secondary" data-action="break-plan" ${needsReview?'disabled':''}>${timer.break_until?'Alterar intervalo':'Intervalo de estudo'}</button>
  <button class="button primary" data-action="${needsReview?'recover':'finish'}">${needsReview?'Revisar período':'✓ Finalizar'}</button>
  ${needsReview?'':'<button class="button ghost" data-action="recover">Revisar período</button>'}
  <button class="button ghost" data-action="cancel">Descartar</button>` : '<span class="muted">Escolha seu foco para iniciar.</span>';
  if (busy) $('#timer-actions').querySelectorAll('button').forEach(b => b.disabled = true);
  paintSuggestions();
  tick();
}

function choices() {
  const course = $('#today-course').value,
    previous = $('#today-subject').value;
  const q = $('#today-search').value.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  const rows = subjects.filter(s => (!course || s.course_id === Number(course)) && [s.name,s.code,s.period,s.course_name].join(' ').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().includes(q));
  const groups = [
    {key:'in_progress', label:'Em andamento', rows:[]},
    {key:'review', label:'Para revisar', rows:[]},
    {key:'not_started', label:'Não iniciadas', rows:[]},
    {key:'completed', label:'Concluídas', rows:[]}
  ];
  for (const s of rows) {
    const index = s.academic_status === 'in_progress' ? 0
      : reviewSubjects.has(s.id) ? 1
      : ['completed','exempted'].includes(s.academic_status) ? 3 : 2;
    groups[index].rows.push(s);
  }
  for (const group of groups) group.rows.sort((a,b) => a.name.localeCompare(b.name, 'pt-BR') || a.course_name.localeCompare(b.course_name, 'pt-BR') || a.id-b.id);
  $('#today-subject').innerHTML = '<option value="">Escolha uma disciplina</option>' + subjects.map(s=>`<option value="${s.id}">${esc(s.name)} · ${esc(s.course_name)}</option>`).join('') + '<option value="free">Estudo avulso</option>';
  $('#today-subject').value = previous;
  const currentSubject=subjects.find(s=>s.id===Number(previous));
  if(previous&&previous!=='free'&&(!currentSubject||(course&&currentSubject.course_id!==Number(course))))$('#today-subject').value='';
  const selected = subjects.find(s=>s.id===Number($('#today-subject').value));
  $('#selected-subject-name').textContent = selected?.name || ($('#today-subject').value==='free'?'Estudo avulso':'Nenhuma disciplina');
  $('#selected-subject-course').textContent = selected?.course_name || ($('#today-subject').value==='free'?'Sessão sem vínculo com disciplina':'Escolha uma disciplina na fila abaixo.');
  $('#subject-queue').innerHTML = (rows.length ? groups.filter(g=>g.rows.length).map((g,index)=>{
    const open=queueOpen.has(g.key)?queueOpen.get(g.key):index===0;
    return `<details class="queue-group" data-queue-group="${g.key}" ${open?'open':''}><summary><span>${esc(g.label)}</span><small>${g.rows.length} ${g.rows.length===1?'disciplina':'disciplinas'}</small></summary><div class="queue-items">${g.rows.map(s=>`<button type="button" class="queue-subject ${Number($('#today-subject').value)===s.id?'selected':''}" data-queue-subject="${s.id}" aria-pressed="${Number($('#today-subject').value)===s.id}"><strong>${esc(s.name)}</strong><span>${esc(s.course_name)}${s.period?' · '+esc(s.period):''}</span>${g.key==='review'||reviewSubjects.has(s.id)?'<small>Revisão pendente</small>':g.key==='not_started'||g.key==='completed'?`<small>${esc(labels[s.academic_status]||'Não iniciada')}</small>`:''}</button>`).join('')}</div></details>`;
  }).join('') : `<p class="queue-empty">Nenhuma disciplina encontrada. Ajuste a busca ou o curso selecionado.</p>`) + `<button type="button" class="queue-subject queue-free ${$('#today-subject').value==='free'?'selected':''}" data-queue-free aria-pressed="${$('#today-subject').value==='free'}"><strong>Estudo avulso</strong><span>Registrar tempo sem vínculo com uma disciplina</span></button>`;
  $('#subject-choice-help').textContent = $('#today-subject').value==='free'
    ? 'Estudo avulso selecionado. O nome é opcional; clique em Iniciar estudo para começar a contar.'
    : selected
      ? 'Foco pronto. Se quiser, escolha um tópico ou roteiro; depois clique em Iniciar estudo.'
      : 'Escolha uma disciplina na fila para habilitar o início do relógio.';
  $('#free-label').hidden = $('#today-subject').value !== 'free';
  updateStartAvailability();
}
function populateObjectives(selectedId = '') {
  const wrap = $('#objective-context'), select = $('#today-objective');
  wrap.hidden = !isTask();
  const children = new Map();
  for (const item of objectivesList) {
    if (item.parent_id != null) {
      if (!children.has(item.parent_id)) children.set(item.parent_id, []);
      children.get(item.parent_id).push(item);
    }
  }
  const roots = objectivesList.filter(item => item.parent_id == null);
  const options = roots.map(root => {
    const subs = children.get(root.id) || [];
    if (!subs.length) return `<option value="${root.id}">${esc(root.title)}</option>`;
    return `<optgroup label="${esc(root.title)}"><option value="${root.id}">${esc(root.title)} (geral)</option>${subs.map(child => `<option value="${child.id}">${esc(child.title)}</option>`).join('')}</optgroup>`;
  }).join('');
  select.innerHTML = '<option value="">Sem objetivo vinculado</option>' + options;
  select.value = selectedId == null ? '' : String(selectedId);
}
function taskCheckboxHtml(task, checked = false, disabled = false) {
  const status = task.needs_review ? 'Revisar depois'
    : task.status === 'in_progress' ? 'Em andamento'
    : task.status === 'completed' ? 'Concluído'
    : 'Não iniciado';
  const recommendations = !disabled && task.status !== 'completed' ? (task.pending_titles || []) : [];
  const recommendation = recommendations.length ? ` · Recomendado antes: ${recommendations.map(esc).join(', ')}` : '';
  return `<label class="task-check-item ${checked?'selected':''}"><input type="checkbox" data-objective-task="${esc(task.task_key)}" ${checked?'checked':''} ${disabled?'disabled':''}><span class="task-check-copy"><strong>${esc(task.title)}</strong><small>${esc(status)}${recommendation}</small></span></label>`;
}
async function fillObjectiveTasks(preselectedKeys = []) {
  const objectiveId = $('#today-objective').value;
  const stageKey = $('#today-objective-stage').value;
  const stage = objectiveDetails?.stages?.find(item => item.stage_key === stageKey);
  const wrap = $('#objective-task-context'), list = $('#objective-task-list'), help = $('#objective-task-help');
  if (!stage || !$('#today-objective').value) {
    wrap.hidden = true;
    list.innerHTML = '';
    selectedTaskKeys.clear();
    return;
  }
  wrap.hidden = false;
  help.textContent = 'Carregando afazeres da etapa…';
  const cacheKey = `${$('#today-objective').value}:${stageKey}`;
  try {
    if (!stageTasksCache[cacheKey]) {
      const result = await api(`/objectives/${Number(objectiveId)}/stages/${encodeURIComponent(stageKey)}/tasks`);
      stageTasksCache[cacheKey] = result.tasks || [];
    }
    if ($('#today-objective').value !== objectiveId || $('#today-objective-stage').value !== stageKey) return;
    const tasks = stageTasksCache[cacheKey];
    if (preselectedKeys.length) selectedTaskKeys = new Set(preselectedKeys);
    const active = tasks.filter(task => task.status !== 'completed' || task.needs_review);
    const done = tasks.filter(task => task.status === 'completed' && !task.needs_review);
    list.innerHTML = active.map(task => taskCheckboxHtml(task, selectedTaskKeys.has(task.task_key))).join('') +
      (done.length ? `<details class="task-done-group"><summary>Concluídos <span>${done.length}</span></summary><div>${done.map(task => taskCheckboxHtml(task, selectedTaskKeys.has(task.task_key), true)).join('')}</div></details>` : '');
    help.textContent = tasks.length ? 'Marque um ou mais afazeres que pretende trabalhar nesta sessão.' : 'Esta etapa ainda não tem afazeres cadastrados.';
    if (!tasks.length) list.innerHTML = '<p class="field-help">Nenhum afazer disponível nesta etapa.</p>';
  } catch (error) {
    if ($('#today-objective').value !== objectiveId || $('#today-objective-stage').value !== stageKey) return;
    help.textContent = 'Não foi possível carregar os afazeres. Selecione a etapa novamente para tentar de novo.';
    list.innerHTML = '';
  }
}
async function loadObjectivePath(objectiveId, stageKey = '', taskKeys = []) {
  const request = ++objectivePathGeneration;
  const stageWrap = $('#objective-stage-context'), taskWrap = $('#objective-task-context');
  const stageSelect = $('#today-objective-stage'), error = $('#objective-path-error');
  objectiveDetails = null;
  selectedTaskKeys.clear();
  stageWrap.hidden = true;
  taskWrap.hidden = true;
  error.hidden = true;
  error.textContent = '';
  if (!objectiveId) {
    stageSelect.innerHTML = '<option value="">Sem etapa específica</option>';
    $('#objective-task-list').innerHTML = '';
    return;
  }
  stageSelect.disabled = true;
  stageSelect.innerHTML = '<option value="">Carregando etapas…</option>';
  try {
    const details = await api(`/objectives/${Number(objectiveId)}`);
    if (request !== objectivePathGeneration) return;
    objectiveDetails = details;
    stageSelect.innerHTML = '<option value="">Sem etapa específica</option>' +
      (details.stages || []).map(stage => `<option value="${esc(stage.stage_key)}">${esc(stage.title)}</option>`).join('');
    stageSelect.disabled = false;
    stageWrap.hidden = !details.stages?.length;
    stageSelect.value = stageKey || '';
    await fillObjectiveTasks(taskKeys);
  } catch (cause) {
    if (request !== objectivePathGeneration) return;
    stageSelect.disabled = false;
    error.textContent = 'Não foi possível carregar as etapas deste objetivo. Tente selecionar o objetivo novamente.';
    error.hidden = false;
  }
}
function paintRecent({summary: totals}) {
  summaryBase = totals;
  summaryReceived = performance.now();
  paintLiveTotals();
}
async function recent() {
  paintRecent(await api('/today?catalog=0'));
}
async function refresh() {
  if (!loaded) return init();
  if (busy) return;
  const sequence = ++generation;
  try {
    const data = validateTimer(await api('/timer'), true);
    if (sequence !== generation || busy) return;
    const changed = timer?.id !== data?.id || timer?.version !== data?.version || timer?.recovery_required !== data?.recovery_required;
    timer = data;
    received = performance.now();
    if (changed) {
      paint();
    } else {
      tick();
      publishTimer(timer);
    }
    await recent();
    $('#connection-error').textContent = timer?.clock_error ? 'O horário do computador voltou no tempo. Corrija o relógio do sistema antes de continuar.' : '';
  } catch (error) {
    if (sequence === generation) $('#connection-error').textContent = error.message + ' O contador exibido é uma estimativa até reconectar.';
  }
}
$('#today-course').onchange = () => {
  choices();
  prepareTopic();
};
$('#today-search').oninput = () => {
  const old = $('#today-subject').value;
  choices();
  if (old !== $('#today-subject').value) prepareTopic();
};

function prepareTopic() {
  return prepareRouteTopics();
}
async function prepareRouteTopics(selectedTopic = '', sessionKind = 'study') {
  const selected=$('#today-subject').value;
  const wrap=$('#today-route-wrap'), routeSelect=$('#today-route'), help=$('#today-route-help');
  if (!selected || selected==='free') {
    wrap.hidden=true;help.hidden=true;routeContext=null;routeSubjectId=null;
    return picker.load(null, selectedTopic, sessionKind);
  }
  const subjectId=Number(selected), request=++routeGeneration;
  const subjectChanged=routeSubjectId!==subjectId;
  try {
    if (subjectChanged || !routeContext) {
      const loadedContext=await loadStudyRoute(subjectId);
      if (request!==routeGeneration) return;
      routeContext=loadedContext;
      routeSubjectId=subjectId;
    }
    if (request!==routeGeneration) return;
    const route=routeContext.route;
    if (!route) {
      wrap.hidden=true;
      help.hidden=false;
      help.innerHTML=`Este curso ainda não tem roteiro. <a href="/subjects?course=${routeContext.subject.course_id}&subject=${subjectId}">Criar roteiro em Disciplinas</a>.`;
      return picker.load(subjectId, selectedTopic, sessionKind);
    }
    wrap.hidden=false;help.hidden=true;
    const previous=subjectChanged?'main':routeSelect.value;
    routeSelect.innerHTML=`<option value="main">${esc(route.title)} · ${route.topic_count} tópico(s)</option><option value="all">Todos os tópicos da disciplina</option>`;
    routeSelect.value=['main','all'].includes(previous)?previous:'main';
    let groups=null;
    if (routeSelect.value==='main') {
      const routeIds=new Set(route.modules.flatMap(m=>m.topics.map(t=>t.id)));
      if (selectedTopic && !routeIds.has(Number(selectedTopic))) routeSelect.value='all';
      else groups=route.modules.map(m=>({label:m.title,topics:m.topics}));
    }
    return picker.load(subjectId, selectedTopic, sessionKind, groups);
  } catch(error) {
    if (request!==routeGeneration) return;
    wrap.hidden=true;help.hidden=false;
    help.textContent='Não foi possível carregar o roteiro; os tópicos da disciplina continuam disponíveis.';
    return picker.load(subjectId, selectedTopic, sessionKind);
  }
}
$('#today-route').onchange=()=>prepareRouteTopics();
$('#today-subject').onchange = () => {
  choices();
  $('#free-label').hidden = $('#today-subject').value !== 'free';
  operationKey = crypto.randomUUID();
  prepareTopic();
};
$('#today-objective').onchange = async () => {
  operationKey = crypto.randomUUID();
  stageTasksCache = {};
  selectedTaskKeys.clear();
  await loadObjectivePath($('#today-objective').value);
  if (isTask()) updateStartAvailability();
};
$('#today-objective-stage').onchange = async () => {
  operationKey = crypto.randomUUID();
  selectedTaskKeys.clear();
  await fillObjectiveTasks();
};
$('#objective-task-list').onchange = e => {
  const input = e.target.closest('[data-objective-task]');
  if (!input) return;
  if (input.checked) selectedTaskKeys.add(input.dataset.objectiveTask);
  else selectedTaskKeys.delete(input.dataset.objectiveTask);
  input.closest('.task-check-item')?.classList.toggle('selected', input.checked);
  operationKey = crypto.randomUUID();
};
$('#subject-queue').addEventListener('toggle', e=>{
  const group=e.target.closest('details.queue-group');
  if(group)queueOpen.set(group.dataset.queueGroup,group.open);
},true);
$('#subject-queue').onclick = e => {
  const button=e.target.closest('[data-queue-subject]');
  if(button)$('#today-subject').value=button.dataset.queueSubject;
  else if(e.target.closest('[data-queue-free]'))$('#today-subject').value='free';
  else return;
  $('#today-subject').dispatchEvent(new Event('change'));
};
$('#start-form').onsubmit = async e => {
  e.preventDefault();
  if (busy) return;
  const mode = $('#activity-kind').value;
  const selected = $('#today-subject').value;
  if (mode === 'task' && !$('#today-objective').value) return;
  if (mode === 'study' && !selected) return;
  if (mode === 'project' && !$('#project-choice [data-project]')?.value) return;
  let freeTitle = $('#free-title').value;
  if (mode === 'task' && !freeTitle) {
    const stageSelect = $('#today-objective-stage');
    const stageName = stageSelect.options[stageSelect.selectedIndex]?.text;
    freeTitle = stageName && stageName !== 'Sem etapa específica'
      ? stageName
      : ($('#today-objective').options[$('#today-objective').selectedIndex]?.text || 'Execução de afazer');
  }
  busy = true;
  ++generation;
  $('#start-button').disabled = true;
  $('#timer-error').textContent = '';
  try {
    accept(await send('/timer', {
      ...(mode === 'project' ? workPicker.values() : mode === 'task' ? {} : picker.values()),
      subject_id: mode === 'study' && selected !== 'free' ? Number(selected) : null,
      title: freeTitle,
      objective_id: mode === 'task' && $('#today-objective').value ? Number($('#today-objective').value) : null,
      objective_stage_key: mode === 'task' ? $('#today-objective-stage').value || null : null,
      objective_task_keys: mode === 'task' && selectedTaskKeys.size ? [...selectedTaskKeys] : null,
      objective_task_key: mode === 'task' && selectedTaskKeys.size ? [...selectedTaskKeys][0] : null,
      operation_key: operationKey
    }));
    operationKey = crypto.randomUUID();
    notifySessionChange();
    await recent();
  } catch (error) {
    $('#timer-error').textContent = error.message;
    busy = false;
    await refresh();
  } finally {
    busy = false;
    $('#start-button').disabled = false;
    paint();
  }
};
async function action(target, verb, values = {}) {
  if (busy) throw new Error('Aguarde o salvamento em andamento.');
  busy = true;
  ++generation;
  paint();
  $('#timer-error').textContent = '';
  try {
    const result = await send(`/timer/${target.id}/${verb}`, {
      ...values,
      version: target.version
    });
    accept(result);
    notifySessionChange();
    if (verb === 'finish') toast('Sessão salva. Seu tempo ficou registrado.');
    if (verb === 'cancel') toast('Relógio descartado. Nenhum tempo somado ao histórico.');
    if (verb === 'recover') toast('Período confirmado. O relógio está pausado.');
    await recent();
    if (verb === 'finish') {
      try {
        const data = await api('/today');
        suggestions = data.suggestions || [];
        deadlineAlerts = data.deadline_alerts || [];
        paintSuggestions();
        paintDeadlines();
      } catch {
        /* A sessão já foi salva; mantém as sugestões atuais se a atualização falhar. */
      }
    }
  } catch (error) {
    if (error.status === 409) error.message += ' Se este formulário estiver aberto, feche-o e abra novamente com o estado atual.';
    $('#timer-error').textContent = error.message;
    busy = false;
    await refresh();
    throw error;
  } finally {
    busy = false;
    paint();
  }
}

function recovery(target) {
  const operation_key = crypto.randomUUID();
  const canCut = target.status === 'running';
  const started = localInput(target.open_interval.started_at);
  const el = dialog('Revisar período', `<p>Estudo líquido registrado: <strong>${duration(target.effective_seconds)}</strong>. Após confirmar, o relógio ficará pausado.</p>
  <label>Como tratar o período?<select name="choice"><option value="full">Confirmar todo o tempo registrado</option>${canCut?'<option value="cutoff">Parei antes: informar horário</option>':''}</select></label>
  <div data-cutoff hidden><p class="field-help">Somente o trecho atual, iniciado em ${esc(started.replace('T',' '))}, será ajustado. O tempo depois do horário informado será uma pausa. Fuso: America/Sao_Paulo.</p><label>Quando parei de estudar<input name="cutoff_at" type="datetime-local" step="1" min="${started}" value="${localInput(target.server_now)}" disabled></label></div>`, async values => action(target, 'recover', {
    ...values,
    operation_key
  }), 'Confirmar período');
  $('[name=choice]', el).onchange = e => {
    const cut = e.target.value === 'cutoff';
    $('[data-cutoff]', el).hidden = !cut;
    const input = $('[name=cutoff_at]', el);
    input.disabled = !cut;
    input.required = cut;
  };
}
$('#timer-actions').onclick = async e => {
  const verb = e.target.closest('[data-action]')?.dataset.action;
  if (!verb || !timer) return;
  const target = {
    ...timer
  };
  if (verb === 'recover') return recovery(target);
  if (verb === 'break-plan') {
    enableBreakSound();
    const el=dialog('Intervalo de estudo', `<p>O tempo será contado como intervalo programado, separado das pausas curtas. O intervalo termina ao clicar em Retomar, mesmo se o alarme já tiver tocado.</p><label>Programar por<select name="mode"><option value="duration">Duração</option><option value="return">Horário de retorno</option></select></label><label data-duration>Duração em minutos<input name="minutes" type="number" min="1" max="1440" step="1" value="60" required></label><label data-return hidden>Voltar em (São Paulo)<input name="return_at" type="datetime-local" step="1" value="${localInput(target.break_until||new Date(Date.parse(target.server_now)+3600000).toISOString())}" disabled></label><p class="field-help">Deixe uma aba do site aberta e o computador ligado para o alarme tocar. Ao reabrir, o prazo salvo será recuperado.</p><button type="button" class="button secondary" data-test-sound>Testar som</button>`, async values=>{
      await enableBreakSound();
      await action(target,'break-plan',values.mode==='duration'?{minutes:Number(values.minutes)}:{return_at:values.return_at});
    }, target.status==='running'?'Iniciar intervalo':'Programar retorno');
    $('[data-test-sound]',el).onclick=async e=>{e.target.textContent=await enableBreakSound(true)?'Som ativado':'Não foi possível ativar o som';};
    $('[name=mode]',el).onchange=e=>{
      const byDuration=e.target.value==='duration';
      $('[data-duration]',el).hidden=!byDuration;$('[data-return]',el).hidden=byDuration;
      $('[name=minutes]',el).disabled=!byDuration;$('[name=minutes]',el).required=byDuration;
      $('[name=return_at]',el).disabled=byDuration;$('[name=return_at]',el).required=!byDuration;
    };
    return;
  }
  if (verb === 'finish') {
    let finishTopics = [], sessionTasks = [];
    try {
      const topicIds = target.topic_ids?.length ? target.topic_ids : (target.topic_id ? [target.topic_id] : []);
      if (topicIds.length) {
        const available = await api('/topics?archived=1&subject_id=' + target.subject_id);
        finishTopics = topicIds.map(id => available.find(t => t.id === id)).filter(Boolean);
        if (finishTopics.length !== topicIds.length) throw new Error('Não consegui carregar todos os tópicos desta sessão. Atualize e tente novamente.');
      }
      if (target.objective_id) {
        const data = await api(`/objectives/${target.objective_id}/session-tasks?timer_id=${target.id}`);
        sessionTasks = data.tasks || [];
      }
    } catch (error) {
      toast(error.message);
      return;
    }
    const taskSection = sessionTasks.length ? `<fieldset class="finish-tasks"><legend>Afazeres desta sessão</legend>${sessionTasks.map(task => {
      const current = task.needs_review ? 'revisão pendente'
        : task.status === 'completed' ? 'concluído'
        : task.status === 'in_progress' ? 'em andamento' : 'não iniciado';
      return `<div class="finish-task-row"><span class="finish-task-title">${esc(task.title)}</span><select name="task_${task.task_id}" ${task.linked?'disabled title="Status automático: altere na origem vinculada."':''}><option value="">Manter (${current})</option><option value="in_progress">Marcar em andamento</option><option value="completed">Marcar como concluído</option></select>${task.linked?'<small class="muted">Status automático</small>':''}</div>`;
    }).join('')}</fieldset>` : '';
    const splitItems = [
      ...sessionTasks.map(task => ({kind:'task', key:task.task_key, title:task.title})),
      ...finishTopics.map(topic => ({kind:'topic', key:topic.id, title:topic.name})),
    ];
    const totalSeconds = elapsed();
    const topicResultSection = finishTopics.length ? `<fieldset class="finish-tasks"><legend>Conclusão e revisão dos tópicos</legend>${finishTopics.map(topic => `<div class="finish-task-row"><strong class="finish-task-title">${esc(topic.name)}</strong><label>Conclusão<select name="topic-${topic.id}-completed"><option value="">Manter: ${topic.completed?'concluído':'não concluído'}</option><option value="true">Marcar como concluído</option><option value="false">Marcar como não concluído</option></select></label><label>Revisão<select name="topic-${topic.id}-needs_review"><option value="">Manter: ${topic.needs_review?'necessária':'sem pendência'}</option><option value="true">Precisa de revisão</option><option value="false">Revisão realizada / sem pendência</option></select></label></div>`).join('')}</fieldset>` : '';
    const el = dialog(target.project_id?'Finalizar trabalho':'Finalizar estudo', `<p>Tempo líquido: <strong>${duration(totalSeconds)}</strong>. O relógio continua no estado atual até confirmar.</p>${taskSection}${topicResultSection}${timeSplitMarkup(splitItems,totalSeconds)}<label>O que fiz nesta sessão <span class="muted">(opcional)</span><textarea name="note" maxlength="5000" placeholder="Ex.: exercícios feitos e dúvidas que ficaram"></textarea></label>`, async values => {
      const topic_results = finishTopics.map(topic => {
        const result = {topic_id: topic.id, version: topic.version};
        for (const field of ['completed', 'needs_review']) {
          const value = values[`topic-${topic.id}-${field}`];
          if (value !== undefined && value !== '') result[field] = value === 'true';
        }
        return result;
      }).filter(result => 'completed' in result || 'needs_review' in result);
      const task_updates = sessionTasks
        .filter(task => !task.linked && values[`task_${task.task_id}`])
        .map(task => ({task_id: task.task_id, status: values[`task_${task.task_id}`]}));
      await action(target, 'finish', {
        note: values.note,
        time_split: collectTimeSplit(el.querySelector('[data-time-split]')),
        task_updates: task_updates.length ? task_updates : undefined,
        ...(topic_results.length ? {topic_results} : {})
      });
    }, 'Salvar sessão');
    bindTimeSplit(el.querySelector('[data-time-split]'), splitItems, totalSeconds);
    return;
  }
  if (verb === 'cancel') return dialog('Descartar este relógio?', '<p>O tempo desta sessão não entrará no histórico. Use Finalizar se quiser salvá-lo.</p>', async () => action(target, 'cancel'), 'Descartar');
  try {
    await action(target, verb);
  } catch {
    /* Erro já exibido; o estado é recarregado. */
  }
};
$('#manual-session').onclick = async () => {
  try {
    const {
      openManual
    } = await import('./manual-session.js');
    openManual(subjects, recent, {objectives: objectivesList});
  } catch (error) {
    toast(error.message);
  }
};
const recentHistory = $('#recent');
if (recentHistory) recentHistory.onclick = async e => {
  const id = e.target.closest('[data-session]')?.dataset.session;
  if (!id) return;
  try {
    const s = await api(`/sessions/${id}`);
    dialog('Tempo por dia', `<p>America/Sao_Paulo · Somente esta sessão.</p>${s.daily_allocation.map(d=>`<p><strong>${esc(d.date.split('-').reverse().join('/'))}</strong> — ${duration(d.effective_seconds)} de estudo (${d.effective_seconds} s), ${duration(d.break_seconds)} de pausa curta (${d.break_seconds} s), ${duration(d.rest_seconds)} de intervalo (${d.rest_seconds} s)</p>`).join('')}`, null);
  } catch (error) {
    toast(error.message);
  }
};
async function init() {
  if (busy) return;
  const sequence = ++generation;
  try {
    const data = await api('/today');
    validateTimer(data.timer, true);
    if (sequence !== generation || busy) return;
    ({
      courses,
      subjects,
      timer
    } = data);
    objectivesList = data.objectives || [];
    suggestions = data.suggestions || [];
    deadlineAlerts = data.deadline_alerts || [];
    const selectedObjective = timer?.objective_id || $('#today-objective').value || '';
    const selectedStage = timer?.objective_stage_key || $('#today-objective-stage').value || '';
    const activeTaskKeys = timer?.objective_task_keys || (timer?.objective_task_key
      ? [timer.objective_task_key]
      : [...selectedTaskKeys]);
    populateObjectives(selectedObjective);
    await loadObjectivePath(selectedObjective, selectedStage, activeTaskKeys);
    reviewSubjects = new Set(data.review_subject_ids || []);
    loaded = true;
    received = performance.now();
    const selected = $('#today-course').value;
    $('#today-course').innerHTML = '<option value="">Todos os cursos</option>' + courses.map(c => `<option value="${c.id}">${esc(c.name)}</option>`).join('');
    if ([...$('#today-course').options].some(o => o.value === selected)) $('#today-course').value = selected;
    choices();
    if (!init.prepared) {
      const params = new URLSearchParams(location.search);
      const wanted = params.get('subject');
      if(params.get('project')) {
        $('#activity-kind').value='project';activityMode();
        await workPicker.load(params.get('project'),params.get('step'));
      }
      if (wanted && [...$('#today-subject').options].some(o => o.value === wanted)) {
        $('#today-subject').value = wanted;
        $('#free-title').value = params.get('title') || '';
        $('#free-label').hidden = wanted !== 'free';
        choices();
      }
      await prepareRouteTopics(params.get('topic'), params.get('kind') === 'review' ? 'review' : 'study');
      init.prepared = true;
    }
    paint();
    paintRecent(data);
    paintDeadlines();
    $('#connection-error').textContent = timer?.clock_error ? 'O horário do computador voltou no tempo. Corrija o relógio do sistema antes de continuar.' : '';
  } catch (error) {
    if (sequence !== generation) return;
    $('#connection-error').textContent = error.message + ' O contador exibido é uma estimativa até reconectar.';
    $('#timer-status').textContent = 'Sem conexão';
  }
}
setInterval(tick, 1000);
setInterval(() => {
  if (!document.hidden) refresh();
}, 10000);
let returnTimer;

function onReturn() {
  clearTimeout(returnTimer);
  if (!document.hidden) returnTimer = setTimeout(() => loaded ? refresh() : init(), 100);
}
window.addEventListener('focus', onReturn);
window.addEventListener('session-refresh', onReturn);
window.addEventListener('timer-state-changed',event=>{
  if (!busy) {++generation;accept(event.detail);}
});
document.addEventListener('visibilitychange', onReturn);
init();
