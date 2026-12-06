import { $, api, send, toast } from './api.js';

const statusRoot = $('#drive-status');

function paragraph(text, className = 'muted') {
  const element = document.createElement('p');
  element.className = className;
  element.textContent = text;
  return element;
}

function button(label, className, onClick) {
  const element = document.createElement('button');
  element.type = 'button';
  element.className = className;
  element.textContent = label;
  element.addEventListener('click', onClick);
  return element;
}

function formatDate(value) {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString('pt-BR');
}

function formatSize(value) {
  const bytes = Number(value);
  if (!Number.isFinite(bytes) || bytes < 0) return '';
  return `${new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 1 }).format(bytes / 1024 / 1024)} MB`;
}

function setBusy(element, busy, label) {
  element.disabled = busy;
  if (busy) element.textContent = label;
}

function render(data) {
  statusRoot.replaceChildren();
  const content = document.createElement('div');
  content.className = 'drive-status-content';

  if (data.authorized) {
    content.append(paragraph('● Google Drive conectado', 'badge green'));
    const file = data.drive_file;
    if (file) {
      const size = formatSize(file.size);
      content.append(paragraph(
        `Backup no Drive: ${formatDate(file.modifiedTime)}${size ? ` · ${size}` : ''}`
      ));
    } else if (data.drive_error) {
      content.append(paragraph(data.drive_error, 'form-error'));
    } else {
      content.append(paragraph('Nenhum backup foi localizado na pasta do Plano.'));
    }
    if (data.last_ok) {
      content.append(paragraph(`Última sincronização nesta execução: ${formatDate(data.last_ok * 1000)}`));
    }
    if (data.last_error) {
      content.append(paragraph(`Falha na sincronização automática: ${data.last_error}`, 'form-error'));
    }
    content.append(paragraph(`Sincronização automática: a cada ${data.interval_m || 15} minutos.`));

    const actions = document.createElement('div');
    actions.className = 'drive-actions';
    actions.append(
      button('Sincronizar agora', 'button primary', async event => {
        const control = event.currentTarget;
        setBusy(control, true, 'Sincronizando…');
        try {
          await send('/drive/sync', {});
          toast('Backup enviado ao Google Drive.');
        } catch (error) {
          toast(error.message);
        }
        await load();
      }),
      button('Desconectar neste computador', 'button secondary', async () => {
        if (!confirm('Remover a autorização salva neste computador? O arquivo de backup no Drive será mantido.')) return;
        try {
          await send('/drive/revoke', {});
          toast('Google Drive desconectado neste computador.');
          await load();
        } catch (error) {
          toast(error.message);
        }
      })
    );
    content.append(actions);
  } else {
    content.append(paragraph('○ Google Drive não conectado', 'badge'));
    content.append(paragraph('Conecte sua conta para ativar a cópia automática a cada 15 minutos.'));
    content.append(paragraph('O Plano solicita acesso limitado aos arquivos que ele cria no Drive; não lê seus outros arquivos.'));
    content.append(button('Conectar Google Drive', 'button primary', async event => {
      const control = event.currentTarget;
      setBusy(control, true, 'Aguardando autorização…');
      try {
        await send('/drive/authorize', {});
        toast('Google Drive conectado.');
        await load();
      } catch (error) {
        toast(error.message);
        control.disabled = false;
        control.textContent = 'Conectar Google Drive';
      }
    }));
  }

  statusRoot.append(content);
}

async function load() {
  try {
    render(await api('/drive/status'));
  } catch (error) {
    statusRoot.replaceChildren(paragraph(error.message, 'form-error'));
  }
}

load();
