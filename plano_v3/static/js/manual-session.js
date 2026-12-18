import {projectPicker} from './project-picker.js';
import {timeSplitMarkup, bindTimeSplit, collectTimeSplit} from './time-split.js';
import {
  topicPicker
} from './topics.js';
import {
  $,
  esc,
  api,
  send,
  dialog,
  toast
} from './api.js';

import {
  localInput
} from './study-format.js';

export function openManual(subjects, onSaved, {projectId=null, objectives=[]}={}) {
  const operationKey = crypto.randomUUID();
  const options = subjects.map(s => `<option value="${s.id}">${esc(s.name)} · ${esc(s.course_name)}</option>`).join('');
  const objectiveOptions = objectives.map(o => `<option value="${o.id}">${o.parent_title?`↳ ${esc(o.parent_title)} · `:''}${esc(o.title)}</option>`).join('');
  let picker, workPicker, objectiveDetails = null, updateTimeSplit = null;
  const el = dialog(projectId?'Registrar trabalho':'Registrar estudo', `
  <p class="field-help">Horários no fuso America/Sao_Paulo. Informe somente o tempo de atividade, sem pausas ou intervalos.</p>
  <div data-project-picker ${projectId?'':'hidden'}></div><div ${projectId?'hidden':''}><label>Disciplina<select name="subject_id"><option value="">Estudo avulso</option>${options}</select></label>
  <div data-topic-picker hidden></div><label data-free>Nome do estudo<input name="title" maxlength="200" placeholder="Estudo avulso"></label></div>
  ${objectives.length?`<label>Objetivo relacionado <span class="muted">(opcional)</span><select name="objective_id"><option value="">Sem objetivo vinculado</option>${objectiveOptions}</select></label>`:''}
  ${objectives.length?`<label data-objective-stage hidden>Etapa do plano <span class="muted">(opcional)</span><select name="objective_stage_key"><option value="">Sem etapa específica</option></select></label><label data-objective-task hidden>Afazer da etapa <span class="muted">(opcional)</span><select name="objective_task_key"><option value="">Sem afazer específico</option></select></label><p data-objective-error class="form-error" role="status" hidden></p>`:''}
  <label>Como deseja informar?<select name="mode"><option value="duration">Duração, sem horários</option><option value="times">Horário de início e fim</option></select></label>
  <div data-duration class="dialog-grid"><label>Data<input name="date" type="date" value="${localInput(Date.now()).slice(0,10)}" required></label><label>Duração em minutos<input name="minutes" type="number" min="1" max="1440" step="1" required></label></div>
  <div data-times hidden><label>Início<input name="started_at" type="datetime-local" step="1" disabled></label><label>Fim<input name="ended_at" type="datetime-local" step="1" disabled></label></div>
  <div data-time-split-container></div><label>O que fiz? <span class="muted">(opcional)</span><textarea name="note" maxlength="5000"></textarea></label>`, async values => {
    const timeSplit = collectTimeSplit($('[data-time-split]', el));
    await send('/sessions/manual', {
      ...values,
      ...(projectId?workPicker.values():picker.values()),
      subject_id: projectId?null:values.subject_id ? Number(values.subject_id) : null,
      objective_id: values.objective_id ? Number(values.objective_id) : null,
      objective_stage_key: values.objective_stage_key || null,
      objective_task_key: values.objective_task_key || null,
      duration_seconds: values.mode === 'duration' ? Number(values.minutes) * 60 : undefined,
      operation_key: operationKey,
      ...(timeSplit ? {time_split: timeSplit} : {})
    });
    toast(projectId?'Trabalho registrado.':'Estudo manual registrado.');
    await onSaved();
  }, 'Salvar estudo');
  if(projectId){workPicker=projectPicker($('[data-project-picker]',el));workPicker.load(projectId);}
  picker = topicPicker($('[data-topic-picker]', el));
  if (objectives.length) {
    const objectiveSelect = $('[name=objective_id]', el), stageWrap = $('[data-objective-stage]', el),
      taskWrap = $('[data-objective-task]', el), stageSelect = $('[name=objective_stage_key]', el),
      taskSelect = $('[name=objective_task_key]', el), error = $('[data-objective-error]', el);
    let request = 0;
    const fillTasks = () => {
      const stage = objectiveDetails?.stages?.find(item => item.stage_key === stageSelect.value);
      taskSelect.innerHTML = '<option value="">Sem afazer específico</option>' +
        (stage?.tasks || []).map(task => `<option value="${esc(task.task_key)}">${esc(task.title)}</option>`).join('');
      taskWrap.hidden = !stage?.tasks?.length;
    };
    objectiveSelect.onchange = async () => {
      const sequence = ++request, objectiveId = objectiveSelect.value;
      objectiveDetails = null;stageWrap.hidden = true;taskWrap.hidden = true;error.hidden = true;
      stageSelect.innerHTML = '<option value="">Sem etapa específica</option>';
      taskSelect.innerHTML = '<option value="">Sem afazer específico</option>';
      if (!objectiveId) return;
      stageSelect.disabled = true;stageSelect.innerHTML = '<option value="">Carregando etapas…</option>';
      try {
        objectiveDetails = await api(`/objectives/${Number(objectiveId)}`);
        if (sequence !== request) return;
        stageSelect.innerHTML = '<option value="">Sem etapa específica</option>' +
          (objectiveDetails.stages || []).map(stage => `<option value="${esc(stage.stage_key)}">${esc(stage.title)}</option>`).join('');
        stageWrap.hidden = !objectiveDetails.stages?.length;
      } catch {
        if (sequence === request) {error.textContent='Não foi possível carregar as etapas.';error.hidden=false;}
      } finally {if (sequence === request) stageSelect.disabled=false;}
    };
    stageSelect.onchange = () => {fillTasks();refreshTimeSplit();};
    taskSelect.onchange = refreshTimeSplit;
  }
  function refreshTimeSplit() {
    const container = $('[data-time-split-container]', el);
    const items = [];
    const taskKey = $('[name=objective_task_key]', el)?.value;
    const task = taskKey && objectiveDetails?.stages?.flatMap(stage => stage.tasks || [])
      .find(item => item.task_key === taskKey);
    if (task) items.push({kind:'task',key:task.task_key,title:task.title});
    const topicSelect = $('[data-topic]', el);
    if (topicSelect?.value && /^\d+$/.test(topicSelect.value)) {
      items.push({kind:'topic',key:Number(topicSelect.value),title:topicSelect.selectedOptions[0]?.textContent || 'Tópico'});
    }
    const totalSeconds = () => {
      if ($('[name=mode]',el).value === 'duration') return Math.max(0, Number($('[name=minutes]',el).value || 0) * 60);
      const start = Date.parse($('[name=started_at]',el).value), end = Date.parse($('[name=ended_at]',el).value);
      return Number.isFinite(start) && Number.isFinite(end) && end > start ? Math.floor((end-start)/1000) : 0;
    };
    container.innerHTML = timeSplitMarkup(items, totalSeconds);
    updateTimeSplit = bindTimeSplit(container.querySelector('[data-time-split]'), items, totalSeconds);
  }
  $('[name=subject_id]', el).onchange = async e => {
    $('[data-free]', el).hidden = !!e.target.value;
    await picker.load(e.target.value);
    refreshTimeSplit();
  };
  $('[data-topic-picker]',el).addEventListener('change',refreshTimeSplit);
  el.addEventListener('input', event => {
    if (['minutes','started_at','ended_at'].includes(event.target.name)) updateTimeSplit?.();
  });
  el.addEventListener('change', event => {
    if (['mode','minutes','started_at','ended_at'].includes(event.target.name)) updateTimeSplit?.();
  });
  $('[name=mode]', el).onchange = e => {
    const times = e.target.value === 'times';
    $('[data-duration]', el).hidden = times;
    $('[data-times]', el).hidden = !times;
    el.querySelectorAll('[data-duration] input').forEach(i => {
      i.disabled = times;
      i.required = !times;
    });
    el.querySelectorAll('[data-times] input').forEach(i => {
      i.disabled = !times;
      i.required = times;
    });
  };
}
