"""Restaura um backup V3 do Google Drive para um arquivo local novo."""

import argparse
from pathlib import Path
import sys

from tracker.drive_sync import _load_creds, download


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        required=True,
        help="Caminho do novo banco local que receberá o backup validado.",
    )
    args = parser.parse_args()
    target = Path(args.output).expanduser().resolve()

    if target.exists():
        print(f"O destino já existe; nenhum dado foi sobrescrito: {target}", file=sys.stderr)
        return 1

    try:
        print("Autorizando acesso ao Google Drive…")
        _load_creds(interactive=True)
        print("Baixando e validando o backup…")
        result = download(target)
    except Exception as error:
        print(f"A restauração não foi concluída: {error}", file=sys.stderr)
        return 1

    print(f"Backup restaurado e validado: {result['path']} ({result['size']} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
