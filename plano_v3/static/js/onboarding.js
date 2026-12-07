import { $, api, send } from './api.js';

function showError(element, message) {
  if (!element) return;
  element.textContent = message;
  element.hidden = false;
}

const nameInput = $('#user-name-input');
const nameButton = $('#btn-name-next');
if (nameInput && nameButton) {
  nameButton.addEventListener('click', async () => {
    const name = nameInput.value.trim();
    const error = $('#name-error');
    error.hidden = true;
    if (!name) {
      showError(error, 'Informe seu nome para continuar.');
      nameInput.focus();
      return;
    }

    nameButton.disabled = true;
    nameButton.textContent = 'Salvando…';
    try {
      await send('/onboarding/save-name', { user_name: name });
      window.location.href = '/onboarding/3';
    } catch (exception) {
      showError(error, exception.message || 'Não foi possível salvar seu nome.');
      nameButton.disabled = false;
      nameButton.textContent = 'Continuar →';
    }
  });

  nameInput.addEventListener('keydown', event => {
    if (event.key === 'Enter') {
      event.preventDefault();
      nameButton.click();
    }
  });
}

const driveButton = $('#btn-drive-connect');
const driveMessage = $('#drive-status-msg');
if (driveButton && driveMessage) {
  api('/drive/status').then(data => {
    if (data.authorized) {
      driveMessage.textContent = '✓ Google Drive já conectado.';
      driveMessage.className = 'onboarding-drive-status ok';
      driveButton.textContent = 'Conectado';
      driveButton.disabled = true;
      window.setTimeout(() => { window.location.href = '/onboarding/4'; }, 1200);
    }
  }).catch(exception => {
    driveMessage.textContent = exception.message || 'Não foi possível consultar o Google Drive.';
    driveMessage.className = 'onboarding-drive-status error';
  });

  driveButton.addEventListener('click', async () => {
    driveButton.disabled = true;
    driveButton.textContent = 'Aguardando autorização…';
    driveMessage.textContent = 'O navegador abrirá a autorização do Google.';
    driveMessage.className = 'onboarding-drive-status';
    try {
      await send('/drive/authorize', {});
      driveMessage.textContent = '✓ Google Drive conectado.';
      driveMessage.className = 'onboarding-drive-status ok';
      window.setTimeout(() => { window.location.href = '/onboarding/4'; }, 1000);
    } catch (exception) {
      driveMessage.textContent = exception.message || 'Não foi possível conectar ao Google Drive.';
      driveMessage.className = 'onboarding-drive-status error';
      driveButton.disabled = false;
      driveButton.textContent = 'Tentar novamente';
    }
  });
}

const finishButton = $('#btn-finish');
if (finishButton) {
  finishButton.addEventListener('click', async () => {
    const error = $('#finish-error');
    error.hidden = true;
    finishButton.disabled = true;
    finishButton.textContent = 'Concluindo…';
    try {
      const result = await send('/onboarding/complete', {});
      window.location.href = result.redirect || '/';
    } catch (exception) {
      showError(error, exception.message || 'Não foi possível concluir a configuração.');
      finishButton.disabled = false;
      finishButton.textContent = 'Abrir o Plano →';
    }
  });
}
