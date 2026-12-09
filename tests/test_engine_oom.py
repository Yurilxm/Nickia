"""
Testes para detecção de OOM no engine e worker.
"""
import pytest
from unittest.mock import Mock, patch, MagicMock
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class TestEngineOOMDetection:
    """Testes para detecção de OOM no engine."""

    def test_oom_keywords_in_error_message(self):
        """Testa detecção de palavras-chave de OOM em mensagens de erro."""
        # Não vamos rodar o worker real, apenas testar a lógica de detecção
        oom_messages = [
            "CUDA out of memory",
            "out of memory",
            "MemoryError: cannot allocate memory",
            "std::bad_alloc",
            "not enough memory",
            "memory allocation failed",
        ]

        non_oom_messages = [
            "File not found",
            "Invalid voice",
            "Connection timeout",
            "ValueError: invalid input",
        ]

        def is_oom_error(error_str: str) -> bool:
            error_lower = error_str.lower()
            return any(keyword in error_lower for keyword in [
                "out of memory", "oom", "memoryerror", "cuda out of memory",
                "alloc", "cannot allocate", "bad alloc", "std::bad_alloc",
                "memory allocation failed", "not enough memory"
            ]) or "memoryerror" in type(Exception()).__name__.lower()

        for msg in oom_messages:
            assert is_oom_error(msg), f"Deveria detectar OOM em: {msg}"

        for msg in non_oom_messages:
            assert not is_oom_error(msg), f"NÃO deveria detectar OOM em: {msg}"

    def test_oom_error_type_detection(self):
        """Testa detecção por tipo de exceção."""
        def is_oom_error_type(error: Exception) -> bool:
            return "memoryerror" in type(error).__name__.lower()

        assert is_oom_error_type(MemoryError("out of memory"))
        assert is_oom_error_type(MemoryError("cannot allocate"))
        assert not is_oom_error_type(ValueError("invalid"))
        assert not is_oom_error_type(RuntimeError("cuda error"))


class TestWorkerManagerOOM:
    """Testes para WorkerManager detectar OOM."""

    def test_oom_detection_logic(self):
        """Testa a lógica de detecção de OOM isoladamente (sem semaphore real)."""
        from app.main import WorkerManager

        # Testa a função _is_oom_error interna
        manager = WorkerManager(max_workers=2, min_workers=1)

        # Acessa método privado para testar
        oom_errors = [
            MemoryError("out of memory"),
            RuntimeError("CUDA out of memory"),
            Exception("cannot allocate memory"),
            MemoryError("std::bad_alloc"),
            Exception("not enough memory"),
            RuntimeError("memory allocation failed"),
        ]

        non_oom_errors = [
            ValueError("invalid input"),
            FileNotFoundError("file not found"),
            RuntimeError("connection timeout"),
            Exception("unknown error"),
        ]

        for err in oom_errors:
            is_oom = manager._is_oom_error(err)
            assert is_oom, f"Deveria detectar OOM em: {err}"

        for err in non_oom_errors:
            is_oom = manager._is_oom_error(err)
            assert not is_oom, f"NÃO deveria detectar OOM em: {err}"

    def test_worker_manager_state_tracking(self):
        """Testa rastreamento de estado do WorkerManager."""
        from app.main import WorkerManager

        manager = WorkerManager(max_workers=3, min_workers=1)

        # Estado inicial
        assert manager.current_workers == 3
        assert manager.max_workers == 3
        assert manager.min_workers == 1
        assert manager._oom_count == 0

        # Simula OOM (mockando _recreate_semaphore para não travar)
        original_recreate = manager._recreate_semaphore
        manager._recreate_semaphore = lambda x: None

        manager.handle_worker_error(MemoryError("oom"), "jid-1")
        assert manager.current_workers == 2
        assert manager._oom_count == 1

        manager.handle_worker_error(RuntimeError("CUDA out of memory"), "jid-2")
        assert manager.current_workers == 1
        assert manager._oom_count == 2

        # No mínimo, não reduz mais
        manager.handle_worker_error(Exception("not enough memory"), "jid-3")
        assert manager.current_workers == 1
        assert manager._oom_count == 3

        # Restaura
        manager._recreate_semaphore = original_recreate


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
