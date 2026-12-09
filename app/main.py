"""Nickia - backend FastAPI (v0.5)."""
import json
import logging
import multiprocessing as mp
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List, Optional, Annotated

import numpy as np
from unidecode import unidecode

# Configura multiprocessing para spawn (mais seguro no Windows)
mp.set_start_method("spawn", force=True)

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints

# Type aliases para Pydantic v2
NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]
StrMax60 = Annotated[str, StringConstraints(min_length=1, max_length=60)]
StrMax40 = Annotated[str, StringConstraints(min_length=1, max_length=40)]
StrMax5000 = Annotated[str, StringConstraints(min_length=1, max_length=5000)]

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from config import (
    DEFAULT_CFG_WEIGHT,
    DEFAULT_EXAGGERATION,
    DEFAULT_LANGUAGE,
    DEFAULT_REF_AUDIO,
    DEFAULT_TEMPERATURE,
    LOG_JSON,
    LOG_LEVEL,
    MAX_CHARS_PER_SENTENCE,
    MAX_CONCURRENT_GENERATIONS,
    MIN_CONCURRENT_GENERATIONS,
    MAX_CONCURRENT_VIDEO,
    OUTPUT_DIR,
    PAUSE_BETWEEN_SENTENCES_MS,
    VOICES_DIR,
    WEB_DIR,
)
from engine.chatterbox_ptbr import ChatterboxPTBR
from text import normalize as text_normalize
from text import pronunciation, split
from audio.concat import concat_wavs
from audio.convert import wav_to_mp3
from audio.video import compose as video_compose
from app import jobs

# ==================== Logging estruturado ====================

class JsonFormatter(logging.Formatter):
    """Formatter JSON para logs estruturados."""
    def format(self, record: logging.LogRecord) -> str:
        log_obj = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            log_obj["exception"] = self.formatException(record.exc_info)
        # Adiciona campos extras se existirem
        for key, value in record.__dict__.items():
            if key not in {"name", "msg", "args", "levelname", "levelno", "pathname",
                          "filename", "module", "lineno", "funcName", "created",
                          "msecs", "relativeCreated", "thread", "threadName",
                          "processName", "process", "exc_info", "exc_text",
                          "stack_info", "getMessage", "asctime", "message"}:
                log_obj[key] = value
        return json.dumps(log_obj, ensure_ascii=False)


def setup_logging():
    """Configura logging baseado em LOG_LEVEL e LOG_JSON do config."""
    level = getattr(logging, LOG_LEVEL.upper(), logging.INFO)
    handler = logging.StreamHandler(sys.stdout)
    if LOG_JSON:
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter(
            "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
            datefmt="%H:%M:%S"
        ))
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)
    # Silencia loggers verbosos de terceiros
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

# Configura logging imediatamente
setup_logging()
log = logging.getLogger("nickia")

_engine = ChatterboxPTBR()
_engine_loaded = False
_engine_lock = threading.Lock()

_VALID_VIDEO_MODES = {"auto", "loop", "match_audio"}
_SAFE_NAME = re.compile(r"[^a-zA-Z0-9_\-]+")
_SAFE_ID = re.compile(r"[a-zA-Z0-9_\-.]{1,40}")  # permite . para .wav

_INDEX_PATH = OUTPUT_DIR / "index.json"
_index_lock = threading.Lock()

# Queue para comunicação com processos filhos
_progress_queues: dict[str, mp.Queue] = {}
_progress_queues_lock = threading.Lock()

# ==================== Worker Manager com Fallback ====================

class WorkerManager:
    """
    Gerencia workers de geração com fallback automático em caso de OOM.

    Se um worker falhar por falta de memória (OOM, MemoryError, CUDA OOM, etc.),
    reduz o número de workers concorrentes e tenta novamente.
    """

    def __init__(self, max_workers: int, min_workers: int):
        self._max_workers = max_workers
        self._min_workers = min_workers
        self._current_workers = max_workers
        self._semaphore = threading.Semaphore(max_workers)
        self._lock = threading.Lock()
        self._oom_count = 0
        self._last_oom_time = 0.0

    @property
    def current_workers(self) -> int:
        with self._lock:
            return self._current_workers

    @property
    def max_workers(self) -> int:
        return self._max_workers

    @property
    def min_workers(self) -> int:
        return self._min_workers

    def acquire(self, timeout: float = 300) -> bool:
        """Adquire um slot de worker."""
        return self._semaphore.acquire(timeout=timeout)

    def release(self):
        """Libera um slot de worker."""
        self._semaphore.release()

    def _recreate_semaphore(self, new_count: int):
        """Recria o semáforo com novo número de workers."""
        # Drena o semáforo atual
        while True:
            try:
                self._semaphore.acquire(timeout=0.01)
            except Exception:
                break
        # Cria novo semáforo
        self._semaphore = threading.Semaphore(new_count)

    def _is_oom_error(self, error: Exception) -> bool:
        """Verifica se um erro é de memória (OOM)."""
        error_str = str(error).lower()
        error_type = type(error).__name__.lower()
        return any(keyword in error_str for keyword in [
            "out of memory", "oom", "memoryerror", "cuda out of memory",
            "alloc", "cannot allocate", "bad alloc", "std::bad_alloc",
            "memory allocation failed", "not enough memory"
        ]) or "memoryerror" in error_type

    def handle_worker_error(self, error: Exception, jid: str) -> bool:
        """
        Trata erro do worker. Retorna True se deve tentar novamente com menos workers.

        Detecta erros de memória (OOM) e reduz workers automaticamente.
        """
        if not self._is_oom_error(error):
            return False

        with self._lock:
            now = time.time()
            self._oom_count += 1
            self._last_oom_time = now

            if self._current_workers > self._min_workers:
                old_count = self._current_workers
                self._current_workers -= 1
                self._recreate_semaphore(self._current_workers)
                log.warning(
                    "worker_oom_fallback",
                    extra={
                        "jid": jid,
                        "old_workers": old_count,
                        "new_workers": self._current_workers,
                        "oom_count": self._oom_count,
                        "error": str(error)[:200],
                    }
                )
                return True
            else:
                log.error(
                    "worker_oom_no_more_fallback",
                    extra={
                        "jid": jid,
                        "current_workers": self._current_workers,
                        "min_workers": self._min_workers,
                        "oom_count": self._oom_count,
                        "error": str(error)[:200],
                    }
                )
                return False

    def get_status(self) -> dict:
        """Retorna status do gerenciador para health check."""
        with self._lock:
            return {
                "current_workers": self._current_workers,
                "max_workers": self._max_workers,
                "min_workers": self._min_workers,
                "oom_count": self._oom_count,
                "last_oom_time": self._last_oom_time,
            }


