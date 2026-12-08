"""Dicionario de pronuncia para termos estrangeiros/marcas."""
import json
import re
from pathlib import Path

DICT_PATH = Path(__file__).resolve().parent.parent / "data" / "pronunciation.json"

DEFAULT = {
    "leggings": "l\u00e9guins",
    "top": "t\u00f3pi",
    "tops": "t\u00f3pis",
    "outfit": "autifit",
    "new arrivals": "niu arravals",
    "sale": "seil",
    "whatsapp": "uatsap",
    "instagram": "instagran",
    "look": "luque",
    "trend": "trend",
}


# Cache de regex compiladas
_compiled_cache: dict[str, list[tuple[re.Pattern, str]]] = {}


def _compile_rules(rules: dict) -> list[tuple[re.Pattern, str]]:
    """Pr\u00e9-compila regex para todas as regras, ordenadas por chave mais longa primeiro."""
    return [
        (re.compile(rf"\b{re.escape(k)}\b", re.IGNORECASE), v)
        for k, v in sorted(rules.items(), key=lambda kv: len(kv[0]), reverse=True)
    ]


def load_rules() -> dict:
    if DICT_PATH.exists():
        return json.loads(DICT_PATH.read_text(encoding="utf-8-sig"))
    return dict(DEFAULT)


def save_rules(rules: dict) -> None:
    DICT_PATH.parent.mkdir(parents=True, exist_ok=True)
    DICT_PATH.write_text(
        json.dumps(rules, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    # Invalida cache
    _compiled_cache.clear()


def apply(texto: str, rules: dict = None) -> str:
    """Aplica substituicoes case-insensitive, palavra inteira (usa regex pr\u00e9-compiladas)."""
    rules = rules if rules is not None else load_rules()
    cache_key = json.dumps(rules, sort_keys=True)
    if cache_key not in _compiled_cache:
        _compiled_cache[cache_key] = _compile_rules(rules)
    for pattern, valor in _compiled_cache[cache_key]:
        texto = pattern.sub(valor, texto)
    return texto
