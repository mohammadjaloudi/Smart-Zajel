import os
from pathlib import Path

from dotenv import load_dotenv

import gemini_backend
import local_backend
import openai_backend
from model_types import TutorError

load_dotenv(Path(__file__).with_name(".env"))


def _google_key(key):
    return key.startswith(("AQ.", "AIza"))


def _provider():
    configured = os.getenv("AI_PROVIDER", "").strip().lower()
    if configured:
        if configured not in ("local", "gemini", "openai"):
            raise TutorError("invalid_provider", "Set AI_PROVIDER to local, gemini, or openai in .env, then restart Smart Zajel.", 503)
        return configured
    if os.getenv("GEMINI_API_KEY", "").strip() or _google_key(openai_backend.api_key()):
        return "gemini"
    return "openai"


def _gemini_key():
    key = os.getenv("GEMINI_API_KEY", "").strip()
    legacy_key = openai_backend.api_key()
    return key or (legacy_key if _google_key(legacy_key) else "")


def using_local_model():
    return _provider() == "local"


def settings():
    provider = _provider()
    if provider == "local":
        return "Local CPU", local_backend.MODEL_NAME, local_backend.configured()
    if provider == "gemini":
        return "Gemini", gemini_backend.model_name(), bool(_gemini_key())
    return "OpenAI", openai_backend.model_name(), bool(openai_backend.api_key())


def generate(instructions, context, fields, schema_name, *, files=(), budget=3600):
    provider = _provider()
    if provider == "local":
        return local_backend.generate(instructions, context, fields, schema_name, files=files, budget=budget)
    if provider == "gemini":
        key = _gemini_key()
        if not key:
            raise TutorError("missing_api_key", "Set GEMINI_API_KEY in the .env file beside app.py, then restart Smart Zajel.", 503)
        return gemini_backend.generate(instructions, context, fields, schema_name, key, files=files, budget=budget)
    if _google_key(openai_backend.api_key()):
        raise TutorError("wrong_api_provider", "This key appears to be from Google AI Studio. Set AI_PROVIDER=gemini and put the key in GEMINI_API_KEY in .env, then restart.", 503)
    return openai_backend.generate(instructions, context, fields, schema_name, files=files, budget=budget)


def check_connection():
    reply = generate(
        'Return true in the "ready" field.', {"check": "Smart Zajel"},
        {"ready": {"type": "boolean"}}, "connection_check", budget=512,
    )
    if reply.data["ready"] is not True:
        raise TutorError("connection_check_failed", "The model responded but could not complete the connection check.")
    return reply.model
