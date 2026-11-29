"""Behavior tests for the llama.cpp benchmark helper."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import stat
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock


SCRIPT = Path(__file__).with_name("benchmark_llama_cpp.py")
SPEC = importlib.util.spec_from_file_location("benchmark_llama_cpp", SCRIPT)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"Could not load {SCRIPT}")
benchmark = importlib.util.module_from_spec(SPEC)
previous_bytecode_setting = sys.dont_write_bytecode
sys.dont_write_bytecode = True
try:
    SPEC.loader.exec_module(benchmark)
finally:
    sys.dont_write_bytecode = previous_bytecode_setting


class CompletionServer(ThreadingHTTPServer):
    def __init__(self):
        self.requests: list[dict[str, object]] = []
        self.redirect = False
        self.active_requests = 0
        self.max_active_requests = 0
        self.lock = threading.Lock()
        super().__init__(("127.0.0.1", 0), CompletionHandler)


class CompletionHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        server = self.server
        assert isinstance(server, CompletionServer)
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        with server.lock:
            server.requests.append(payload)
            sequence = len(server.requests)
            server.active_requests += 1
            server.max_active_requests = max(
                server.max_active_requests, server.active_requests
            )
        time.sleep(0.01)
        if server.redirect:
            self.send_response(302)
            self.send_header("Location", "http://example.invalid/completion")
            self.end_headers()
            with server.lock:
                server.active_requests -= 1
            return
        response = {
            "content": "PRIVATE GENERATED TEXT",
            "timings": {
                "prompt_n": 4,
                "prompt_ms": 20.0,
                "predicted_n": payload["n_predict"],
                "predicted_ms": 100.0 * sequence,
            },
        }
        body = json.dumps(response).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        with server.lock:
            server.active_requests -= 1

    def log_message(self, format: str, *args: object) -> None:
        return


class BenchmarkBehaviorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = CompletionServer()
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary_directory.name)
        self.prompt = self.directory / "prompt.txt"
        self.prompt.write_text("private prompt text", encoding="utf-8")
        self.output = self.directory / "result.json"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=2)
        self.server.server_close()
        self.temporary_directory.cleanup()

    def run_main(self, *extra_args: str) -> None:
        base_url = f"http://127.0.0.1:{self.server.server_port}"
        args = [
            "benchmark_llama_cpp.py",
            "--base-url",
            base_url,
            "--prompt-file",
            str(self.prompt),
            "--output",
            str(self.output),
            "--n-predict",
            "10",
            "--warmup",
            "1",
            "--repeat",
            "2",
            *extra_args,
        ]
        with mock.patch.object(sys, "argv", args):
            benchmark.main()

    def test_records_sequential_raw_timings_and_summary_without_prompt_or_output_text(self):
        self.run_main()

        report = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(
            [run["kind"] for run in report["runs"]],
            ["warmup", "measured", "measured"],
        )
        self.assertEqual(
            [run["predicted_ms"] for run in report["runs"]], [100.0, 200.0, 300.0]
        )
        self.assertEqual(report["summary"]["decode_tok_s"]["mean"], 41.667)
        self.assertEqual(report["summary"]["decode_tok_s"]["median"], 41.667)
        self.assertEqual(report["summary"]["decode_tok_s"]["count"], 2)
        self.assertEqual(self.server.max_active_requests, 1)
        self.assertEqual(len(self.server.requests), 3)
        self.assertTrue(all(request["temperature"] == 0 for request in self.server.requests))
        self.assertTrue(all(request["top_p"] == 1.0 for request in self.server.requests))
        self.assertTrue(all(request["top_k"] == 0 for request in self.server.requests))
        self.assertTrue(all(request["min_p"] == 0.0 for request in self.server.requests))
        self.assertTrue(all(request["ignore_eos"] is True for request in self.server.requests))
        self.assertTrue(all(request["cache_prompt"] is False for request in self.server.requests))
        self.assertEqual(
            report["workload"]["prompt_sha256"],
            hashlib.sha256(b"private prompt text").hexdigest(),
        )
        self.assertNotIn("private prompt text", self.output.read_text(encoding="utf-8"))
        self.assertNotIn("PRIVATE GENERATED TEXT", self.output.read_text(encoding="utf-8"))

    def test_creates_private_output_and_refuses_to_overwrite(self):
        self.run_main()

        self.assertEqual(stat.S_IMODE(self.output.stat().st_mode), 0o600)
        original = self.output.read_bytes()
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                self.run_main()
        self.assertEqual(self.output.read_bytes(), original)

    def test_rejects_url_credentials_before_sending_a_request(self):
        args = [
            "benchmark_llama_cpp.py",
            "--base-url",
            "http://user:password@127.0.0.1:8080",
            "--prompt-file",
            str(self.prompt),
            "--output",
            str(self.output),
        ]
        with mock.patch.object(sys, "argv", args):
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    benchmark.main()
        self.assertEqual(self.server.requests, [])
        self.assertFalse(self.output.exists())

    def test_rejects_redirects_without_sending_the_prompt_to_another_host(self):
        self.server.redirect = True
        args = [
            "benchmark_llama_cpp.py",
            "--base-url",
            f"http://127.0.0.1:{self.server.server_port}",
            "--prompt-file",
            str(self.prompt),
            "--output",
            str(self.output),
            "--repeat",
            "1",
            "--warmup",
            "0",
        ]
        with mock.patch.object(sys, "argv", args):
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    benchmark.main()
        self.assertEqual(len(self.server.requests), 1)
        self.assertFalse(self.output.exists())

    def test_rejects_unbounded_request_settings(self):
        cases = (
            ("--n-predict", "100000"),
            ("--repeat", "100000"),
            ("--n-predict", "256", "--warmup", "3", "--repeat", "20"),
        )
        for case in cases:
            with self.subTest(options=case):
                args = [
                    "benchmark_llama_cpp.py",
                    "--base-url",
                    f"http://127.0.0.1:{self.server.server_port}",
                    "--prompt-file",
                    str(self.prompt),
                    "--output",
                    str(self.output),
                    *case,
                ]
                with mock.patch.object(sys, "argv", args):
                    with contextlib.redirect_stderr(io.StringIO()):
                        with self.assertRaises(SystemExit):
                            benchmark.main()
        self.assertEqual(self.server.requests, [])


if __name__ == "__main__":
    unittest.main()
