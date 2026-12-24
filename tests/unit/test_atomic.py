"""A escrita que troca o arquivo inteiro, ou não troca nada."""

from __future__ import annotations

from pathlib import Path

import pytest

from caissa.core import atomic
from caissa.core.atomic import write_bytes_atomically, write_text_atomically


def test_it_creates_the_folder_and_writes_what_write_text_would(tmp_path):
    text = "Cavaleiro é ♘\nsegunda linha\n"
    target = write_text_atomically(tmp_path / "nova" / "a.json", text)
    (tmp_path / "b.json").write_text(text, encoding="utf-8")
    assert target.read_bytes() == (tmp_path / "b.json").read_bytes()


def test_a_text_that_cannot_be_encoded_leaves_the_old_file_whole(tmp_path):
    target = tmp_path / "decisoes.json"
    target.write_text("o trabalho de ontem", encoding="utf-8")
    with pytest.raises(UnicodeEncodeError):
        write_text_atomically(target, "lixo \ud800")
    assert target.read_text(encoding="utf-8") == "o trabalho de ontem"


def test_a_failed_swap_keeps_the_old_file_and_leaves_no_temporary(tmp_path, monkeypatch):
    target = tmp_path / "decisoes.json"
    target.write_bytes(b"antes")
    monkeypatch.setattr(atomic, "_FIRST_WAIT_S", 0.0)

    def refuse(self: Path, _target: Path) -> Path:
        raise PermissionError("aberto em outro programa")

    monkeypatch.setattr(Path, "replace", refuse)
    with pytest.raises(PermissionError):
        write_bytes_atomically(target, b"depois")
    assert target.read_bytes() == b"antes"
    assert [p.name for p in tmp_path.iterdir()] == ["decisoes.json"]


def test_a_file_held_for_a_moment_is_still_replaced(tmp_path, monkeypatch):
    target = tmp_path / "decisoes.json"
    target.write_bytes(b"antes")
    monkeypatch.setattr(atomic, "_FIRST_WAIT_S", 0.0)
    real, calls = Path.replace, []

    def held_twice(self: Path, destination: Path) -> Path:
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError("o antivirus esta lendo")
        return real(self, destination)

    monkeypatch.setattr(Path, "replace", held_twice)
    write_bytes_atomically(target, b"depois")
    assert target.read_bytes() == b"depois"