# Instância global do gerenciador de workers
_worker_manager = WorkerManager(MAX_CONCURRENT_GENERATIONS, MIN_CONCURRENT_GENERATIONS)

# Semáforo de vídeo (sem fallback por enquanto)
_video_semaphore = threading.Semaphore(MAX_CONCURRENT_VIDEO)


def _ensure_engine_loaded():
    global _engine_loaded
    with _engine_lock:
        if not _engine_loaded:
            _engine.load()
            _engine_loaded = True


def _load_index() -> dict:
    if not _INDEX_PATH.exists():
        return {}
    try:
        return json.loads(_INDEX_PATH.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def _save_index(idx: dict):
    tmp = _INDEX_PATH.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(idx, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp.replace(_INDEX_PATH)  # atômico no Windows também


def _set_name(jid: str, name: str):
    with _index_lock:
        idx = _load_index()
        if jid in idx:
            idx[jid]["name"] = name
        else:
            idx[jid] = {"name": name, "created_at": int(time.time())}
        _save_index(idx)


def _should_cancel(jid: str) -> bool:
    j = jobs.get(jid)
    return bool(j and j.get("cancel_requested"))


def _slugify(name: str) -> str:
    nome = Path(name).stem
    nome = unidecode(nome)
    nome = _SAFE_NAME.sub("_", nome).strip("_")
    return nome or "voz"


# ==================== Worker para multiprocessing ====================

def _generation_worker(jid: str, req_dict: dict, progress_queue: mp.Queue):
    """
    Função que roda em processo separado para geração de áudio.
    Carrega seu próprio engine e envia progresso via queue.
    """
    import logging
    import sys
    from pathlib import Path

    # Configura logging no processo filho
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stdout,
    )
    worker_log = logging.getLogger(f"nickia.worker.{jid[:8]}")

    # Imports locais (evita problemas de pickling)
    from config import (
        DEFAULT_CFG_WEIGHT,
        DEFAULT_EXAGGERATION,
        DEFAULT_LANGUAGE,
        DEFAULT_REF_AUDIO,
        DEFAULT_TEMPERATURE,
        MAX_CHARS_PER_SENTENCE,
        OUTPUT_DIR,
        PAUSE_BETWEEN_SENTENCES_MS,
        VOICES_DIR,
    )
    from engine.chatterbox_ptbr import ChatterboxPTBR
    from text import normalize as text_normalize
    from text import pronunciation, split
    from audio.concat import concat_wavs
    from audio.convert import wav_to_mp3
    import soundfile as sf
    import json
    import re
    from unidecode import unidecode

    _SAFE_NAME = re.compile(r"[^a-zA-Z0-9_\-]+")
    _SAFE_ID = re.compile(r"[a-zA-Z0-9_\-]{1,40}")
    _INDEX_PATH = OUTPUT_DIR / "index.json"

    def send_progress(status: str, progress: int, **extra):
        progress_queue.put({
            "jid": jid,
            "status": status,
            "progress": progress,
            **extra
        })

    def load_index():
        if not _INDEX_PATH.exists():
            return {}
        try:
            return json.loads(_INDEX_PATH.read_text(encoding="utf-8-sig"))
        except Exception:
            return {}

    def save_index(idx: dict):
        tmp = _INDEX_PATH.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(idx, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp.replace(_INDEX_PATH)

    def set_name(jid: str, name: str):
        idx = load_index()
        if jid in idx:
            idx[jid]["name"] = name
        else:
            idx[jid] = {"name": name, "created_at": int(time.time())}
        save_index(idx)

    try:
        send_progress("loading", 2)
        worker_log.info("Carregando engine...")
        engine = ChatterboxPTBR()
        engine.load()

        send_progress("preparing", 6)

        # Recria request object do dict
        text = req_dict["text"]
        name = req_dict.get("name")
        voice = req_dict.get("voice")
        segments = req_dict.get("segments")
        exaggeration = req_dict.get("exaggeration", DEFAULT_EXAGGERATION)
        cfg_weight = req_dict.get("cfg_weight", DEFAULT_CFG_WEIGHT)
        temperature = req_dict.get("temperature", DEFAULT_TEMPERATURE)
        seed = req_dict.get("seed")

        has_segments = bool(segments and len(segments) > 0)

        if has_segments:
            all_frases = []
            segment_info = []
            for seg in segments:
                texto = text_normalize.normalize(seg["text"])
                texto = pronunciation.apply(texto)
                frases = split.split_sentences(texto, MAX_CHARS_PER_SENTENCE)
                for f in frases:
                    segment_info.append((len(all_frases), seg.get("voice"), seg["text"]))
                    all_frases.append(f)
            frases = all_frases
            if not frases:
                raise ValueError("Texto vazio apos normalizacao")
            send_progress("generating", 8, sentences_total=len(frases))
            worker_log.info(f"Iniciando geração multi-voz: {len(frases)} frases, {len(segments)} segmentos")
        else:
            texto = text_normalize.normalize(text)
            texto = pronunciation.apply(texto)
            frases = split.split_sentences(texto, MAX_CHARS_PER_SENTENCE)
            if not frases:
                raise ValueError("Texto vazio apos normalizacao")
            segment_info = [(i, voice, text) for i in range(len(frases))]
            send_progress("generating", 8, sentences_total=len(frases))
            worker_log.info(f"Iniciando geração single-voz: {len(frases)} frases")

        tmp_dir = OUTPUT_DIR / f"_job_{jid}"
        tmp_dir.mkdir(parents=True, exist_ok=True)

        wavs = []
        n = len(frases)

        for i, frase in enumerate(frases):
            # Verifica cancelamento via arquivo flag (já que não temos acesso ao jobs dict)
            cancel_flag = OUTPUT_DIR / f"_job_{jid}" / ".cancel"
            if cancel_flag.exists():
                raise RuntimeError("Cancelado pela usuaria")

            pct = 8 + int(80 * (i + 1) / n)
            send_progress("generating", pct, current_sentence=frase, sentences_done=i)

            seg_voice = segment_info[i][1] if i < len(segment_info) else voice
            ref = VOICES_DIR / seg_voice if seg_voice else DEFAULT_REF_AUDIO
            if not ref.exists():
                raise FileNotFoundError(f"Voz nao encontrada: {ref.name}")

            p = tmp_dir / f"frase_{i:03d}.wav"
            engine.generate(
                frase,
                ref_audio=ref,
                output_path=p,
                language=DEFAULT_LANGUAGE,
                exaggeration=exaggeration,
                cfg_weight=cfg_weight,
                temperature=temperature,
                seed=seed,
            )
            wavs.append(p)

        send_progress("concatenating", 90, sentences_done=n, current_sentence="")
        worker_log.info("Concatenando áudios...")

        final_wav = OUTPUT_DIR / f"{jid}.wav"
        concat_wavs(wavs, final_wav, pause_ms=PAUSE_BETWEEN_SENTENCES_MS)

        send_progress("converting", 96)
        final_mp3 = wav_to_mp3(final_wav)

        for p in wavs:
            p.unlink(missing_ok=True)
        tmp_dir.rmdir()

        info = sf.info(str(final_wav))
        dur = info.frames / info.samplerate

        nome = (name or "").strip() or jid[:8]
        set_name(jid, nome)

        # Salva metadados no index
        idx = load_index()
        if jid not in idx:
            idx[jid] = {}
        idx[jid].update({
            "text": text,
            "voice": voice,
            "segments": [{"text": s["text"], "voice": s.get("voice")} for s in (segments or [])] if has_segments else None,
            "exaggeration": exaggeration,
            "cfg_weight": cfg_weight,
            "temperature": temperature,
            "name": nome,
            "type": "audio",
        })
        save_index(idx)

        result = {
            "id": jid,
            "name": nome,
            "wav_url": f"/outputs/{final_wav.name}",
            "mp3_url": f"/outputs/{final_mp3.name}",
            "sentences": frases,
            "duration_s": round(dur, 2),
        }

        send_progress("done", 100, result=result)
        worker_log.info(f"Geração concluída: {dur:.2f}s, {nome}")

    except Exception as e:
        is_cancel = "Cancelado" in str(e)
        error_str = str(e)
        # Detecta erros de memória para sinalizar ao processo pai
        error_lower = error_str.lower()
        is_oom = any(keyword in error_lower for keyword in [
            "out of memory", "oom", "memoryerror", "cuda out of memory",
            "alloc", "cannot allocate", "bad alloc", "std::bad_alloc",
            "memory allocation failed", "not enough memory"
        ]) or "memoryerror" in type(e).__name__.lower()

        # Adiciona marcador OOM no erro para o processo pai detectar
        if is_oom:
            error_str = f"[OOM] {error_str}"

        send_progress("cancelled" if is_cancel else "error", 0, error=None if is_cancel else error_str)
        if is_cancel:
            worker_log.info("Geração cancelada")
        else:
            worker_log.error(f"Erro na geração: {e}")
        # Limpeza em caso de erro
        try:
            tmp_dir = OUTPUT_DIR / f"_job_{jid}"
            if tmp_dir.exists():
                for p in tmp_dir.iterdir():
                    p.unlink(missing_ok=True)
                tmp_dir.rmdir()
        except Exception:
            pass


import time
# ==================== modelos ====================

class VoiceSegment(BaseModel):
    """Segmento de texto com voz específica."""
    text: StrMax5000
    voice: Optional[StrMax40] = None


class GenerateRequest(BaseModel):
    text: StrMax5000
    name: Optional[StrMax60] = None
    voice: Optional[StrMax40] = None  # voz padrão (compatibilidade)
    segments: Optional[List[VoiceSegment]] = None  # múltiplas vozes (nova API)
    exaggeration: float = DEFAULT_EXAGGERATION
    cfg_weight: float = DEFAULT_CFG_WEIGHT
    temperature: float = DEFAULT_TEMPERATURE
    seed: Optional[int] = None

    @property
    def has_segments(self) -> bool:
        return bool(self.segments and len(self.segments) > 0)


class GenerateResponse(BaseModel):
    job_id: str


class RenameRequest(BaseModel):
    name: StrMax60


# ==================== lifespan ====================

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: warmup do engine em background
    def _warmup():
        try:
            _ensure_engine_loaded()
        except Exception:
            pass
    threading.Thread(target=_warmup, daemon=True).start()
    yield
    # Shutdown: nada especial por enquanto


app = FastAPI(title="Nickia", version="0.4.0", lifespan=lifespan)

_static_dir = WEB_DIR / "static"
if _static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(_static_dir)), name="static")


