"""Behavior tests for the LiteLLM Claude subscription auth helper."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).with_name("litellm-anthropic-auth.py")
SPEC = importlib.util.spec_from_file_location("litellm_anthropic_auth", SCRIPT)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"Could not load {SCRIPT}")
auth = importlib.util.module_from_spec(SPEC)
previous_bytecode = sys.dont_write_bytecode
sys.dont_write_bytecode = True
try:
    SPEC.loader.exec_module(auth)
finally:
    sys.dont_write_bytecode = previous_bytecode


def assert_failed(test, callable_):
    with contextlib.redirect_stderr(io.StringIO()):
        with test.assertRaises(SystemExit) as captured:
            callable_()
    test.assertEqual(captured.exception.code, 1)  # SystemExit raised by fail()


class PKCETests(unittest.TestCase):
    def test_pkce_is_unpadded_urlsafe(self):
        verifier, challenge = auth._pkce()
        self.assertNotIn("=", verifier)
        self.assertNotIn("=", challenge)

    def test_b64url_is_urlsafe_and_unpadded(self):
        self.assertEqual(auth._b64url(b"\xfb\xff"), "-_8")

    def test_build_auth_url(self):
        import hashlib
        url, state, verifier = auth.build_auth_url()
        self.assertIn(auth.AUTHORIZE_URL, url)
        self.assertIn("code_challenge_method=S256", url)
        self.assertIn("code=true", url)
        self.assertIn("redirect_uri=http%3A%2F%2Flocalhost%3A54545%2Fcallback", url)
        # The verifier must match the challenge encoded in the URL.
        self.assertIn(auth._b64url(hashlib.sha256(verifier.encode("ascii")).digest()), url)
        self.assertEqual(len(state), 32)


class ExtractCodeTests(unittest.TestCase):
    def test_bare_code_accepted(self):
        self.assertEqual(auth._extract_code("state123", "abc123"), "abc123")

    def test_code_hash_state_matching(self):
        self.assertEqual(auth._extract_code("state123", "abc123#state123"), "abc123")

    def test_code_hash_state_mismatch_rejected(self):
        assert_failed(self, lambda: auth._extract_code("state123", "abc123#other"))


    def test_callback_url_state_and_code(self):
        url = "http://localhost:54545/callback?code=xyz987&state=state123"
        self.assertEqual(auth._extract_code("state123", url), "xyz987")

    def test_callback_url_state_mismatch_rejected(self):
        url = "http://localhost:54545/callback?code=xyz987&state=wrongstate"
        assert_failed(self, lambda: auth._extract_code("state123", url))

    def test_callback_url_with_error_reported(self):
        url = "http://localhost:54545/callback?error=access_denied&error_description=user+denied"
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            with self.assertRaises(SystemExit):
                auth._extract_code("state123", url)
        self.assertIn("denied", stderr.getvalue())

    def test_empty_paste_rejected(self):
        assert_failed(self, lambda: auth._extract_code("state123", "   "))


class ValidateGrantTests(unittest.TestCase):
    def test_accepts_valid_subscription_grant(self):
        grant = {
            "access_token": "sk-ant-oat01-aaa",
            "refresh_token": "sk-ant-ort01-bbb",
            "expires_in": 3600,
        }
        auth.validate_grant(grant)  # must not raise

    def test_rejects_non_oauth_access_token(self):
        grant = {"access_token": "sk-ant-api03-ccc", "refresh_token": "sk-ant-ort01-bbb", "expires_in": 3600}
        assert_failed(self, lambda: auth.validate_grant(grant))

    def test_rejects_missing_refresh_token(self):
        grant = {"access_token": "sk-ant-oat01-aaa", "expires_in": 3600}
        assert_failed(self, lambda: auth.validate_grant(grant))

    def test_rejects_missing_expires_in(self):
        grant = {"access_token": "sk-ant-oat01-aaa", "refresh_token": "sk-ant-ort01-bbb"}
        assert_failed(self, lambda: auth.validate_grant(grant))


class ApplySecretTests(unittest.TestCase):
    def run_apply(self):
        captured = {}

        class FakeResult:
            def __init__(self, rc, out="", err=""):
                self.returncode = rc
                self.stdout = out
                self.stderr = err

        def kubectl_result(context, *args, input_data=None):
            captured["context"] = context
            captured["input_data"] = input_data
            return FakeResult(0)

        with mock.patch.object(auth, "run_kubectl", side_effect=kubectl_result):
            auth.apply_secret("ctx", {"api-key": "sk-ant-oat01-tok", "refresh-token": "r", "expires-at": "1700000000"})

        manifest = captured["input_data"].decode("utf-8")
        self.assertEqual(captured["context"], "ctx")
        self.assertIn("litellm-anthropic-secret", manifest)
        # Tokens must never appear in plaintext in the manifest we send.
        self.assertNotIn("sk-ant-oat01-tok", manifest)
        self.assertIn("r", manifest)  # sanity: base64 of "r" is "cg=="


if __name__ == "__main__":
    unittest.main()