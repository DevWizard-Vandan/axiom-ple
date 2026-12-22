"""Check only synthetic Gemini AI Studio requests; never read any PLE task data."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


BASE = "https://generativelanguage.googleapis.com/v1beta"
MODELS = ("gemini-4-hydrogen", "gemini-helium")
STATUS_NAMES = {"UNAVAILABLE", "RESOURCE_EXHAUSTED", "PERMISSION_DENIED", "UNAUTHENTICATED", "NOT_FOUND", "INVALID_ARGUMENT", "INTERNAL", "DEADLINE_EXCEEDED", "FAILED_PRECONDITION"}


def explain(code, body):
    """Print safe classifications, never provider messages or echoed headers."""
    if code == 0:
        return "no HTTP response received (network failure or client-side timeout)"
    error = body.get("error", {}) if isinstance(body, dict) else {}
    if not isinstance(error, dict):
        error = {}
    status = error.get("status")
    message = str(error.get("message", "")).lower()
    if code == 503:
        reason = "temporarily unavailable (capacity/overload indicated)" if any(w in message for w in ("overload", "capacity", "high demand")) else "service unavailable; temporary provider or endpoint failure"
    else:
        reason = {400: "invalid request", 401: "authentication rejected", 402: "billing/credit problem", 403: "access denied", 404: "model or API route not found", 429: "quota or rate limit", 500: "provider internal error", 502: "gateway error", 504: "gateway timeout"}.get(code, "unexpected HTTP response")
    return f"HTTP {code}" + (f" {status}" if isinstance(status, str) and status in STATUS_NAMES else "") + f": {reason}"


def request(key, path, *, payload=None, compatible=False):
    headers = {"Accept": "application/json"}
    headers.update({"Authorization": f"Bearer {key}"} if compatible else {"x-goog-api-key": key})
    data = None if payload is None else json.dumps(payload).encode()
    if data is not None:
        headers["Content-Type"] = "application/json"
    try:
        with urlopen(Request(BASE + path, data=data, headers=headers), timeout=90) as response:
            code = response.status
            body = response.read(500_000)
    except HTTPError as exc:
        code = exc.code
        body = exc.read(100_000)
    except (URLError, TimeoutError, OSError) as exc:
        print(f"Network request failed ({type(exc).__name__}); no credential or raw response printed.")
        return 0, {}
    try:
        result = json.loads(body)
        if not isinstance(result, dict):
            result = {}
    except (UnicodeError, ValueError):
        result = {}
    return code, result


def check(key, model, call=request, sleep=time.sleep):
    print(f"\n=== {model} ===", flush=True)
    code, data = call(key, f"/models/{model}")
    if code != 200:
        print("Model metadata:", explain(code, data), flush=True)
        if code in (0, 401, 402, 403, 429):
            return "stop"
    else:
        print("Model metadata: HTTP 200 (model listed; generation may still be quota-limited)", flush=True)
    # Native request is intentionally minimal and has no function tools.
    code, data = call(key, f"/models/{model}:generateContent", payload={
        "contents": [{"parts": [{"text": "Reply with exactly READY."}]}],
        "generationConfig": {"maxOutputTokens": 1024},
    })
    if code != 200:
        print("Native generation:", explain(code, data), flush=True)
        native_ok = False
        if code in (0, 401, 402, 403, 429):
            return "stop"
    else:
        try:
            parts = data["candidates"][0]["content"]["parts"]
            native_ok = any("READY" in p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought"))
        except (KeyError, TypeError, IndexError):
            native_ok = False
        print("Native generation: HTTP 200;", "synthetic marker verified" if native_ok else "marker not verified", flush=True)
    sleep(16)
    code, data = call(key, "/openai/chat/completions", compatible=True, payload={
        "model": model,
        "messages": [{"role": "user", "content": "Reply with exactly READY."}],
        "max_tokens": 1024,
    })
    if code != 200:
        print("OpenAI-compatible generation:", explain(code, data), flush=True)
        return "stop" if code in (0, 401, 402, 403, 429) else "compat-failed"
    try:
        compat_ok = "READY" in (data["choices"][0]["message"]["content"] or "")
    except (KeyError, TypeError, IndexError):
        compat_ok = False
    print("OpenAI-compatible generation: HTTP 200;", "synthetic marker verified" if compat_ok else "marker not verified", flush=True)
    if compat_ok:
        if not native_ok:
            print("Compatible endpoint works even though native generation was not verified.")
        return "pass"
    return "marker-failed"


def main():
    if len(sys.argv) < 3 or any(m not in MODELS for m in sys.argv[2:]):
        raise SystemExit("Use only the documented free-tier model IDs.")
    key = Path(sys.argv[1]).read_text().strip().split("=", 1)[1]
    for i, model in enumerate(sys.argv[2:]):
        if i:
            time.sleep(16)
        result = check(key, model)
        if result == "pass":
            print(f"\nRecommended next probe: {model}. Basic generation works; tool calling remains unverified.")
            return 0
        if result == "stop":
            print("\nStopped on access, quota, billing, or network error. No fallback attempted.")
            return 1
    print("\nNo working free model confirmed. Do not repeatedly retry; try again later or use the credit-capped RunPod experiment.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