# ==================== health / vozes ====================

@app.get("/health")
def health():
    # Health check com dependências
    import shutil
    from pathlib import Path

    checks = {
        "engine_loaded": _engine_loaded,
        "ffmpeg": shutil.which("ffmpeg") is not None,
        "disk_free_mb": round(shutil.disk_usage(OUTPUT_DIR).free / (1024 * 1024)),
        "output_dir_writable": OUTPUT_DIR.exists() and os.access(OUTPUT_DIR, os.W_OK),
        "workers": _worker_manager.get_status(),
    }
    # Considera OK se o diretório de saída está gravável (engine carrega lazy)
    critical_ok = checks["output_dir_writable"]
    return {"status": "ok" if critical_ok else "degraded", "checks": checks}


@app.get("/voices")
def list_voices():
    return {"voices": sorted(p.name for p in VOICES_DIR.glob("*.wav"))}


# ==================== gerar audio ====================

def _run_job(jid: str, req: GenerateRequest):
    """
    Executa job de geração com retry automático em caso de OOM.
    Se falhar por falta de memória, reduz workers e tenta novamente (até min_workers).
    """
    max_retries = _worker_manager.max_workers - _worker_manager.min_workers + 1
    attempt = 0

    while attempt < max_retries:
        attempt += 1
        acquired = _worker_manager.acquire(timeout=300)  # 5 min timeout
        if not acquired:
            jobs.update(jid, status="error", error="Timeout aguardando slot de geração", finished_at=time.time())
            log.warning("gen_semaphore_timeout", extra={"jid": jid, "attempt": attempt})
            return

        try:
            jobs.update(jid, status="loading", progress=2, attempt=attempt)
            _ensure_engine_loaded()
            jobs.update(jid, status="preparing", progress=6, attempt=attempt)

            # Suporte a múltiplas vozes via segments ou texto único com voice padrão
            if req.has_segments:
                # Nova API: lista de segmentos {text, voice}
                all_frases = []
                segment_info = []  # (frase_idx, voice, text_original)
                for seg in req.segments:
                    texto = text_normalize.normalize(seg.text)
                    texto = pronunciation.apply(texto)
                    frases = split.split_sentences(texto, MAX_CHARS_PER_SENTENCE)
                    for f in frases:
                        segment_info.append((len(all_frases), seg.voice, seg.text))
                        all_frases.append(f)
                frases = all_frases
                if not frases:
                    raise ValueError("Texto vazio apos normalizacao")
                jobs.update(jid, sentences_total=len(frases))
                log.info("generation_start", extra={"jid": jid, "sentences": len(frases), "segments": len(req.segments), "mode": "multi-voice", "attempt": attempt})
            else:
                # API legada: texto único + voice padrão
                texto = text_normalize.normalize(req.text)
                texto = pronunciation.apply(texto)
                frases = split.split_sentences(texto, MAX_CHARS_PER_SENTENCE)
                if not frases:
                    raise ValueError("Texto vazio apos normalizacao")
                jobs.update(jid, sentences_total=len(frases))
                segment_info = [(i, req.voice, req.text) for i in range(len(frases))]
                log.info("generation_start", extra={"jid": jid, "sentences": len(frases), "voice": req.voice, "mode": "single-voice", "attempt": attempt})

            tmp_dir = OUTPUT_DIR / f"_job_{jid}"
            tmp_dir.mkdir(parents=True, exist_ok=True)

            wavs = []
            n = len(frases)

            for i, frase in enumerate(frases):
                if _should_cancel(jid):
                    raise RuntimeError("Cancelado pela usuaria")

                # Progresso real: 8% (prep) + 80% * (i+1)/n
                pct = 8 + int(80 * (i + 1) / n)

                jobs.update(
                    jid,
                    status="generating",
                    current_sentence=frase,
                    sentences_done=i,
                    progress=pct,
                    attempt=attempt,
                )

                # Determina a voz para esta frase
                seg_voice = segment_info[i][1] if i < len(segment_info) else req.voice
                ref = VOICES_DIR / seg_voice if seg_voice else DEFAULT_REF_AUDIO
                if not ref.exists():
                    raise FileNotFoundError(f"Voz nao encontrada: {ref.name}")

                p = tmp_dir / f"frase_{i:03d}.wav"
                _engine.generate(
                    frase,
                    ref_audio=ref,
                    output_path=p,
                    language=DEFAULT_LANGUAGE,
                    exaggeration=req.exaggeration,
                    cfg_weight=req.cfg_weight,
                    temperature=req.temperature,
                    seed=req.seed,
                )
                wavs.append(p)

                # Otimização de memória: garbage collection entre frases
                import gc
                gc.collect()
                try:
                    import torch
                    if torch.cuda.is_available():
                        torch.cuda.empty_cache()
                except Exception:
                    pass

            log.info("generation_sentences_done", extra={"jid": jid, "sentences": n, "attempt": attempt})

            jobs.update(
                jid,
                sentences_done=n,
                status="concatenating",
                progress=90,
                current_sentence="",
                attempt=attempt,
            )

            final_wav = OUTPUT_DIR / f"{jid}.wav"
            concat_wavs(wavs, final_wav, pause_ms=PAUSE_BETWEEN_SENTENCES_MS)

            jobs.update(jid, status="converting", progress=96, attempt=attempt)
            final_mp3 = wav_to_mp3(final_wav)

            for p in wavs:
                p.unlink(missing_ok=True)
            tmp_dir.rmdir()

            import soundfile as sf
            info = sf.info(str(final_wav))
            dur = info.frames / info.samplerate

            nome = (req.name or "").strip() or jid[:8]
            _set_name(jid, nome)

            with _index_lock:
                idx = _load_index()
                if jid not in idx:
                    idx[jid] = {}
                idx[jid].update({
                    "text": req.text,
                    "voice": req.voice,
                    "segments": [{"text": s.text, "voice": s.voice} for s in (req.segments or [])] if req.has_segments else None,
                    "exaggeration": req.exaggeration,
                    "cfg_weight": req.cfg_weight,
                    "temperature": req.temperature,
                    "name": nome,
                    "type": "audio",
                })
                _save_index(idx)

            jobs.update(
                jid,
                status="done",
                progress=100,
                finished_at=time.time(),
                result={
                    "id": jid,
                    "name": nome,
                    "wav_url": f"/outputs/{final_wav.name}",
                    "mp3_url": f"/outputs/{final_mp3.name}",
                    "sentences": frases,
                    "duration_s": round(dur, 2),
                },
            )
            jobs.cleanup_old()
            log.info("generation_done", extra={"jid": jid, "duration_s": round(dur, 2), "name": nome, "attempt": attempt})
            return  # Sucesso - sai do loop de retry

        except Exception as e:
            is_cancel = "Cancelado" in str(e)
            error_msg = str(e)

            # Verifica se deve tentar fallback por OOM
            should_retry = False
            if not is_cancel:
                should_retry = _worker_manager.handle_worker_error(e, jid)

            if should_retry and attempt < max_retries:
                # Limpa estado do job para nova tentativa
                jobs.update(jid, status="queued", progress=0, error=None, attempt=attempt + 1)
                log.warning("generation_retry_after_oom", extra={"jid": jid, "attempt": attempt, "next_attempt": attempt + 1})
                _worker_manager.release()
                # Pequena pausa antes de retry para dar tempo de liberar memória
                time.sleep(1.0)
                continue

            # Não há mais retry ou não é erro de OOM
            jobs.update(
                jid,
                status="cancelled" if is_cancel else "error",
                error=None if is_cancel else error_msg,
                finished_at=time.time(),
            )
            if is_cancel:
                log.info("generation_cancelled", extra={"jid": jid, "attempt": attempt})
            else:
                log.error("generation_error", extra={"jid": jid, "error": error_msg, "attempt": attempt})
            break
        finally:
            # Só libera se não vai tentar novamente
            if not (attempt < max_retries and 'should_retry' in locals() and should_retry):
                _worker_manager.release()

    # Se saiu do loop sem sucesso e sem erro final (edge case)
    if jobs.get(jid) and jobs.get(jid).get("status") not in ("done", "error", "cancelled"):
        jobs.update(jid, status="error", error="Falha apos todas as tentativas", finished_at=time.time())
        log.error("generation_exhausted_retries", extra={"jid": jid, "attempts": attempt})


