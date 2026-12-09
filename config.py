"""Nickia - configuracoes centrais (pydantic-settings + .env)."""
import os
from pathlib import Path
from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Diretorios ---
    BASE_DIR: Path = Path(__file__).resolve().parent
    DATA_DIR: Path = BASE_DIR / "data"
    VOICES_DIR: Path = DATA_DIR / "voices"
    OUTPUT_DIR: Path = DATA_DIR / "output"
    WEB_DIR: Path = BASE_DIR / "web"
    MODELS_DIR: Path = BASE_DIR / "models"

    # --- TTS ---
    DEFAULT_LANGUAGE: str = "pt"
    DEFAULT_EXAGGERATION: float = 0.5
    DEFAULT_CFG_WEIGHT: float = 0.5
    DEFAULT_TEMPERATURE: float = 0.8
    DEFAULT_REPETITION_PENALTY: float = 2.0
    DEFAULT_MIN_P: float = 0.05
    DEFAULT_TOP_P: float = 1.0

    # --- Texto ---
    MAX_CHARS_PER_SENTENCE: int = 250

    # --- Audio ---
    OUTPUT_SAMPLE_RATE: int = 24000
    PAUSE_BETWEEN_SENTENCES_MS: int = 350

    # --- Threads (CPU) ---
    NUM_THREADS: int = int(os.environ.get("NICKIA_THREADS", os.cpu_count() or 4))

    # --- Rate limiting / Workers ---
    # Numero maximo de workers de geracao concorrentes.
    # Se falhar por memoria (OOM), o sistema tenta automaticamente com menos workers.
    MAX_CONCURRENT_GENERATIONS: int = int(os.environ.get("NICKIA_MAX_WORKERS", "1"))
    # Numero minimo de workers para fallback (nao vai abaixo disso)
    MIN_CONCURRENT_GENERATIONS: int = int(os.environ.get("NICKIA_MIN_WORKERS", "1"))
    MAX_CONCURRENT_VIDEO: int = 1

    # --- Server ---
    HOST: str = "0.0.0.0"
    PORT: int = 8000
    DEBUG: bool = False

    # --- Logging ---
    LOG_LEVEL: str = "INFO"
    LOG_JSON: bool = False

    # --- Caminho do audio de referencia padrao ---
    @property
    def DEFAULT_REF_AUDIO(self) -> Path:
        return self.VOICES_DIR / "nickia_ref01_short.wav"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        # Cria diretorios apos inicializacao
        for _d in (self.DATA_DIR, self.VOICES_DIR, self.OUTPUT_DIR, self.WEB_DIR, self.MODELS_DIR):
            _d.mkdir(parents=True, exist_ok=True)

        # Validacao: min <= max
        if self.MIN_CONCURRENT_GENERATIONS > self.MAX_CONCURRENT_GENERATIONS:
            self.MIN_CONCURRENT_GENERATIONS = self.MAX_CONCURRENT_GENERATIONS


settings = Settings()

# --- Aliases de conveniencia (mantidos para compatibilidade) ---
BASE_DIR = settings.BASE_DIR
DATA_DIR = settings.DATA_DIR
VOICES_DIR = settings.VOICES_DIR
OUTPUT_DIR = settings.OUTPUT_DIR
WEB_DIR = settings.WEB_DIR
MODELS_DIR = settings.MODELS_DIR

DEFAULT_LANGUAGE = settings.DEFAULT_LANGUAGE
DEFAULT_EXAGGERATION = settings.DEFAULT_EXAGGERATION
DEFAULT_CFG_WEIGHT = settings.DEFAULT_CFG_WEIGHT
DEFAULT_TEMPERATURE = settings.DEFAULT_TEMPERATURE
DEFAULT_REPETITION_PENALTY = settings.DEFAULT_REPETITION_PENALTY
DEFAULT_MIN_P = settings.DEFAULT_MIN_P
DEFAULT_TOP_P = settings.DEFAULT_TOP_P
MAX_CHARS_PER_SENTENCE = settings.MAX_CHARS_PER_SENTENCE
OUTPUT_SAMPLE_RATE = settings.OUTPUT_SAMPLE_RATE
PAUSE_BETWEEN_SENTENCES_MS = settings.PAUSE_BETWEEN_SENTENCES_MS
NUM_THREADS = settings.NUM_THREADS
DEFAULT_REF_AUDIO = settings.DEFAULT_REF_AUDIO
MAX_CONCURRENT_GENERATIONS = settings.MAX_CONCURRENT_GENERATIONS
MIN_CONCURRENT_GENERATIONS = settings.MIN_CONCURRENT_GENERATIONS
MAX_CONCURRENT_VIDEO = settings.MAX_CONCURRENT_VIDEO
HOST = settings.HOST
PORT = settings.PORT
DEBUG = settings.DEBUG
LOG_LEVEL = settings.LOG_LEVEL
LOG_JSON = settings.LOG_JSON