"""Detect a running tutor before the Windows launcher starts another server."""

import http.client
import json
import os
import socket

from course_config import COURSE_ID


def check_port(port=8000):
    host = "127.0.0.1"
    url = f"http://{host}:{port}"
    try:
        with socket.create_connection((host, port), timeout=0.7):
            pass
    except OSError:
        return 0

    connection = http.client.HTTPConnection(host, port, timeout=2)
    try:
        connection.request("GET", "/api/health")
        response = connection.getresponse()
        health = json.loads(response.read(4096)) if response.status == 200 else None
    except (OSError, http.client.HTTPException, ValueError):
        health = None
    finally:
        connection.close()

    if (
        isinstance(health, dict) and health.get("status") == "ready"
        and health.get("course_id") == COURSE_ID
        and isinstance(health.get("model_configured"), bool)
        and health.get("model") and health.get("provider")
    ):
        print(f"Smart Zajel is already running at {url}")
        try:
            os.startfile(url)
        except OSError:
            print(f"Open {url} in your browser.")
        return 10

    print(f"Port {port} is already in use. Close the app using that port, then run Smart Zajel again.")
    return 11


if __name__ == "__main__":
    raise SystemExit(check_port())
