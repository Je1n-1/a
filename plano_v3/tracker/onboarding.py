"""Leitura e gravação do estado de apresentação inicial do Plano."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

_CONFIG_PATH: Path | None = None


def set_config_path(path: Path) -> None:
    """Define o config padrão; apps de teste podem passar um caminho próprio."""
    global _CONFIG_PATH
    _CONFIG_PATH = Path(path).expanduser().resolve()


def _selected_path(path: Path | None = None) -> Path | None:
    selected = path if path is not None else _CONFIG_PATH
    return Path(selected).expanduser().resolve() if selected is not None else None


def _load(path: Path | None = None) -> dict:
    selected = _selected_path(path)
    if selected is None or not selected.is_file():
        return {}
    try:
        data = json.loads(selected.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"Não foi possível ler a configuração local: {selected}") from error
    if not isinstance(data, dict):
        raise ValueError("A configuração local precisa ser um objeto JSON.")
    return data


def _save(data: dict, path: Path | None = None) -> None:
    selected = _selected_path(path)
    if selected is None:
        raise RuntimeError("Caminho da configuração local não foi definido.")
    selected.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f"{selected.name}.", suffix=".tmp", dir=selected.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as output:
            json.dump(data, output, ensure_ascii=False, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, selected)
    finally:
        temporary.unlink(missing_ok=True)


def is_done(path: Path | None = None) -> bool:
    return bool(_load(path).get("onboarding_done"))


def get_user_name(path: Path | None = None) -> str:
    value = _load(path).get("user_name", "")
    return value.strip() if isinstance(value, str) else ""


def save_user_name(user_name: str, path: Path | None = None) -> None:
    data = _load(path)
    data["user_name"] = user_name.strip()
    _save(data, path)


def complete(user_name: str = "", path: Path | None = None) -> None:
    """Marca o tutorial como concluído sem perder outras chaves do config."""
    data = _load(path)
    name = user_name.strip() or str(data.get("user_name", "")).strip()
    if not name:
        raise ValueError("Informe seu nome antes de concluir o onboarding.")
    data["user_name"] = name
    data["onboarding_done"] = True
    _save(data, path)
