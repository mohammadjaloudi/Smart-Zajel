"""Google Gemini Developer API adapter for the tutor's structured replies."""

import json
import os
import re

import httpx

from model_types import ModelReply, TutorError

DEFAULT_MODEL = "gemini-3.5-flash-lite"
MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"


def model_name():
    return os.getenv("GEMINI_MODEL", "").strip().removeprefix("models/") or DEFAULT_MODEL


def _raise_api_error(response):
    try:
        error = response.json()["error"]
        reasons = {item.get("reason") for item in error.get("details", []) if isinstance(item, dict)}
    except (ValueError, KeyError, TypeError, AttributeError):
        reasons = set()

    status = response.status_code
    if status == 401 or reasons & {"API_KEY_INVALID", "API_KEY_EXPIRED", "API_KEY_SERVICE_BLOCKED", "ACCESS_TOKEN_TYPE_UNSUPPORTED"}:
        raise TutorError("invalid_api_key", "Gemini rejected the API key. Check GEMINI_API_KEY and its restrictions in Google AI Studio.", 503)
    if status == 403:
        raise TutorError("gemini_access", "This Google project does not have permission to use the Gemini API. Check the key and project in Google AI Studio.", 503)
    if status == 404:
        raise TutorError("model_access", "This Google project could not use the configured Gemini model. Check GEMINI_MODEL and model availability in Google AI Studio.", 503)
    if status == 429:
        retry_header = response.headers.get("Retry-After", "").strip()
        wait = int(retry_header) if re.fullmatch(r"[0-9]{1,7}", retry_header) else None
        message = "Gemini reached a rate or quota limit."
        if wait:
            message += f" Try again in {wait} seconds."
        else:
            message += " Check your project's usage and limits in Google AI Studio."
        raise TutorError("gemini_limit", message, 429, retry_after=wait)
    if status >= 500:
        raise TutorError("gemini_unavailable", "Gemini is temporarily unavailable. Try again shortly.", 503)
    raise TutorError("gemini_request", "Gemini rejected the request. Check GEMINI_MODEL in .env and try again.")


def generate(instructions, context, fields, schema_name, key, *, files=(), budget=3600):
    model = model_name()
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", model, re.I):
        raise TutorError("invalid_model", "Set GEMINI_MODEL to a Gemini model ID in .env, then restart Smart Zajel.", 503)

    parts = [{"text": json.dumps(context, ensure_ascii=False)}]
    for file in files:
        media_type, base64_data = file["file_data"].removeprefix("data:").split(";base64,", 1)
        # Gemini's inline PDF parts have no filename. Put the citation ID next to the PDF.
        parts.append({"text": f"Attached PDF source ID: {file['filename'].removesuffix('.pdf')}"})
        parts.append({"inlineData": {"mimeType": media_type, "data": base64_data}})
    payload = {
        "systemInstruction": {"parts": [{"text": instructions}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "maxOutputTokens": budget,
            "responseMimeType": "application/json",
            "responseJsonSchema": {
                "title": schema_name, "type": "object", "properties": fields,
                "required": list(fields), "additionalProperties": False,
            },
        },
    }
    try:
        response = httpx.post(
            f"{MODELS_URL}/{model}:generateContent", json=payload,
            headers={"x-goog-api-key": key}, timeout=httpx.Timeout(45.0, connect=8.0),
        )
    except httpx.TimeoutException:
        raise TutorError("gemini_timeout", "Gemini did not finish in time. Try sending your question again.", 504) from None
    except httpx.RequestError:
        raise TutorError("gemini_connection", "Could not reach Gemini. Check this computer's internet connection and retry.", 503) from None

    if not response.is_success:
        _raise_api_error(response)
    try:
        data = response.json()
        if data.get("promptFeedback", {}).get("blockReason"):
            raise TutorError("model_refusal", "Gemini declined this request. Try asking a different way.", 422)
        candidate = data["candidates"][0]
        finish = candidate.get("finishReason")
        if finish == "MAX_TOKENS":
            raise TutorError("incomplete_reply", "Gemini returned an incomplete reply. Try a shorter or more specific question.")
        if finish in {"SAFETY", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "RECITATION"}:
            raise TutorError("model_refusal", "Gemini declined this request. Try asking a different way.", 422)
        if finish != "STOP":
            raise TutorError("gemini_response", "Gemini could not complete the reply. Try again.")
        text = "".join(
            part["text"] for part in candidate["content"]["parts"]
            if "text" in part and not part.get("thought")
        )
        result = json.loads(text)
        if not isinstance(result, dict) or result.keys() != fields.keys():
            raise ValueError("Unexpected response shape")
    except (ValueError, KeyError, TypeError, AttributeError, IndexError):
        raise TutorError("invalid_model_reply", "Gemini returned an unreadable reply. Try again.") from None
    return ModelReply(result, data.get("modelVersion") or model)
