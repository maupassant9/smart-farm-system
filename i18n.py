"""Small JSON-backed translation layer for the farm control pages.

The selected language is stored in a dedicated, long-lived cookie so it
survives the usual ``session.clear()`` performed on login and logout.
"""
from __future__ import annotations

import json
from pathlib import Path

from flask import has_request_context, request

DEFAULT_LANGUAGE = "zh"
COOKIE_NAME = "farm_lang"
COOKIE_MAX_AGE = 60 * 60 * 24 * 365
LANGUAGE_OPTIONS = (
    ("zh", "中文"),
    ("en", "English"),
    ("pt", "Português"),
    ("fr", "Français"),
)
SUPPORTED_LANGUAGES = tuple(code for code, _ in LANGUAGE_OPTIONS)
LOCALE_CODES = {"zh": "zh-CN", "en": "en", "pt": "pt-BR", "fr": "fr"}

_LOCALE_DIR = Path(__file__).resolve().parent / "locales"
_CACHE: dict[str, dict] = {}


def _load(language: str) -> dict:
    if language not in _CACHE:
        path = _LOCALE_DIR / f"{language}.json"
        with path.open("r", encoding="utf-8") as handle:
            _CACHE[language] = json.load(handle)
    return _CACHE[language]


def get_locale() -> str:
    if not has_request_context():
        return DEFAULT_LANGUAGE
    requested = request.cookies.get(COOKIE_NAME, "")
    return requested if requested in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE


def locale_code() -> str:
    return LOCALE_CODES.get(get_locale(), "zh-CN")


def _lookup(catalog: dict, key: str):
    node = catalog
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node if isinstance(node, str) else None


def t(key: str, **values) -> str:
    text = _lookup(_load(get_locale()), key)
    if text is None:
        text = _lookup(_load(DEFAULT_LANGUAGE), key)
    if text is None:
        return key
    if values:
        try:
            return text.format(**values)
        except (KeyError, IndexError, ValueError):
            return text
    return text


def client_catalog() -> dict:
    catalog = _load(get_locale()).get("client")
    if not isinstance(catalog, dict):
        return {}
    return catalog
