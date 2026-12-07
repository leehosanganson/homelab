#!/usr/bin/env python3
"""Sign in with a Claude subscription and wire the Max/Pro grant into LiteLLM.

This is the Claude counterpart of ``litellm-chatgpt-auth.py``. Unlike ChatGPT,
LiteLLM has no built-in "stored Claude subscription token" provider, so this helper
owns the OAuth grant and delivers the current access token to a DB-managed
``anthropic/*`` model via LiteLLM's admin API (no pod restart needed to pick it up).

Security model mirrors the ChatGPT helper:

* Runs only in an interactive terminal and only after an explicit confirmation.
* Never prints a credential value.
* The access token is written to the LiteLLM DB model and the full grant (including
  the single-use refresh token) to the ``litellm-anthropic-secret`` Secret with mode
  ``0600`` semantics through ``kubectl apply`` (tokens never touch the process argv).
* A refresh loop (``scripts/litellm-anthropic-refresh.py``) keeps the token current;
  this script only establishes the grant.

Dependencies: Python 3.11 standard library only.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import textwrap
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Final, Mapping, NoReturn, Sequence

NAMESPACE: Final = "llm"
SECRET_NAME: Final = "litellm-anthropic-secret"

# Public client id of the Claude Code CLI OAuth client, the same for every user.
# It is a public frontend constant, not a secret: hiding it only misleads a reader.
CLIENT_ID: Final = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"
AUTHORIZE_URL: Final = "https://claude.ai/oauth/authorize"
TOKEN_URL: Final = "https://api.anthropic.com/v1/oauth/token"
# Redirect URI is what the provider has registered; with `code=true` the page shows
# a pasteable `code#state` instead of relying on the browser reaching localhost.
REDIRECT_URI: Final = "http://localhost:54545/callback"
SCOPES: Final = (
    "org:create_api_key",
    "user:profile",
    "user:inference",
    "user:sessions:claude_code",
    "user:mcp_servers",
    "user:file_upload",
)
# Required on the refresh call; borrowed from the reference implementation's wire
# constants so the endpoint recognizes the OAuth client.
OAUTH_BETA_HEADER: Final = "oauth-2025-04-20"
REFRESH_USER_AGENT: Final = "anthropic-sdk-typescript/0.112.1 userOAuthProvider"

MODEL_NAME: Final = "anthropic/*"
PROXY_DEFAULT_URL: Final = "https://litellm.leehosanganson.dev"

MAX_TOKEN_BYTES = 128 * 1024
EXPIRY_SKEW_S: Final = 300.0


def fail(message: str) -> NoReturn:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context", help="Kubernetes context (default: current)")
    parser.add_argument(
        "--proxy-url",
        default=os.environ.get("LITELLM_ANTHROPIC_PROXY_URL", PROXY_DEFAULT_URL),
        help="Public LiteLLM proxy URL used to store/update the DB model (env: LITELLM_ANTHROPIC_PROXY_URL)",
    )
    return parser.parse_args()


def run_kubectl(context: str, *args: str, input_data: bytes | str | None = None) -> subprocess.CompletedProcess[str]:
    cmd = ["kubectl", "--context", context, *args]
    try:
        result = subprocess.run(
            cmd,
            input=input_data,
            capture_output=True,
            text=isinstance(input_data, str),
            check=False,
        )
    except OSError:
        fail("Could not run kubectl; check that it is installed and available")
    return result


def kubectl_current_context() -> str | None:
    try:
        result = subprocess.run(
            ["kubectl", "config", "current-context"],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError:
        fail("Could not run kubectl; check that it is installed and available")
    return result.stdout.strip() if result.returncode == 0 and result.stdout.strip() else None


def get_litellm_master_key(context: str) -> str:
    result = run_kubectl(
        context, "-n", NAMESPACE, "get", "secret", "litellm-secrets", "-o", "jsonpath={.data.primary-key}"
    )
    if result.returncode != 0 or not result.stdout:
        fail(
            "Could not read the LiteLLM master key from secret litellm-secrets. "
            "Pass LITELLM_ANTHROPIC_MASTER_KEY or fix cluster access."
        )
    try:
        return base64.b64decode(result.stdout).decode("utf-8").strip()
    except Exception:
        fail("LitellM master key could not be decoded.")


def http_json(method: str, url: str, *, headers: Mapping[str, str], payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
    body: bytes | None = None
    request_headers = dict(headers)
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=body, method=method, headers=request_headers)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read()
    except urllib.error.HTTPError as error:
        place = error.read().decode("utf-8", "replace")[:500]
        fail(f"HTTP {method} {url} failed: {error.code} {error.reason}; {place}".strip())
    except urllib.error.URLError as error:
        fail(f"HTTP {method} {url} failed: {error}")
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        fail(f"HTTP {method} {url} did not return JSON: {raw[:200]!r}")


def ensure_tty() -> None:
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        fail("Run this command in an interactive terminal so you can approve the transfer")


def confirm(prompt: str, expected: str) -> None:
    try:
        answer = input(prompt)
    except EOFError:
        fail("No confirmation received; nothing was created or transferred")
    if answer.strip().lower() != expected.lower():
        print("Cancelled; nothing was created or transferred.", file=sys.stderr)
        raise SystemExit(0)


# --- OAuth flow (stdlib only) --------------------------------------------------


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _pkce() -> tuple[str, str]:
    """(verifier, challenge). Unpadded base64url S256 PKCE."""
    verifier = _b64url(secrets.token_bytes(96))
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def build_auth_url() -> tuple[str, str, str]:
    """Returns (url, state, verifier). Prints nothing; caller shows the URL."""
    verifier, challenge = _pkce()
    state = secrets.token_bytes(16).hex()
    params: dict[str, str] = {
        "client_id": CLIENT_ID,
        "response_type": "code",
        "redirect_uri": REDIRECT_URI,
        "scope": " ".join(SCOPES),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "code": "true",
    }
    url = f"{AUTHORIZE_URL}?{urllib.parse.urlencode(params)}"
    return url, state, verifier


def _extract_code(state: str, pasted: str) -> str:
    text = pasted.strip()
    if not text:
        fail("Nothing pasted: expected the authorization code or the callback URL")

    if text.startswith(("http://", "https://")):
        try:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(text).query)
        except ValueError as error:
            fail(f"The pasted URL is not valid: {error}")
        if received := query.get("state"):
            if received[0] != state:
                fail("`state` does not match: this callback belongs to another login; start over")
        if error_field := query.get("error"):
            description = (query.get("error_description") or [error_field[0]])[0]
            fail(f"Authorization denied: {description}")
        code = (query.get("code") or query.get("authCode") or [""])[0]
        if not code:
            fail("The pasted URL carries no `code`; did you paste the right page?")
        return code.partition("#")[0]

    # `code#state` form shown by claude.ai when requested with code=true.
    code, separator, fragment = text.partition("#")
    if separator and fragment and fragment != state:
        fail("`state` does not match: this callback belongs to another login; start over")
    if not code:
        fail("The pasted text does not contain an authorization code")
    return code


def exchange_code(state: str, verifier: str, code: str) -> dict[str, Any]:
    payload: dict[str, str] = {
        "grant_type": "authorization_code",
        "client_id": CLIENT_ID,
        "code": code,
        "redirect_uri": REDIRECT_URI,
        "code_verifier": verifier,
        "state": state,
    }
    return http_json("POST", TOKEN_URL, headers={"Accept": "application/json"}, payload=payload)


def validate_grant(token_payload: dict[str, Any]) -> None:
    access = token_payload.get("access_token")
    refresh = token_payload.get("refresh_token")
    expires_in = token_payload.get("expires_in")
    if not isinstance(access, str) or not access:
        fail("Anthropic did not return an access token")
    if not access.startswith("sk-ant-oat"):
        fail("Anthropic returned a token that is not a subscription OAuth token (sk-ant-oat*)")
    if not isinstance(refresh, str) or not refresh:
        fail("Anthropic did not return a refresh token; try logging in again")
    if not isinstance(expires_in, (int, float)) or isinstance(expires_in, bool) or expires_in <= 0:
        fail("Anthropic did not return a valid `expires_in`")


# --- Secret + DB model storage -------------------------------------------------


def apply_secret(context: str, values: Mapping[str, str]) -> None:
    """Creates or updates the grant Secret. Tokens never touch the process argv."""
    data = {key: base64.b64encode(value.encode("utf-8")).decode("ascii") for key, value in values.items()}
    manifest = textwrap.dedent(
        f"""\
        apiVersion: v1
        kind: Secret
        metadata:
          name: {SECRET_NAME}
          namespace: {NAMESPACE}
        type: Opaque
        data:
        {{data}}
        """
    )
    data_lines = "\n".join(f"  {key}: {value}" for key, value in sorted(data.items()))
    manifest = manifest.replace("{{data}}", data_lines)
    result = run_kubectl(context, "-n", NAMESPACE, "apply", "-f", "-", input_data=manifest.encode("utf-8"))
    if result.returncode != 0:
        fail("Could not apply the litellm-anthropic-secret Secret; no credentials were stored")


def ensure_db_model(context: str, proxy_url: str, master_key: str, access_token: str) -> str:
    """Ensures the DB-managed anthropic/* model carries the current token.

    Returns the LiteLLM DB model id so the refresher can target it without a lookup.
    """
    headers = {"x-api-key": master_key, "Accept": "application/json"}
    quoted = urllib.parse.quote(MODEL_NAME)
    info = http_json(
        "GET",
        f"{proxy_url.rstrip('/')}/model/info?model_name={quoted}",
        headers=headers,
    )
    entries = info.get("data") or []
    for entry in entries:
        model_info = entry.get("model_info") or {}
        model_id = model_info.get("id")
        if model_id:
            update = http_json(
                "PATCH",
                f"{proxy_url.rstrip('/')}/model/{urllib.parse.quote(model_id)}/update",
                headers=headers,
                payload={"litellm_params": {"api_key": access_token}},
            )
            _ = update  # treated as a confirmation the model now holds the token
            return model_id

    created = http_json(
        "POST",
        f"{proxy_url.rstrip('/')}/model/new",
        headers=headers,
        payload={
            "model_name": MODEL_NAME,
            "model_info": {"db_model": True, "mode": "chat"},
            "litellm_params": {"model": MODEL_NAME, "api_key": access_token},
        },
    )
    model_info = created.get("model_info") or {}
    model_id = model_info.get("id")
    if not model_id:
        fail("LiteLLM did not return an id after creating the anthropic/* model")
    return model_id


def main() -> None:
    args = parse_args()
    ensure_tty()
    if shutil.which("kubectl") is None:
        fail("kubectl is required")

    context = args.context.strip() if (args.context and args.context.strip()) else kubectl_current_context()
    if not context:
        fail("kubectl has no current context; pass --context to select one")
    print(f"Kubernetes context: {context}", file=sys.stderr)

    confirm(
        "This will sign in with a Claude subscription and store the grant in the "
        "litellm-anthropic-secret Secret in namespace llm. Type 'yes' to continue: ",
        "yes",
    )

    url, state, verifier = build_auth_url()
    print("\nOpen this URL in a browser and authorize with your Claude Max/Pro account:\n", file=sys.stderr)
    print(f"  {url}", file=sys.stderr)
    try:
        pasted = input("\nAfter authorizing, paste the code shown (or the callback URL): ")
    except EOFError:
        fail("No code pasted; nothing was created or transferred")

    token_payload = exchange_code(state, verifier, _extract_code(state, pasted))
    validate_grant(token_payload)
    access_token: str = token_payload["access_token"]
    refresh_token: str = token_payload["refresh_token"]
    expires_at = int(time.time()) + int(token_payload["expires_in"]) - int(EXPIRY_SKEW_S)

    print("Configuring the LiteLLM DB model and storing the grant...", file=sys.stderr)
    master_key = os.environ.get("LITELLM_ANTHROPIC_MASTER_KEY") or get_litellm_master_key(context)
    model_id = ensure_db_model(context, args.proxy_url, master_key, access_token)
    apply_secret(
        context,
        {
            "api-key": access_token,
            "refresh-token": refresh_token,
            "expires-at": str(expires_at),
            "model-id": model_id,
        },
    )

    print("Claude subscription connected. No credential values were displayed.", file=sys.stderr)
    print(f"DB model: {MODEL_NAME} (id {model_id})", file=sys.stderr)
    print(
        "The token rotates. A refresh job keeps it current automatically once deployed; "
        "until then, run kubernetes/apps/litellm/overlays/default/anthropic-refresh.py",
        "before it expires.",
        file=sys.stderr,
    )
    print(
        "Metering: requests billed to this subscription report at Anthropic API list "
        "prices into the litellm_spend_metric_total Prometheus series (see the Grafana "
        "dashboard under request model).",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()