def _progress_monitor(jid: str, progress_queue: mp.Queue):
    """Thread monitora a queue de progresso e atualiza o job no processo pai."""
    while True:
        try:
            msg = progress_queue.get(timeout=1.0)
            if msg.get("jid") != jid:
                continue

            status = msg.get("status")
            progress = msg.get("progress", 0)

            if status in ("done", "error", "cancelled"):
                # Finalização
                if status == "done":
                    jobs.update(
                        jid,
                        status="done",
                        progress=100,
                        finished_at=time.time(),
                        result=msg.get("result"),
                    )
                    jobs.cleanup_old()
                    log.info("generation_done", extra={"jid": jid, "name": msg.get("result", {}).get("name")})
                elif status == "cancelled":
                    jobs.update(jid, status="cancelled", finished_at=time.time())
                    log.info("generation_cancelled", extra={"jid": jid})
                else:
                    jobs.update(jid, status="error", error=msg.get("error"), finished_at=time.time())
                    log.error("generation_error", extra={"jid": jid, "error": msg.get("error")})

                # Libera semáforo e limpa queue
                _worker_manager.release()
                with _progress_queues_lock:
                    _progress_queues.pop(jid, None)
                break

            # Atualização de progresso intermediário
            update_data = {"status": status, "progress": progress}
            if "current_sentence" in msg:
                update_data["current_sentence"] = msg["current_sentence"]
            if "sentences_done" in msg:
                update_data["sentences_done"] = msg["sentences_done"]
            if "sentences_total" in msg:
                update_data["sentences_total"] = msg["sentences_total"]
            jobs.update(jid, **update_data)

        except Exception:
            # Timeout ou queue vazia - verifica se processo ainda vive
            proc = jobs.get_process(jid)
            if proc and not proc.is_alive():
                # Processo morreu sem mandar resultado final
                jobs.update(jid, status="error", error="Processo finalizado inesperadamente", finished_at=time.time())
                _worker_manager.release()
                with _progress_queues_lock:
                    _progress_queues.pop(jid, None)
                log.error("generation_error", extra={"jid": jid, "error": "Processo finalizado inesperadamente"})
                break


