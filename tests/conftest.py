"""Fixtures compartilhadas dos testes."""
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))


# Desabilita warmup do engine e loading real durante testes
@pytest.fixture(autouse=True)
def disable_engine_warmup():
    """Desabilita carregamento do engine real durante testes."""
    with patch("app.main._engine") as mock_engine:
        mock_engine.load = MagicMock()
        mock_engine.generate = MagicMock()
        mock_engine.sr = 24000
        with patch("app.main._ensure_engine_loaded", MagicMock()):
            with patch("engine.chatterbox_ptbr.ChatterboxPTBR") as mock_chatterbox:
                mock_instance = MagicMock()
                mock_instance.load = MagicMock()
                mock_instance.generate = MagicMock()
                mock_instance.sr = 24000
                mock_chatterbox.return_value = mock_instance
                yield


@pytest.fixture
def tmp_outputs(monkeypatch, tmp_path):
    """Redireciona OUTPUT_DIR/VOICES_DIR para uma pasta temporaria."""
    import config
    out = tmp_path / "output"
    voices = tmp_path / "voices"
    out.mkdir()
    voices.mkdir()
    monkeypatch.setattr(config, "OUTPUT_DIR", out)
    monkeypatch.setattr(config, "VOICES_DIR", voices)
    return out, voices


@pytest.fixture
def client(tmp_outputs, disable_engine_warmup):
    """Cliente FastAPI com config isolada."""
    from fastapi.testclient import TestClient
    # reimporta o app para pegar a nova config
    import importlib
    import app.main as main_mod
    importlib.reload(main_mod)
    return TestClient(main_mod.app)
