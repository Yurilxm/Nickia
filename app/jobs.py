"""Nickia - estado dos jobs em memoria."""
import multiprocessing as mp
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from config import OUTPUT_DIR

_JOBS: Dict[str, Dict[str, Any]] = {}
_LOCK = threading.Lock()

# Armazena processos ativos para poder fazer terminate() real
_PROCESSES: Dict[str, mp.Process] = {}
_PROCESSES_LOCK = threading.Lock()


def new_job(sentences_total: int = 0) -> str:
    jid = uuid.uuid4().hex[:12]
    with _LOCK:
        _JOBS[jid] = {
            "id": jid,
            "status": "queued",
            "progress": 0,
            "sentences_total": sentences_total,
            "sentences_done": 0,
            "current_sentence": "",
            "started_at": time.time(),
            "finished_at": None,
            "result": None,
            "error": None,
            "cancel_requested": False,
        }
    return jid


def update(jid: str, **kwargs) -> None:
    with _LOCK:
        if jid in _JOBS:
            _JOBS[jid].update(kwargs)


def get(jid: str) -> Optional[Dict[str, Any]]:
    with _LOCK:
        j = _JOBS.get(jid)
        return dict(j) if j else None


def cleanup_old(max_age_s: int = 3600) -> None:
    now = time.time()
    with _LOCK:
        for jid in list(_JOBS.keys()):
            j = _JOBS[jid]
            if j["finished_at"] and (now - j["finished_at"]) > max_age_s:
                del _JOBS[jid]

    # Limpeza de diretórios temporários órfãos (_job_*)
    try:
        for p in OUTPUT_DIR.glob("_job_*"):
            if p.is_dir():
                # Remove se tem mais de 1 hora
                if now - p.stat().st_mtime > max_age_s:
                    shutil.rmtree(p, ignore_errors=True)
    except Exception:
        pass


def set_process(jid: str, process: mp.Process) -> None:
    """Registra o processo associado a um job."""
    with _PROCESSES_LOCK:
        _PROCESSES[jid] = process


def get_process(jid: str) -> Optional[mp.Process]:
    """Obtém o processo associado a um job."""
    with _PROCESSES_LOCK:
        return _PROCESSES.get(jid)


def pop_process(jid: str) -> Optional[mp.Process]:
    """Remove e retorna o processo associado a um job."""
    with _PROCESSES_LOCK:
        return _PROCESSES.pop(jid, None)
