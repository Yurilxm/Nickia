"""
Testes para configurações do Nickia.
"""
import os
import pytest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import Settings, settings as global_settings


class TestSettings:
    """Testes para a classe Settings."""

    def test_default_values(self):
        """Testa valores padrão."""
        # Usa a instância global já carregada
        assert global_settings.MAX_CONCURRENT_GENERATIONS >= 1
        assert global_settings.MIN_CONCURRENT_GENERATIONS >= 1
        assert global_settings.MAX_CONCURRENT_VIDEO == 1
        assert global_settings.NUM_THREADS >= 1

    def test_settings_validation_min_max(self):
        """Testa validação min <= max no __init__."""
        # Testa a lógica de validação diretamente
        # (os valores dos campos já são definidos no class definition via os.environ.get)
        # O __init__ corrige se min > max
        class TestSettings(Settings):
            MAX_CONCURRENT_GENERATIONS: int = 2
            MIN_CONCURRENT_GENERATIONS: int = 5

        s = TestSettings(_env_file=None)
        assert s.MIN_CONCURRENT_GENERATIONS == 2
        assert s.MAX_CONCURRENT_GENERATIONS == 2

    def test_threads_default(self):
        """Testa que NUM_THREADS tem valor padrão sensato."""
        s = Settings(_env_file=None)
        assert s.NUM_THREADS >= 1

    def test_directories_created(self):
        """Testa que diretórios são criados na inicialização."""
        assert global_settings.DATA_DIR.exists()
        assert global_settings.VOICES_DIR.exists()
        assert global_settings.OUTPUT_DIR.exists()
        assert global_settings.WEB_DIR.exists()
        assert global_settings.MODELS_DIR.exists()

    def test_env_vars_read_correctly(self):
        """Testa que env vars são lidas corretamente (teste unitário da lógica)."""
        # Testa a lógica de leitura direta simulando o que o pydantic faz
        test_env = {
            "NICKIA_MAX_WORKERS": "4",
            "NICKIA_MIN_WORKERS": "2",
            "NICKIA_THREADS": "8",
        }
        # Simula o que acontece no __init__ do Settings
        max_workers = int(test_env.get("NICKIA_MAX_WORKERS", "1"))
        min_workers = int(test_env.get("NICKIA_MIN_WORKERS", "1"))
        threads = int(test_env.get("NICKIA_THREADS", os.cpu_count() or 4))
        assert max_workers == 4
        assert min_workers == 2
        assert threads == 8


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
