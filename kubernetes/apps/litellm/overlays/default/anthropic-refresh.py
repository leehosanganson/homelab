#!/usr/bin/env python3
"""Refresh the Claude subscription access token and deliver it to LiteLLM.

Claude subscription OAuth access tokens are short-lived (hours) while the grant,
anchored at login, lives about a month. Anthropic's refresh tokens are single-use and
rotate on every exchange, so a stale refresh never races this job.

What this job does, idempotently:

1. If the stored access token is still comfortably inside its lifetime, it does
   nothing (never burns a single-use refresh token for fun).
2. Otherwise it exchanges the refresh token at api.anthropic.com for a fresh access
   token (and the rotated refresh token).
3. If it runs inside the cluster (a service-account token is mounted), it first writes
   the rotated grant back into the ``litellm-anthropic-secret`` Secret via the
   Kubernetes API. This is the commit point: the refresh token is single-use, so once
   it is consumed it must be persisted before any later step can fail, or the grant
   would be stranded.
4. It PATCHes the new access token into the DB-managed ``anthropic/*`` LiteLLM model
   (``/model/{id}/update``), which LiteLLM's admin endpoint reloads without a restart;
   a transient proxy failure is retried a bounded number of times.

Every configuration value comes from the environment so the CronJob can use
``valueFrom`` references (the repo policy forbids literal ``env.value``).

Dependencies: Python 3.11 standard library only.
"""

from __future__ import annotations

import base64
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Mapping

CLIENT_ID: Final = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"
TOKEN_URL: Final = "https://api.anthropic.com/v1/oauth/token"
OAUTH_BETA_HEADER: Final = "oauth-2025-04-20"
REFRESH_USER_AGENT: Final = "anthropic-sdk-typescript/0.112.1 userOAuthProvider"
SECRET_NAME: Final = "litellm-anthropic-secret"
NAMESPACE: Final = "llm"

SA_TOKEN_PATH = "/var/run/secrets/kubernetes.io/serviceaccount/token"
SA_NAMESPACE_PATH = "/var/run/secrets/kubernetes.io/serviceaccount/namespace"
SA_CA_PATH = "/var/run/secrets/kubernetes.io/serviceaccount/ca.crt"
K8S_API = "https://kubernetes.default.svc"

DEFAULT_SKEW_S: Final = 300.0

# definitive vs transient classification for a failed renewal
_DEFINITIVE = (
    "invalid_grant",
    "invalid_token",
    "unauthorized_client",
    "revoked",
    "expired",
)


def _env(name: str, *, required: bool = False) -> str:
    value = os.environ.get(name, "").strip()
    if required and not value:
        raise SystemExit(f"ERROR: {name} is required")
    return value