@app.post("/generate", response_model=GenerateResponse)
def generate(req: GenerateRequest):
    # Valida voz padrão
    if req.voice and not _SAFE_ID.fullmatch(req.voice):
        raise HTTPException(400, "Nome de voz invalido")
    # Valida vozes nos segments
    if req.has_segments:
        for seg in req.segments:
            if seg.voice and not _SAFE_ID.fullmatch(seg.voice):
                raise HTTPException(400, f"Nome de voz invalido no segmento: {seg.voice}")

    jid = jobs.new_job()

    # Cria queue para comunicação com o processo filho
    progress_queue = mp.Queue()
    with _progress_queues_lock:
        _progress_queues[jid] = progress_queue

    # Converte request para dict (serializável para multiprocessing)
    req_dict = {
        "text": req.text,
        "name": req.name,
        "voice": req.voice,
        "segments": [{"text": s.text, "voice": s.voice} for s in req.segments] if req.has_segments else None,
        "exaggeration": req.exaggeration,
        "cfg_weight": req.cfg_weight,
        "temperature": req.temperature,
        "seed": req.seed,
    }

    # Inicia job em thread separada (o worker manager cuida do semáforo e retry)
    def _start_job():
        try:
            _run_job(jid, req)
        except Exception as e:
            log.error("generation_thread_error", extra={"jid": jid, "error": str(e)})
            jobs.update(jid, status="error", error=str(e), finished_at=time.time())
        finally:
            with _progress_queues_lock:
                _progress_queues.pop(jid, None)

    threading.Thread(target=_start_job, daemon=True).start()

    return GenerateResponse(job_id=jid)


