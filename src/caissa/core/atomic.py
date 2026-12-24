"""Escrita de arquivo que não deixa arquivo pela metade.

``Path.write_text`` trunca o destino antes de escrever: uma queda, um disco cheio ou um texto
que a codificação recusa, nesse intervalo, deixa 0 byte no lugar das decisões que uma pessoa
levou horas para tomar. Aqui o conteúdo vai para um temporário **vizinho** (renomear entre
volumes não é atômico) e só troca de lugar quando está inteiro no disco.
"""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

__all__ = ["write_bytes_atomically", "write_text_atomically"]

_ATTEMPTS = 5
"""Vezes que a troca insiste: no Windows o antivírus segura o arquivo novo por um instante."""

_FIRST_WAIT_S = 0.05


def write_text_atomically(path: Path | str, text: str) -> Path:
    """Write ``text`` as UTF-8, with the platform's line ending as ``Path.write_text`` does.

    Args:
        path: The destination. Its folder is created when missing.
        text: The whole new content.

    Returns:
        The destination.

    Raises:
        OSError: When the content cannot be written; the previous file is intact.
        UnicodeEncodeError: When ``text`` holds a lone surrogate; same guarantee.
    """
    return write_bytes_atomically(path, text.replace("\n", os.linesep).encode("utf-8"))


def write_bytes_atomically(path: Path | str, data: bytes) -> Path:
    """Write ``data`` so that a reader sees the old file or the new one, never a part.

    Args:
        path: The destination. Its folder is created when missing.
        data: The whole new content.

    Returns:
        The destination.

    Raises:
        OSError: When the content cannot be written; the previous file is intact.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    temporary = Path(name)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        _swap(temporary, target)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return target


def _swap(temporary: Path, target: Path) -> None:
    """Rename over ``target``, insisting while another program holds it for a moment."""
    for attempt in range(1, _ATTEMPTS):
        try:
            temporary.replace(target)
        except PermissionError:
            time.sleep(_FIRST_WAIT_S * attempt)
        else:
            return
    temporary.replace(target)
