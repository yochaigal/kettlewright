"""Heavy work, made light for everyone else (app/lib/aside.py)."""

import ctypes
from types import SimpleNamespace

import pytest

from app.lib.aside import returning_memory


def test_memory_goes_back_to_the_system_after_heavy_work_even_when_it_fails(monkeypatch):
    returned = []
    monkeypatch.setattr(ctypes, 'CDLL', lambda library: SimpleNamespace(malloc_trim=returned.append))
    with returning_memory():
        assert returned == []
    assert returned == [0]
    with pytest.raises(ValueError), returning_memory():
        raise ValueError
    assert returned == [0, 0]


def test_a_system_whose_c_library_cannot_return_memory_goes_on(monkeypatch):
    monkeypatch.setattr(ctypes, 'CDLL', lambda library: SimpleNamespace())
    with returning_memory():
        pass