@app.get("/jobs/{jid}")
def job_status(jid: str):
    j = jobs.get(jid)
    if not j:
        raise HTTPException(404, "Job nao encontrado")
    return j


@app.post("/jobs/{jid}/cancel")
def cancel_job(jid: str):
    j = jobs.get(jid)
    if not j:
        raise HTTPException(404, "Job nao encontrado")
    if j["status"] in ("done", "error", "cancelled"):
        return {"ok": False, "reason": "job ja finalizado"}
    jobs.update(jid, cancel_requested=True)

    # Cancelamento real: sinaliza via flag file (checagem cooperativo entre frases)
    # e faz terminate() no processo filho (interrompe imediatamente, inclusive
    # no meio de engine.generate()).
    try:
        tmp_dir = OUTPUT_DIR / f"_job_{jid}"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        (tmp_dir / ".cancel").write_text("1", encoding="utf-8")
    except Exception:
        pass

    proc = jobs.pop_process(jid)
    if proc is not None:
        if proc.is_alive():
            proc.terminate()
            proc.join(timeout=5)
            if proc.is_alive():
                proc.kill()
        log.info("generation_terminate_sent", extra={"jid": jid, "pid": proc.pid})
        # O _progress_monitor detecta o processo morto, marca cancelled/error,
        # libera o semaforo e limpa a queue. Se ele ja estiver em loop de get
        # com timeout, a detecao ocorre em ate 1s.
        # Forca estado cancelado aqui para resposta imediata ao cliente quando
        # o monitor ainda nao processou (monitor nao sobrescreve se ja final).
        cur = jobs.get(jid)
        if cur and cur.get("status") not in ("done", "error", "cancelled"):
            jobs.update(jid, status="cancelled", finished_at=time.time())
    return {"ok": True}


