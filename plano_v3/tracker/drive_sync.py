"""Backup opcional do banco V3 no Google Drive da pessoa usuária.

O escopo OAuth é limitado a arquivos criados ou explicitamente abertos pelo
Plano. O token de renovação fica em LocalAppData, fora do repositório.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_LOCAL_APP_DATA = Path(
    os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
)
_APP_DATA = _LOCAL_APP_DATA / "PlanoV3"
_TOKEN_PATH = _APP_DATA / "drive_token.json"
_CREDS_PATH = Path(__file__).with_name("drive_credentials.json")
_DRIVE_FOLDER_NAME = "plano."
_DRIVE_FILE_NAME = "plano_backup.db"
_DRIVE_MIME = "application/x-sqlite3"
_SCOPES = ["https://www.googleapis.com/auth/drive.file"]
_TOKEN_LOCK = threading.Lock()


def _save_token(creds: Any) -> None:
    """Salva o token atomicamente fora da pasta do código."""
    _APP_DATA.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix="drive_token.", suffix=".tmp", dir=_APP_DATA
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            output.write(creds.to_json())
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, _TOKEN_PATH)
    finally:
        temporary.unlink(missing_ok=True)


def _load_creds(*, interactive: bool = True):
    """Carrega/renova o token; só inicia OAuth no fluxo explícito de autorização."""
    from google.auth.exceptions import GoogleAuthError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    with _TOKEN_LOCK:
        creds = None
        if _TOKEN_PATH.exists():
            try:
                creds = Credentials.from_authorized_user_file(str(_TOKEN_PATH), _SCOPES)
            except (OSError, ValueError, TypeError):
                logger.warning("Token local do Google Drive inválido; será necessário reconectar.")

        if creds and creds.valid:
            return creds

        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                _save_token(creds)
                return creds
            except (GoogleAuthError, OSError, ValueError) as error:
                logger.warning("Não foi possível renovar a autorização do Google Drive: %s", error)
                if not interactive:
                    raise RuntimeError(
                        "A autorização do Google Drive expirou. Reconecte a conta nas configurações."
                    ) from error

        if not interactive:
            raise RuntimeError("Conecte uma conta Google antes de sincronizar o Drive.")
        if not _CREDS_PATH.is_file():
            raise FileNotFoundError(
                f"Credenciais OAuth ausentes em {_CREDS_PATH}. "
                "Configure um cliente OAuth do tipo Aplicativo para computador."
            )

        flow = InstalledAppFlow.from_client_secrets_file(str(_CREDS_PATH), _SCOPES)
        creds = flow.run_local_server(port=0, open_browser=True)
        _save_token(creds)
        return creds


def is_authorized() -> bool:
    """Indica se existe token local utilizável ou renovável, sem abrir navegador."""
    if not _TOKEN_PATH.is_file():
        return False
    try:
        from google.oauth2.credentials import Credentials

        with _TOKEN_LOCK:
            creds = Credentials.from_authorized_user_file(str(_TOKEN_PATH), _SCOPES)
        return bool(creds and (creds.valid or creds.refresh_token))
    except (ImportError, OSError, ValueError, TypeError):
        return False


def revoke() -> None:
    """Remove o token salvo neste computador; não revoga a autorização na conta Google."""
    with _TOKEN_LOCK:
        _TOKEN_PATH.unlink(missing_ok=True)


def _build_service():
    from googleapiclient.discovery import build

    return build(
        "drive", "v3", credentials=_load_creds(interactive=False), cache_discovery=False
    )


def _find_folder(service) -> str | None:
    result = (
        service.files()
        .list(
            q=(
                f"name='{_DRIVE_FOLDER_NAME}' and "
                "mimeType='application/vnd.google-apps.folder' and 'root' in parents "
                "and trashed=false"
            ),
            spaces="drive",
            fields="files(id,name)",
            pageSize=100,
            orderBy="createdTime",
        )
        .execute()
    )
    folders = result.get("files", [])
    return folders[0]["id"] if folders else None


def _get_or_create_folder(service) -> str:
    """Busca ou cria a pasta do Plano no Drive."""
    folder_id = _find_folder(service)
    if folder_id:
        return folder_id
    folder = (
        service.files()
        .create(
            body={"name": _DRIVE_FOLDER_NAME, "mimeType": "application/vnd.google-apps.folder"},
            fields="id",
        )
        .execute()
    )
    return folder["id"]


def _get_backup_file(service, folder_id: str) -> dict | None:
    result = (
        service.files()
        .list(
            q=f"name='{_DRIVE_FILE_NAME}' and '{folder_id}' in parents and trashed=false",
            spaces="drive",
            fields="files(id,name,modifiedTime,size)",
            pageSize=100,
            orderBy="modifiedTime desc",
        )
        .execute()
    )
    files = result.get("files", [])
    return files[0] if files else None


def upload(database_path: Path) -> dict:
    """Faz backup consistente, valida a cópia e envia/atualiza o arquivo no Drive."""
    from googleapiclient.http import MediaFileUpload
    from tracker.storage import copy_database

    database_path = Path(database_path).resolve()
    with tempfile.TemporaryDirectory(prefix="plano-drive-") as temporary_directory:
        backup_path = Path(temporary_directory) / _DRIVE_FILE_NAME
        # copy_database usa a API de backup do SQLite e valida a cópia sem tocar
        # nos metadados de backup local do banco ativo.
        copy_database(database_path, backup_path)

        service = _build_service()
        folder_id = _get_or_create_folder(service)
        existing = _get_backup_file(service, folder_id)
        media = MediaFileUpload(str(backup_path), mimetype=_DRIVE_MIME, resumable=False)
        metadata = {"name": _DRIVE_FILE_NAME}
        try:
            if existing:
                result = (
                    service.files()
                    .update(
                        fileId=existing["id"],
                        body=metadata,
                        media_body=media,
                        fields="id,name,modifiedTime,size",
                    )
                    .execute()
                )
            else:
                metadata["parents"] = [folder_id]
                result = (
                    service.files()
                    .create(
                        body=metadata,
                        media_body=media,
                        fields="id,name,modifiedTime,size",
                    )
                    .execute()
                )
        finally:
            # MediaFileUpload keeps the file handle open after execute(); close
            # it before TemporaryDirectory removes the SQLite snapshot on Windows.
            media._fd.close()

    logger.info(
        "Backup do Plano enviado ao Drive; arquivo=%s, modificado=%s",
        result.get("name"),
        result.get("modifiedTime"),
    )
    return result


def download(target_path: Path) -> dict:
    """Baixa e valida um backup em um novo arquivo, sem sobrescrever destinos."""
    from googleapiclient.http import MediaIoBaseDownload
    from tracker.storage import copy_database

    target_path = Path(target_path).expanduser().resolve()
    if target_path.exists():
        raise FileExistsError(f"O destino já existe; nenhum arquivo foi sobrescrito: {target_path}")

    service = _build_service()
    folder_id = _find_folder(service)
    if not folder_id:
        raise FileNotFoundError("A pasta 'plano.' não existe no Google Drive.")
    backup_file = _get_backup_file(service, folder_id)
    if not backup_file:
        raise FileNotFoundError("Nenhum backup encontrado na pasta 'plano.' do Google Drive.")

    target_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="plano-drive-download-") as temporary_directory:
        temporary_backup = Path(temporary_directory) / _DRIVE_FILE_NAME
        request = service.files().get_media(fileId=backup_file["id"])
        with temporary_backup.open("xb") as output:
            downloader = MediaIoBaseDownload(output, request)
            done = False
            while not done:
                _, done = downloader.next_chunk()
            output.flush()
            os.fsync(output.fileno())

        # A cópia local só aparece no destino final depois da validação SQLite.
        copy_database(temporary_backup, target_path)

    size = target_path.stat().st_size
    logger.info("Backup do Drive restaurado para um arquivo validado (%s bytes).", size)
    return {"path": str(target_path), "size": size}


def backup_info() -> dict | None:
    """Retorna metadados do backup mais recente, sem criar pasta no Drive."""
    service = _build_service()
    folder_id = _find_folder(service)
    return _get_backup_file(service, folder_id) if folder_id else None


class AutoSync:
    """Sincronização em segundo plano, com operações de upload serializadas."""

    def __init__(self, database_path: Path, interval_minutes: int = 15):
        if isinstance(interval_minutes, bool) or not isinstance(interval_minutes, int):
            raise ValueError("O intervalo da sincronização deve ser um número inteiro de minutos.")
        if interval_minutes < 1:
            raise ValueError("O intervalo da sincronização deve ser de pelo menos 1 minuto.")
        self._db = Path(database_path).resolve()
        self._interval = interval_minutes * 60
        self._state_lock = threading.Lock()
        self._sync_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_ok: float | None = None
        self._last_error: str | None = None

    def start(self) -> None:
        if not is_authorized():
            logger.info("Sincronização com Drive não iniciada: conta ainda não autorizada.")
            return
        with self._state_lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop = threading.Event()
            self._thread = threading.Thread(
                target=self._loop, daemon=True, name="plano-drive-sync"
            )
            self._thread.start()
        logger.info("Sincronização com Drive iniciada (intervalo de %d min).", self._interval // 60)

    def stop(self) -> None:
        self._stop.set()

    def sync_now(self) -> dict:
        """Envia uma cópia atual imediatamente; erros são propagados ao chamador."""
        try:
            with self._sync_lock:
                result = upload(self._db)
        except Exception as error:
            with self._state_lock:
                self._last_error = str(error)
            raise
        with self._state_lock:
            self._last_ok = time.time()
            self._last_error = None
        return result

    @property
    def status(self) -> dict:
        with self._state_lock:
            return {
                "authorized": is_authorized(),
                "last_ok": self._last_ok,
                "last_error": self._last_error,
                "interval_m": self._interval // 60,
            }

    def _loop(self) -> None:
        # Dá tempo ao servidor local para concluir sua inicialização.
        if self._stop.wait(60):
            return
        while not self._stop.is_set():
            try:
                self.sync_now()
                logger.info("Backup automático do Plano concluído.")
            except Exception as error:
                with self._state_lock:
                    self._last_error = str(error)
                logger.warning("Falha no backup automático do Plano: %s", error)
            if self._stop.wait(self._interval):
                return
