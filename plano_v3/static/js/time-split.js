import {duration, esc} from './api.js';

function apportioned(totalSeconds, rows) {
  const weight = rows.reduce((sum, row) => sum + row.minutes, 0);
  if (!weight) return rows.map(() => null);
  const quotas = rows.map(row => totalSeconds * row.minutes / weight);
  const allocated = quotas.map(Math.floor);
  let remainder = totalSeconds - allocated.reduce((sum, value) => sum + value, 0);
  const order = quotas.map((quota, index) => ({index, remainder: quota - allocated[index]}))
    .sort((a, b) => b.remainder - a.remainder || a.index - b.index);
  for (const item of order.slice(0, remainder)) allocated[item.index]++;
  return allocated;
}

export function timeSplitMarkup(items, totalSeconds, {hidden = false} = {}) {
  if (!Array.isArray(items) || items.length < 2) return '';
  const initialSeconds = typeof totalSeconds === 'function' ? totalSeconds() : totalSeconds;
  const safeItems = items.map(item => ({
    kind: item.kind,
    key: String(item.key),
    title: item.title,
    minutes: Number.isFinite(Number(item.minutes)) ? Number(item.minutes) : '',
  }));
  return `<fieldset class="time-split" data-time-split ${hidden ? 'hidden' : ''}>
    <legend>Divisão do tempo</legend>
    <p class="field-help">Tempo líquido da sessão: <strong data-split-total>${duration(initialSeconds)}</strong>. Os pesos são proporcionais; cada grupo é dividido sobre o mesmo tempo da sessão.</p>
    <div class="time-split-modes"><label><input type="radio" name="time_split_mode" value="equal" checked>Igualmente</label><label><input type="radio" name="time_split_mode" value="manual">Definir manualmente</label></div>
    <div class="time-split-manual" data-split-manual hidden>
      <div class="time-split-items">${safeItems.map(item => `<label class="time-split-row"><span><strong>${esc(item.title)}</strong><small>${item.kind === 'task' ? 'Afazer' : 'Tópico'}</small></span><input type="number" min="0" max="1440" step="1" value="${item.minutes}" aria-label="Peso em minutos para ${esc(item.title)}" data-split-minutes data-kind="${item.kind}" data-key="${esc(item.key)}"><small data-split-preview>Informe um peso</small></label>`).join('')}</div>
      <p class="field-help" data-split-summary></p>
      <button type="button" class="text-button" data-split-remainder>Dividir o restante no último item</button>
      <p class="field-help">A soma informada vira pesos, e o tempo líquido total da sessão permanece o mesmo.</p>
    </div>
  </fieldset>`;
}

export function bindTimeSplit(root, items, totalSeconds) {
  if (!root) return;
  const modeInputs = [...root.querySelectorAll('[name="time_split_mode"]')];
  const minuteInputs = [...root.querySelectorAll('[data-split-minutes]')];
  const manual = root.querySelector('[data-split-manual]');
  const summary = root.querySelector('[data-split-summary]');
  const submit = root.closest('form')?.querySelector('[type="submit"]');
  const groups = [...new Set(items.map(item => item.kind))];

  function update() {
    const seconds = typeof totalSeconds === 'function' ? totalSeconds() : totalSeconds;
    root.querySelector('[data-split-total]').textContent = duration(seconds);
    const isManual = root.querySelector('[name="time_split_mode"]:checked')?.value === 'manual';
    manual.hidden = !isManual;
    let valid = true;
    const sums = [];
    for (const kind of groups) {
      const inputs = minuteInputs.filter(input => input.dataset.kind === kind);
      const rows = inputs.map(input => ({minutes: input.value === '' ? 0 : Number(input.value)}));
      const sum = rows.reduce((total, row) => total + row.minutes, 0);
      sums.push(`${kind === 'task' ? 'Afazeres' : 'Tópicos'}: ${sum} min`);
      const allocations = apportioned(seconds, rows);
      inputs.forEach((input, index) => {
        input.disabled = !isManual;
        input.required = isManual;
        const preview = input.closest('.time-split-row').querySelector('[data-split-preview]');
        preview.textContent = rows[index].minutes > 0 && allocations[index] != null
          ? `= ${duration(allocations[index])}` : 'Informe um peso';
      });
      if (!sum) valid = false;
    }
    summary.textContent = `Soma informada · ${sums.join(' · ')}`;
    if (submit) submit.disabled = isManual && !valid;
  }

  modeInputs.forEach(input => input.addEventListener('change', update));
  minuteInputs.forEach(input => input.addEventListener('input', update));
  root.querySelector('[data-split-remainder]')?.addEventListener('click', () => {
    const seconds = typeof totalSeconds === 'function' ? totalSeconds() : totalSeconds;
    const targetMinutes = Math.round(seconds / 60);
    for (const kind of groups) {
      const inputs = minuteInputs.filter(input => input.dataset.kind === kind);
      if (!inputs.length) continue;
      const last = inputs.at(-1);
      const used = inputs.slice(0, -1).reduce((sum, input) => sum + (Number(input.value) || 0), 0);
      last.value = String(Math.max(0, Math.min(1440, targetMinutes - used)));
    }
    update();
  });
  update();
  return update;
}

export function collectTimeSplit(root) {
  if (!root || root.hidden) return undefined;
  const items = [...root.querySelectorAll('[data-split-minutes]')].map(input => ({
    kind: input.dataset.kind,
    key: input.dataset.kind === 'topic' ? Number(input.dataset.key) : input.dataset.key,
    ...(root.querySelector('[name="time_split_mode"]:checked')?.value === 'manual'
      ? {minutes: input.value === '' ? 0 : Number(input.value)} : {}),
  }));
  return {mode: root.querySelector('[name="time_split_mode"]:checked')?.value || 'equal', items};
}