# ==================== outputs ====================

@app.get("/outputs")
def list_outputs(limit: int = 30):
    idx = _load_index()
    arquivos = sorted(
        OUTPUT_DIR.glob("*.wav"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[:limit]
    itens = []
    for p in arquivos:
        mp3 = p.with_suffix(".mp3")
        if not mp3.exists():
            continue
        meta = idx.get(p.stem, {})
        itens.append({
            "id": p.stem,
            "name": meta.get("name", p.stem[:8]),
            "wav": f"/outputs/{p.name}",
            "mp3": f"/outputs/{mp3.name}",
            "size_kb": round(p.stat().st_size / 1024),
            "mtime": int(p.stat().st_mtime),
            "type": meta.get("type", "audio"),
        })
    return {"outputs": itens}


@app.patch("/outputs/{jid}")
def rename_output(jid: str, req: RenameRequest):
    if not _SAFE_ID.fullmatch(jid):
        raise HTTPException(400, "ID invalido")
    if not (OUTPUT_DIR / f"{jid}.wav").exists() and not (OUTPUT_DIR / f"{jid}.mp4").exists():
        raise HTTPException(404, "Arquivo nao encontrado")
    nome = req.name.strip()
    _set_name(jid, nome)
    return {"ok": True, "id": jid, "name": nome}


@app.delete("/outputs/{job_id}")
def delete_output(job_id: str):
    if not _SAFE_ID.fullmatch(job_id):
        raise HTTPException(400, "ID invalido")
    removidos = []
    for ext in (".wav", ".mp3", ".mp4"):
        p = OUTPUT_DIR / f"{job_id}{ext}"
        if p.exists():
            p.unlink()
            removidos.append(p.name)
    return {"ok": True, "removed": removidos}


@app.get("/outputs/{filename}")
def get_output(filename: str):
    base = OUTPUT_DIR.resolve()
    p = (OUTPUT_DIR / filename).resolve()
    # Python 3.9+: is_relative_to impede path traversal mesmo com symlinks
    try:
        p.relative_to(base)
    except ValueError:
        raise HTTPException(403, "Caminho invalido")
    if not p.exists():
        raise HTTPException(404, "Arquivo nao encontrado")
    return FileResponse(str(p))


# ==================== upload de voz ====================

@app.post("/voices/upload")
async def upload_voice(
    name: str = Form(..., min_length=1, max_length=40),
    file: UploadFile = File(...),
):
    slug = _slugify(name)
    tmp_dir = Path(tempfile.mkdtemp(prefix="nickia_upload_"))
    tmp_in = tmp_dir / (file.filename or "entrada")
    try:
        with tmp_in.open("wb") as f:
            shutil.copyfileobj(file.file, f)

        destino = VOICES_DIR / f"{slug}.wav"
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise HTTPException(500, "FFmpeg nao encontrado no PATH do servidor")

        cmd = [
            ffmpeg, "-y",
            "-i", str(tmp_in),
            "-ar", "16000", "-ac", "1",
            "-c:a", "pcm_s16le",
            str(destino),
        ]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            raise HTTPException(400, f"FFmpeg falhou: {r.stderr[-500:]}")

        return {
            "ok": True,
            "voice": destino.name,
            "size_kb": round(destino.stat().st_size / 1024),
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


# ==================== video ====================

def _run_video_job(jid, video_path, audio_path, mode, original_volume, tmp_dir,
                   trim_start=0.0, trim_end=-1.0,
                   video_trim_start=0.0, video_trim_end=-1.0):
    # Adquire semáforo de vídeo
    acquired = _video_semaphore.acquire(timeout=600)  # 10 min timeout
    if not acquired:
        jobs.update(jid, status="error", error="Timeout aguardando slot de vídeo", finished_at=time.time())
        log.warning("video_semaphore_timeout", extra={"jid": jid})
        return

    try:
        jobs.update(jid, status="preparing", progress=10)
        output_path = OUTPUT_DIR / f"{jid}.mp4"
        jobs.update(jid, status="generating", progress=30)

        log.info("video_compose_start", extra={"jid": jid, "mode": mode})

        video_compose(
            video_path, audio_path, output_path,
            mode=mode, original_volume=original_volume,
            trim_start=trim_start, trim_end=trim_end,
            video_trim_start=video_trim_start, video_trim_end=video_trim_end,
        )

        size_mb = round(output_path.stat().st_size / (1024 * 1024), 1)

        with _index_lock:
            idx = _load_index()
            if jid not in idx:
                idx[jid] = {}
            idx[jid].update({
                "video_url": f"/outputs/{output_path.name}",
                "size_mb": size_mb,
                "mode": mode,
                "original_volume": original_volume,
                "trim_start": trim_start,
                "trim_end": trim_end,
                "video_trim_start": video_trim_start,
                "video_trim_end": video_trim_end,
                "name": f"video_{jid[:8]}",
                "type": "video",
            })
            _save_index(idx)

        jobs.update(
            jid,
            status="done",
            progress=100,
            finished_at=time.time(),
            result={
                "id": jid,
                "video_url": f"/outputs/{output_path.name}",
                "size_mb": size_mb,
            },
        )
        jobs.cleanup_old()
        log.info("video_compose_done", extra={"jid": jid, "size_mb": size_mb})
    except Exception as e:
        jobs.update(jid, status="error", error=str(e), finished_at=time.time())
        log.error("video_compose_error", extra={"jid": jid, "error": str(e)})
    finally:
        try:
            if tmp_dir.exists():
                for p in tmp_dir.iterdir():
                    p.unlink(missing_ok=True)
                tmp_dir.rmdir()
        except Exception:
            pass
        _video_semaphore.release()


@app.post("/video/compose")
async def video_compose_endpoint(
    video: UploadFile = File(...),
    audio: str = Form(...),
    mode: str = Form("auto"),
    original_volume: float = Form(0.0),
    trim_start: float = Form(0.0),
    trim_end: float = Form(-1.0),
    video_trim_start: float = Form(0.0),
    video_trim_end: float = Form(-1.0),
):
    if mode not in _VALID_VIDEO_MODES:
        raise HTTPException(400, f"Modo invalido: {mode}")
    if not (0.0 <= original_volume <= 1.0):
        raise HTTPException(400, "original_volume deve estar entre 0 e 1")
    if trim_start < 0:
        raise HTTPException(400, "trim_start nao pode ser negativo")
    if trim_end > 0 and trim_end <= trim_start:
        raise HTTPException(400, "trim_end deve ser maior que trim_start")
    if "/" in audio or "\\" in audio or ".." in audio:
        raise HTTPException(400, "Nome de audio invalido")

    audio_path = OUTPUT_DIR / audio
    if not audio_path.exists() or audio_path.suffix.lower() not in (".wav", ".mp3"):
        raise HTTPException(400, f"Audio nao encontrado: {audio}")

    tmp_dir = Path(tempfile.mkdtemp(prefix="nickia_video_"))
    ext = Path(video.filename or "video.mp4").suffix or ".mp4"
    video_path = tmp_dir / f"input{ext}"
    with video_path.open("wb") as f:
        shutil.copyfileobj(video.file, f)

    jid = jobs.new_job()
    threading.Thread(
        target=_run_video_job,
        args=(jid, video_path, audio_path, mode, original_volume, tmp_dir,
              trim_start, trim_end, video_trim_start, video_trim_end),
        daemon=True,
    ).start()
    return {"job_id": jid}


# ==================== waveform ====================

@app.get("/waveform/{jid}")
def waveform(jid: str):
    if not _SAFE_ID.fullmatch(jid):
        raise HTTPException(400, "ID invalido")
    wav_path = OUTPUT_DIR / f"{jid}.wav"
    if not wav_path.exists():
        raise HTTPException(404, "Audio nao encontrado")

    import soundfile as sf
    data, sr = sf.read(str(wav_path), dtype="float32", always_2d=False)
    if data.ndim > 1:
        data = data.mean(axis=1)

    duration = len(data) / sr if sr else 0.0
    n_bars = 1500
    if len(data) == 0:
        return {"samples": [], "duration": 0.0, "sample_rate": sr}

    bucket = max(1, len(data) // n_bars)
    n_actual = len(data) // bucket
    trimmed = data[:n_actual * bucket].reshape(n_actual, bucket)
    peaks = np.abs(trimmed).max(axis=1)

    # Normalização por percentil 99 (robusto a picos isolados)
    if peaks.size > 0:
        p99 = float(np.percentile(peaks, 99))
        if p99 > 1e-6:
            peaks = np.clip(peaks / p99, 0.0, 1.0)

    return {
        "samples": [round(float(x), 4) for x in peaks],
        "duration": round(duration, 3),
        "sample_rate": sr,
    }


# ==================== paginas ====================

@app.get("/", response_class=HTMLResponse)
def index():
    html_path = WEB_DIR / "index.html"
    if not html_path.exists():
        return HTMLResponse("<h1>Nickia</h1><p>web/index.html ainda nao criado.</p>")
    return HTMLResponse(html_path.read_text(encoding="utf-8-sig"))


@app.get("/manifest.json")
def manifest():
    from fastapi.responses import FileResponse
    return FileResponse(WEB_DIR / "manifest.json", media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker():
    from fastapi.responses import FileResponse
    return FileResponse(WEB_DIR / "sw.js", media_type="application/javascript")


# ============ Dicionario de pronuncia (B) ============

class PronRule(BaseModel):
    key: str = Field(..., min_length=1, max_length=60)
    value: str = Field(..., min_length=1, max_length=60)


class PronRules(BaseModel):
    rules: List[PronRule]


@app.get("/pronunciation")
def get_pronunciation():
    return {"rules": pronunciation.load_rules()}


@app.put("/pronunciation")
def put_pronunciation(body: PronRules):
    rules = {}
    for r in body.rules:
        k = r.key.strip().lower()
        v = r.value.strip()
        if k and v:
            rules[k] = v
    pronunciation.save_rules(rules)
    return {"ok": True, "count": len(rules)}