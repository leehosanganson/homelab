"""Behavior tests for the in-cluster Claude subscription token refresher."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = (
    Path(__file__).resolve().parents[2]
    / "kubernetes/apps/litellm/overlays/default/anthropic-refresh.py"
)
SPEC = importlib.util.spec_from_file_location("litellm_anthropic_refresh", SCRIPT)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"Could not load {SCRIPT}")
refresh = importlib.util.module_from_spec(SPEC)
previous_bytecode = sys.dont_write_bytecode
sys.dont_write_bytecode = True
try:
    SPEC.loader.exec_module(refresh)
finally:
    sys.dont_write_bytecode = previous_bytecode

BASE_ENV = {
    "ANTHROPIC_REFRESH_TOKEN": "sk-ant-ort01-old",
    "ANTHROPIC_EXPIRES_AT": "9999999999",  # far future => not due
    "LITELLM_MODEL_ID": "model-abc",
    "LITELLM_PROXY_URL": "http://litellm.llm.svc.cluster.local:4000",
    "LITELLM_MASTER_KEY": "sk-litellm-master",
}


class RefreshFunctionTests(unittest.TestCase):
    def test_refresh_success_projects_tokens(self):
        payload = {
            "access_token": "sk-ant-oat01-new",
            "refresh_token": "sk-ant-ort01-rotated",
            "expires_in": 3600,
        }
        with mock.patch.object(refresh, "_http_json", return_value=(200, payload)) as http:
            result = refresh.refresh("sk-ant-ort01-old")
        self.assertEqual(result["access_token"], "sk-ant-oat01-new")
        self.assertEqual(result["refresh_token"], "sk-ant-ort01-rotated")
        self.assertLessEqual(result["expires_at"], int(__import__("time").time()) + 3600)
        # Single-use token must be what we sent.
        call, call_payload = http.call_args[0], http.call_args.kwargs["payload"]
        self.assertEqual(call_payload["refresh_token"], "sk-ant-ort01-old")
        self.assertEqual(call_payload["grant_type"], "refresh_token")

    def test_refresh_error_is_definitive_only_for_dead_grants(self):
        with mock.patch.object(refresh, "_http_json", return_value=(400, {"error": "invalid_grant"})):
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(refresh.OAuthError) as captured:
                    refresh.refresh("sk-ant-ort01-old")
        self.assertTrue(captured.exception.definitive)

    def test_refresh_http_429_is_transient(self):
        with mock.patch.object(refresh, "_http_json", return_value=(429, {})):
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(refresh.OAuthError) as captured:
                    refresh.refresh("sk-ant-ort01-old")
        self.assertFalse(captured.exception.definitive)

    def test_classify(self):
        self.assertTrue(refresh._classify("invalid_grant"))
        self.assertTrue(refresh._classify("error: revoked grant"))
        self.assertFalse(refresh._classify("HTTP 429 rate limit exceeded"))


class MainFlowTests(unittest.TestCase):
    def run_main(self, *, _sa_credential=("sa-token", "llm"), **env_overrides):
        with (
            mock.patch.dict(os.environ, {**BASE_ENV, **env_overrides}, clear=True),
            mock.patch.object(refresh, "refresh",
                              return_value={"access_token": "sk-ant-oat01-new", "refresh_token": "sk-ant-ort01-rotated", "expires_at": 1700000000}),
            mock.patch.object(refresh, "update_litellm_model") as update,
            mock.patch.object(refresh, "_sa_credential", return_value=_sa_credential) as sa,
            mock.patch.object(refresh, "_patch_secret") as patch,
        ):
            refresh.main()
        return update, sa, patch

    def test_not_due_short_circuits_without_touching_network(self):
        with (
            mock.patch.dict(os.environ, BASE_ENV, clear=True),
            mock.patch.object(refresh, "refresh") as ref,
            mock.patch.object(refresh, "update_litellm_model") as update,
        ):
            refresh.main()
        ref.assert_not_called()
        update.assert_not_called()

    def test_due_refreshes_delivers_and_rotates_secret(self):
        update, sa, patch = self.run_main(ANTHROPIC_EXPIRES_AT="0")
        update.assert_called_once_with("model-abc", BASE_ENV["LITELLM_PROXY_URL"], "sk-litellm-master", "sk-ant-oat01-new")
        sa.assert_called_once()
        patch.assert_called_once_with(
            "sa-token",
            "llm",
            {"api-key": "sk-ant-oat01-new", "refresh-token": "sk-ant-ort01-rotated", "expires-at": "1700000000"},
        )

    def test_definitive_failure_raises_and_hints_relogin(self):
        with (
            mock.patch.dict(os.environ, {**BASE_ENV, "ANTHROPIC_EXPIRES_AT": "0"}, clear=True),
            mock.patch.object(refresh, "refresh", side_effect=refresh.OAuthError("invalid_grant", definitive=True)),
            mock.patch.object(refresh, "update_litellm_model") as update,
        ):
            with contextlib.redirect_stderr(io.StringIO()) as stderr:
                with self.assertRaises(SystemExit) as captured:
                    refresh.main()
        self.assertEqual(captured.exception.code, 1)
        update.assert_not_called()
        self.assertIn("Run scripts/litellm-anthropic-auth.py", stderr.getvalue())
    def test_grant_secret_committed_before_model_update(self):
        # The single-use rotated refresh token must be persisted to the Secret
        # before the model update, so a proxy failure cannot strand the grant.
        calls: list[str] = []

        def fail_update(*_args, **_kwargs):
            calls.append("model")
            raise refresh.OAuthError("proxy boom", definitive=True)

        with (
            mock.patch.dict(os.environ, {**BASE_ENV, "ANTHROPIC_EXPIRES_AT": "0"}, clear=True),
            mock.patch.object(refresh, "refresh",
                              return_value={"access_token": "sk-ant-oat01-new", "refresh_token": "sk-ant-ort01-rotated", "expires_at": 1700000000}),
            mock.patch.object(refresh, "_sa_credential", return_value=("sa-token", "llm")),
            mock.patch.object(refresh, "update_litellm_model", side_effect=fail_update) as update,
            mock.patch.object(refresh, "_patch_secret", side_effect=lambda *_a, **_k: calls.append("secret")) as patch,
            mock.patch.object(refresh.time, "sleep"),
        ):
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(refresh.OAuthError):
                    refresh.main()
        patch.assert_called_once()
        update.assert_called()
        # Commit point precedes every model attempt; the grant is never lost.
        self.assertEqual(calls[0], "secret")
        self.assertNotIn("model", calls[:1])

    def test_secret_skipped_outside_cluster_but_model_still_updated(self):
        update, sa, patch = self.run_main(ANTHROPIC_EXPIRES_AT="0", _sa_credential=None)
        update.assert_called_once_with("model-abc", BASE_ENV["LITELLM_PROXY_URL"], "sk-litellm-master", "sk-ant-oat01-new")
        patch.assert_not_called()


if __name__ == "__main__":
    unittest.main()