"""OpenAI Responses API adapter for the tutor's structured replies."""

import json
import os
import re
import httpx

from model_types import ModelReply, TutorError

DEFAULT_MODEL = "gpt-6.2-sol"
RESPONSES_URL = "https://api.openai.com/v1/responses"
QUOTA_MESSAGES = {
    "credit_balance_exhausted": "The OpenAI API organization has no prepaid credits left. Check API Billing.",
    "organization_usage_limit_exceeded": "The OpenAI organization reached its API usage limit. Check its API Limits.",
    "organization_spend_limit_exceeded": "The OpenAI organization reached its API spending limit. Check its spend limits.",
    "project_spend_limit_exceeded": "The OpenAI project reached its API spending limit. Check the project's spend limits.",
    "billing_hard_limit_reached": "The OpenAI account reached its API billing limit. Check API Billing and Limits.",
    "insufficient_quota": "The OpenAI organization is out of API quota. Check API Billing and Limits for this key's organization.",
}


def model_name():
    return os.getenv("OPENAI_MODEL", "").strip() or DEFAULT_MODEL


def api_key():
    return os.getenv("OPENAI_API_KEY", "").strip()


def _post(payload, key):
    return httpx.post(
        RESPONSES_URL, json=payload,
        headers={"Authorization": f"Bearer {key}"},
        timeout=httpx.Timeout(45.0, connect=8.0),
    )


def _raise_api_error(response):
    try:
        error = response.json()["error"]
    except (ValueError, KeyError, TypeError):
        error = None
    if not isinstance(error, dict):
        error = {}
    code = error.get("code")
    error_type = error.get("type")
    code = code if isinstance(code, str) and re.fullmatch(r"[a-z0-9_]{1,80}", code) else None
    error_type = error_type if isinstance(error_type, str) else None
    retry_header = response.headers.get("retry-after", "").strip()
    wait = int(retry_header) if re.fullmatch(r"[0-9]{1,7}", retry_header) else None

    if response.status_code == 401:
        raise TutorError("invalid_api_key", "OpenAI rejected the API key. Update OPENAI_API_KEY in .env and restart.", 503)
    quota_code = code if code in QUOTA_MESSAGES else error_type
    if quota_code in QUOTA_MESSAGES or response.status_code == 402:
        message = QUOTA_MESSAGES.get(quota_code, QUOTA_MESSAGES["insufficient_quota"])
        raise TutorError("openai_quota", message, 503, provider_code=code)
    if response.status_code == 429:
        if code in {"rate_limit_exceeded", "slow_down"} or error_type == "rate_limit_error" or wait is not None:
            if wait and wait > 0:
                unit = "second" if wait == 1 else "seconds"
                instruction = f"Try again in {wait} {unit}."
            else:
                instruction = "Wait a moment and try again. If it persists, check the model's limits for this project."
            raise TutorError("openai_busy", f"OpenAI is temporarily rate limiting requests. {instruction}",
                             429, provider_code=code, retry_after=wait)
        raise TutorError(
            "openai_limit_unknown",
            "OpenAI returned HTTP 429 without a recognized cause. Check API Billing and the model's limits for this project.",
            429, provider_code=code,
        )
    if response.status_code in (403, 404) or code == "model_not_found":
        raise TutorError("model_access", "The OpenAI project could not use this model. Check permissions and OPENAI_MODEL in .env.", 503)
    if response.status_code >= 500:
        raise TutorError("openai_unavailable", "OpenAI is temporarily unavailable. Try again shortly.", 503)
    raise TutorError("openai_request", "OpenAI rejected the model request. Check OPENAI_MODEL in .env and try again.")


def generate(instructions, context, fields, schema_name, *, files=(), budget=3600):
    key = api_key()
    if not key:
        raise TutorError("missing_api_key", "Set OPENAI_API_KEY in the .env file beside app.py, then restart Smart Zajel.", 503)

    model = model_name()
    payload = {
        "model": model,
        "instructions": instructions,
        "input": [{
            "role": "user",
            "content": [
                {"type": "input_text", "text": json.dumps(context, ensure_ascii=False)},
                *files,
            ],
        }],
        "store": False,
        "max_output_tokens": budget,
        "text": {"format": {
            "type": "json_schema",
            "name": schema_name,
            "strict": True,
            "schema": {
                "type": "object",
                "properties": fields,
                "required": list(fields),
                "additionalProperties": False,
            },
        }},
    }
    if model.startswith(("gpt-5", "gpt-6")):
        payload["reasoning"] = {"effort": "low"}
    try:
        response = _post(payload, key)
    except httpx.TimeoutException:
        raise TutorError("openai_timeout", "OpenAI did not finish in time. Try sending your question again.", 504) from None
    except httpx.RequestError:
        raise TutorError("openai_connection", "Could not reach OpenAI. Check this computer's internet connection and retry.", 503) from None

    if not response.is_success:
        _raise_api_error(response)

    try:
        data = response.json()
        if data.get("status") == "incomplete":
            raise TutorError("incomplete_reply", "OpenAI returned an incomplete reply. Try a shorter or more specific question.")
        if data.get("status") != "completed":
            raise TutorError("openai_response", "OpenAI could not complete the reply. Try again.")
        parts = [part for item in data["output"] if item.get("type") == "message" for part in item["content"]]
        if any(part.get("type") == "refusal" for part in parts):
            raise TutorError("model_refusal", "OpenAI declined this request. Try asking a different way.", 422)
        text = "".join(part["text"] for part in parts if part.get("type") == "output_text")
        result = json.loads(text)
        if not isinstance(result, dict) or not fields.keys() <= result.keys():
            raise ValueError("Unexpected response shape")
    except (ValueError, KeyError, TypeError, AttributeError):
        raise TutorError("invalid_model_reply", "OpenAI returned an unreadable reply. Try again.") from None
    return ModelReply(result, data.get("model") or model)