def _http_json(method: str, url: str, *, headers: Mapping[str, str], payload: Mapping[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
    body = None
    request_headers = dict(headers)
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=body, method=method, headers=request_headers)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read()
            status = response.status
    except urllib.error.HTTPError as error:
        raw = error.read()
        status = error.code
    except urllib.error.URLError as error:
        raise OAuthError(f"network failure reaching {url}: {error}")
    try:
        parsed = json.loads(raw.decode("utf-8")) if raw else {}
    except Exception:
        parsed = {}
    return status, parsed


class OAuthError(RuntimeError):
    def __init__(self, message: str, *, definitive: bool = False) -> None:
        super().__init__(message)
        self.definitive = definitive


def _classify(message: str) -> bool:
    lowered = message.lower()
    for marker in _DEFINITIVE:
        if marker in lowered:
            return True
    return False


def refresh(refresh_token: str) -> dict[str, Any]:
    payload: dict[str, str] = {
        "grant_type": "refresh_token",
        "client_id": CLIENT_ID,
        "refresh_token": refresh_token,
    }
    status, body = _http_json(
        "POST",
        TOKEN_URL,
        headers={
            "Accept": "application/json",
            "anthropic-beta": OAUTH_BETA_HEADER,
            "User-Agent": REFRESH_USER_AGENT,
        },
        payload=payload,
    )
    if status >= 400:
        if isinstance(body, dict):
            description = body.get("error_description") or body.get("error") or body.get("message")
            message = f"{body.get('error')}: {description}" if description else str(body)[:300]
        else:
            message = str(body)[:300]
        raise OAuthError(f"token refresh failed: HTTP {status}: {message}", definitive=_classify(f"{status} {message}"))

    access = body.get("access_token")
    rotated = body.get("refresh_token")
    expires_in = body.get("expires_in")
    if not isinstance(access, str) or not access:
        raise OAuthError("token refresh returned no access token", definitive=True)
    if not isinstance(expires_in, (int, float)) or isinstance(expires_in, bool) or expires_in <= 0:
        raise OAuthError("token refresh returned no `expires_in`", definitive=True)
    if not isinstance(rotated, str) or not rotated:
        raise OAuthError("token refresh returned no rotated refresh token", definitive=True)
    return {"access_token": access, "refresh_token": rotated, "expires_at": int(time.time()) + int(expires_in)}


def update_litellm_model(model_id: str, proxy_url: str, master_key: str, access_token: str) -> None:
    status, body = _http_json(
        "PATCH",
        f"{proxy_url.rstrip('/')}/model/{urllib.parse.quote(model_id)}/update",
        headers={"x-api-key": master_key, "Accept": "application/json"},
        payload={"litellm_params": {"api_key": access_token}},
    )
    if status >= 400 or not isinstance(body, dict):
        raise OAuthError(f"LiteLLM model update failed: HTTP {status}: {str(body)[:300]}", definitive=True)


def _update_litellm_model_retry(model_id: str, proxy_url: str, master_key: str, access_token: str, *, attempts: int = 3, delay: float = 5.0) -> None:
    """PATCH the model, retrying transient proxy failures a bounded number of times."""
    for attempt in range(1, attempts + 1):
        try:
            update_litellm_model(model_id, proxy_url, master_key, access_token)
            return
        except OAuthError as error:
            if attempt == attempts:
                raise
            print(f"LiteLLM model update failed (attempt {attempt}/{attempts}); retrying: {error}", file=sys.stderr)
            time.sleep(delay)


def _sa_credential() -> tuple[str, str] | None:
    try:
        with open(SA_TOKEN_PATH, encoding="utf-8") as token_file:
            token = token_file.read().strip()
        with open(SA_NAMESPACE_PATH, encoding="utf-8") as namespace_file:
            namespace = namespace_file.read().strip()
    except OSError:
        return None
    return token, namespace


def _kube_ssl_context() -> ssl.SSLContext:
    """Trust the pod's cluster CA so kubernetes.default.svc verifies."""
    context = ssl.create_default_context()
    try:
        context.load_verify_locations(cafile=SA_CA_PATH)
    except OSError:
        pass  # fall back to the system bundle
    return context


def _patch_secret(token: str, namespace: str, updates: Mapping[str, str]) -> None:
    def call(method: str, url: str, body: Mapping[str, Any] | None) -> tuple[int, dict[str, Any]]:
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        payload = None
        request_headers = dict(headers)
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=payload, method=method, headers=request_headers)
        try:
            with urllib.request.urlopen(request, timeout=60, context=_kube_ssl_context()) as response:
                raw = response.read()
                status = response.status
        except urllib.error.HTTPError as error:
            status = error.code
            raw = error.read()
        except urllib.error.URLError as error:
            raise OAuthError(f"Kubernetes API unreachable: {error}", definitive=True)
        try:
            parsed = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            parsed = {}
        return status, parsed

    base = f"{K8S_API}/api/v1/namespaces/{namespace}/secrets/{SECRET_NAME}"
    status, secret = call("GET", base, None)
    if status != 200:
        raise OAuthError(f"could not read {SECRET_NAME}: HTTP {status}", definitive=True)
    data: dict[str, str] = {}
    for key, encoded in (secret.get("data") or {}).items():
        try:
            data[key] = base64.b64decode(encoded).decode("utf-8")
        except Exception:
            data[key] = encoded
    data.update(updates)
    encoded_updates = {key: base64.b64encode(value.encode("utf-8")).decode("ascii") for key, value in data.items()}
    status, _ = call("PATCH", base, {"data": encoded_updates})
    if status != 200:
        raise OAuthError(f"could not update {SECRET_NAME}: HTTP {status}", definitive=True)


def main() -> None:
    refresh_token = _env("ANTHROPIC_REFRESH_TOKEN", required=True)
    stored_expires = _env("ANTHROPIC_EXPIRES_AT")
    model_id = _env("LITELLM_MODEL_ID", required=True)
    proxy_url = _env("LITELLM_PROXY_URL", required=True)
    master_key = _env("LITELLM_MASTER_KEY", required=True)

    now = int(time.time())
    if stored_expires:
        try:
            expires_at = int(float(stored_expires))
        except ValueError as error:
            raise SystemExit(f"ERROR: ANTHROPIC_EXPIRES_AT is not a number: {error}")
        if now < expires_at - int(DEFAULT_SKEW_S):
            print("Not due for refresh; access token still within lifetime. Nothing to do.", file=sys.stderr)
            return

    try:
        result = refresh(refresh_token)
        access_token = result["access_token"]
        rotated = result["refresh_token"]
        expires_at = result["expires_at"]
    except OAuthError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        # A definitively-dead grant must not be kept: flag it loudly so the
        # operator re-runs the login helper. A transient failure leaves the
        # current token in place and the CronJob simply retries later.
        if error.definitive:
            print(
                "The Claude grant cannot be refreshed (expired or revoked). "
                "Run scripts/litellm-anthropic-auth.py to connect again.",
                file=sys.stderr,
            )
        raise SystemExit(1)

    sa = _sa_credential()
    if sa is not None:
        # Commit the rotated grant to the Secret first: the refresh token is
        # single-use, so it must be persisted before any later step can fail,
        # or the grant would be stranded.
        _patch_secret(sa[0], sa[1], {"api-key": access_token, "refresh-token": rotated, "expires-at": str(expires_at)})
        _update_litellm_model_retry(model_id, proxy_url, master_key, access_token)
        print(f"Refreshed and delivered token; new expiry at epoch {expires_at}.", file=sys.stderr)
    else:
        _update_litellm_model_retry(model_id, proxy_url, master_key, access_token)
        print(
            f"Refreshed token delivered to LiteLLM. Not inside the cluster, so the "
            f"{SECRET_NAME} Secret was not updated; update it before the next refresh window "
            f"(it expires at epoch {expires_at}).",
            file=sys.stderr,
        )


if __name__ == "__main__":
    main()