"""OpenRouter for this repo: get a key (PKCE, no callback), check credits, send one chat request.

    python scripts/openrouter.py start            # prints the sign-in link
    python scripts/openrouter.py finish <code>    # saves the key to .env (never printed)
    python scripts/openrouter.py credits          # balance, or this key's remaining limit
    python scripts/openrouter.py ask [model]      # one short reply (default openrouter/free)

Standard library only. The key comes from OPENROUTER_API_KEY, else the key file, and is never printed.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKCE_FILE = ROOT / ".openrouter-pkce"
API = "https://openrouter.ai/api/v1"
KEY_NAME = "OPENROUTER_API_KEY"


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)


def append_line(path: Path, line: str) -> None:
    text = path.read_text() if path.exists() else ""
    if line in text.splitlines():
        return
    path.write_text(text + ("" if text == "" or text.endswith("\n") else "\n") + line + "\n")


def ensure_ignored(name: str) -> None:
    if git("check-ignore", "-q", name).returncode != 0:
        append_line(ROOT / ".gitignore", name)


def write_private(path: Path, text: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write(text)
    os.chmod(path, 0o600)  # O_CREAT's mode is ignored when the file already exists


def challenge_for(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def key_file_name() -> str:
    # A tracked .env would put the key in git, so fall back to .env.local.
    return ".env.local" if git("ls-files", ".env").stdout.strip() else ".env"


def start() -> None:
    verifier = secrets.token_urlsafe(32)
    ensure_ignored(PKCE_FILE.name)
    write_private(PKCE_FILE, verifier)
    query = urllib.parse.urlencode({
        "code_challenge": challenge_for(verifier),
        "code_challenge_method": "S256",
        "key_label": ROOT.name,
        "limit": "10",
        "expiration": "30-days",
    })
    print(f"https://openrouter.ai/auth?{query}")


def finish(code: str) -> None:
    if not PKCE_FILE.exists():
        sys.exit("No saved verifier: run `start` first.")
    name = key_file_name()
    if git("ls-files", name).stdout.strip():
        sys.exit(f"{name} is tracked by git; untrack it before saving a key there.")
    ensure_ignored(name)
    if (ROOT / "Dockerfile").exists():
        append_line(ROOT / ".dockerignore", name)

    body = json.dumps({"code": code.strip(), "code_verifier": PKCE_FILE.read_text().strip(),
                       "code_challenge_method": "S256"}).encode()
    request = urllib.request.Request(f"{API}/auth/keys", data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            key = json.load(response)["key"]
    except urllib.error.HTTPError as error:
        if error.code in (400, 403):
            sys.exit("The code was invalid, expired or already used. Run `start` again for a new link.")
        sys.exit(f"Key exchange failed: HTTP {error.code}")

    path = ROOT / name
    lines = path.read_text().splitlines() if path.exists() else []
    kept = [line for line in lines if not line.startswith(f"{KEY_NAME}=")]
    # Replace in place so the file keeps exactly one key line.
    at = next((i for i, line in enumerate(lines) if line.startswith(f"{KEY_NAME}=")), len(kept))
    kept.insert(min(at, len(kept)), f"{KEY_NAME}={key}")
    write_private(path, "\n".join(kept) + "\n")
    PKCE_FILE.unlink()
    print(f"Saved the key to {name}.")


def load_key() -> str:
    if os.environ.get(KEY_NAME):
        return os.environ[KEY_NAME]
    path = ROOT / key_file_name()
    for line in path.read_text().splitlines() if path.exists() else []:
        if line.startswith(f"{KEY_NAME}="):
            return line.split("=", 1)[1].strip().strip("'\"")
    sys.exit(f"No {KEY_NAME}: run `start`, then `finish <code>`.")


def call(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    request = urllib.request.Request(f"{API}{path}", method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": f"Bearer {load_key()}",
                                              "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.load(error)
        except ValueError:
            return error.code, {}


def explain_error(status: int, payload: dict) -> None:
    error = payload.get("error", {})
    metadata = error.get("metadata") or {}
    print(f"HTTP {status}: {error.get('message', '(no message)')}")
    # "Provider returned error" alone says nothing; the provider's own reason is in metadata.
    for field in ("limit_source", "remedy_hint", "provider_name", "raw"):
        if metadata.get(field):
            print(f"  {field}: {metadata[field]}")


def credits() -> None:
    status, payload = call("GET", "/credits")
    if status == 200:
        data = payload["data"]
        print(f"Account balance: ${data['total_credits'] - data['total_usage']:.4f} "
              f"(bought ${data['total_credits']:.2f}, used ${data['total_usage']:.4f})")
        return
    explain_error(status, payload)
    status, payload = call("GET", "/key")
    if status != 200:
        explain_error(status, payload)
        return
    print(f"This key's remaining spend limit (not the account balance): {payload['data'].get('limit_remaining')}")


def ask(model: str) -> None:
    body = {"model": model, "max_tokens": 300,
            "messages": [{"role": "user", "content": "In one short line, say hello."}]}
    print(f"POST /chat/completions model={body['model']} max_tokens={body['max_tokens']}")
    status, payload = call("POST", "/chat/completions", body)
    if status != 200:
        explain_error(status, payload)
        return
    usage = payload.get("usage") or {}
    print(f"served by: {payload.get('model')}")
    print(f"reply: {(payload['choices'][0]['message'].get('content') or '').strip()}")
    print(f"tokens: {usage.get('prompt_tokens')} in, {usage.get('completion_tokens')} out")
    print(f"cost: {usage['cost']}" if "cost" in usage else "cost: not in the response")


if __name__ == "__main__":
    command, *rest = sys.argv[1:] or ["help"]
    if command == "start":
        start()
    elif command == "finish" and rest:
        finish(rest[0])
    elif command == "credits":
        credits()
    elif command == "ask":
        ask(rest[0] if rest else "openrouter/free")
    else:
        sys.exit(__doc__)
