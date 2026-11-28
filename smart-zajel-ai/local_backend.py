"""Run the course model on the same computer through a managed llama.cpp server."""

import base64
import io
import json
import os
import secrets
import shutil
import socket
import subprocess
import threading
import time
from functools import lru_cache
from pathlib import Path

import httpx

from model_types import ModelReply, TutorError

ROOT = Path(__file__).resolve().parent
MODEL_DIR = ROOT / ".local-model"
MODEL_NAME = "Qwen3-VL-2B-Instruct"
WEIGHTS = "Qwen3VL-2B-Instruct-Q4_K_M.gguf"
PROJECTOR = "mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf"
STARTUP_TIMEOUT = 90
LOCK = threading.Lock()
PDF_LOCK = threading.Lock()
server = None


def executable():
    override = os.getenv("ZAJEL_LLAMA_SERVER", "").strip()
    if override:
        return Path(override)
    filename = "llama-server.exe" if os.name == "nt" else "llama-server"
    bundled = MODEL_DIR / "runtime" / filename
    if bundled.is_file():
        return bundled
    return Path(shutil.which(filename) or bundled)


def configured():
    return all(path.is_file() for path in (executable(), MODEL_DIR / WEIGHTS, MODEL_DIR / PROJECTOR))


def _stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def shutdown():
    global server
    with LOCK:
        if server is not None:
            _stop(server[0])
            server = None


def _start():
    global server
    with LOCK:
        if server is not None and server[0].poll() is None:
            return server[1:]
        server = None
        if not configured():
            raise TutorError("local_setup", "Install the local model with setup_local_model.py and try again.", 503)

        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        endpoint = f"http://127.0.0.1:{port}"
        token = secrets.token_urlsafe(24)
        args = [
            str(executable()), "--host", "127.0.0.1", "--port", str(port), "--api-key", token,
            "--model", str(MODEL_DIR / WEIGHTS), "--mmproj", str(MODEL_DIR / PROJECTOR),
            "--no-mmproj-offload", "--n-gpu-layers", "0", "--ctx-size", "8192",
            "--parallel", "1", "--threads", str(min(4, os.cpu_count() or 1)),
            "--jinja", "--no-webui",
        ]
        env = {key: value for key, value in os.environ.items()
               if key not in {"OPENAI_API_KEY", "GEMINI_API_KEY", "INSTRUCTOR_TOKEN"}}
        try:
            process = subprocess.Popen(
                args, cwd=MODEL_DIR, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except OSError:
            raise TutorError("local_startup", "The CPU model server could not start.", 503) from None

        try:
            deadline = time.monotonic() + STARTUP_TIMEOUT
            with httpx.Client(trust_env=False, timeout=2) as client:
                while time.monotonic() < deadline and process.poll() is None:
                    try:
                        response = client.get(endpoint + "/health", headers={"Authorization": f"Bearer {token}"})
                        if response.is_success:
                            server = (process, endpoint, token)
                            return endpoint, token
                    except httpx.RequestError:
                        pass
                    time.sleep(0.25)
            raise TutorError("local_startup", "The CPU model failed to load. Try restarting Smart Zajel.", 503)
        finally:
            if server is None:
                _stop(process)


@lru_cache(maxsize=6)
def _page_image(pdf_base64):
    import pypdfium2 as pdfium

    with PDF_LOCK, pdfium.PdfDocument(base64.b64decode(pdf_base64, validate=True)) as document:
        page = document[0]
        bitmap = page.render(scale=min(1.5, 900 / max(page.get_size())))
        try:
            with bitmap.to_pil().convert("RGB") as picture, io.BytesIO() as buffer:
                picture.save(buffer, format="JPEG", quality=85)
                encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
        finally:
            bitmap.close()
            page.close()
    return "data:image/jpeg;base64," + encoded


def generate(instructions, context, fields, schema_name, *, files=(), budget=3600):
    endpoint, token = _start()
    if "conversation" in context:
        history = [
            {**turn, "question": turn["question"][:650], "reply": turn["reply"][:1100]}
            for turn in context["conversation"][-3:]
        ]
        context = {**context, "conversation": history}
    if "previous_questions" in context:
        context = {**context, "previous_questions": [item[:650] for item in context["previous_questions"][-3:]]}
    limits = {"course_tutor": 350, "course_review": 80, "homework_tutor": 220, "homework_review": 80}
    if schema_name == "course_tutor":
        fields = {
            **fields,
            "answer": {**fields["answer"], "maxLength": 650},
            "source_ids": {**fields["source_ids"], "maxItems": len(context["lecture_passages"])},
        }
    parts = [{"type": "text", "text": json.dumps(context, ensure_ascii=False)}]
    for file in files:
        parts.append({"type": "text", "text": f"Attached page source ID: {file['filename'].removesuffix('.pdf')}"})
        encoded_pdf = file["file_data"].split(",", 1)[1]
        parts.append({"type": "image_url", "image_url": {"url": _page_image(encoded_pdf)}})
    payload = {
        "model": MODEL_NAME,
        "messages": [{"role": "system", "content": instructions}, {"role": "user", "content": parts}],
        "temperature": 0.0,
        "max_tokens": min(budget, limits.get(schema_name, 256)),
        "response_format": {"type": "json_schema", "json_schema": {
            "name": schema_name, "strict": True, "schema": {
                "type": "object", "properties": fields, "required": list(fields), "additionalProperties": False,
            },
        }},
    }
    try:
        with httpx.Client(trust_env=False, timeout=httpx.Timeout(160, connect=4)) as client:
            response = client.post(endpoint + "/v1/chat/completions", json=payload,
                                   headers={"Authorization": f"Bearer {token}"})
    except httpx.TimeoutException:
        raise TutorError("local_timeout", "The CPU model took too long. Try a shorter question.", 504) from None
    except httpx.RequestError:
        raise TutorError("local_connection", "Smart Zajel could not reach the CPU model. Try again.", 503) from None
    if not response.is_success:
        if response.status_code in (400, 413):
            raise TutorError("local_request", "The CPU model could not process this request. Try a shorter question or one PDF page.", 422)
        raise TutorError("local_unavailable", "The CPU model is temporarily unavailable. Try again.", 503)
    try:
        choice = response.json()["choices"][0]
        if choice.get("finish_reason") == "length":
            raise TutorError("incomplete_reply", "The CPU model ran out of room. Try a shorter question.")
        result = json.loads(choice["message"]["content"])
        if not isinstance(result, dict) or result.keys() != fields.keys():
            raise ValueError("Unexpected response shape")
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise TutorError("invalid_model_reply", "The CPU model returned an unreadable reply. Try again.") from None
    return ModelReply(result, MODEL_NAME)
