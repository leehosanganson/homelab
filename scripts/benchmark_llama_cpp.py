#!/usr/bin/env python3
"""Run a bounded, sequential llama.cpp /completion benchmark and save measurements."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import statistics
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

MAX_PROMPT_BYTES = 64 * 1024
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_PREDICTED_TOKENS = 256
MAX_TOTAL_PREDICTED_TOKENS = 4096
MAX_REPEATS = 20
MAX_WARMUPS = 3
MAX_TIMEOUT_SECONDS = 180


def fail(message: str) -> NoReturn:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def bounded_int(minimum: int, maximum: int):
    def parse(value: str) -> int:
        try:
            parsed = int(value)
        except ValueError:
            raise argparse.ArgumentTypeError("must be an integer") from None
        if not minimum <= parsed <= maximum:
            raise argparse.ArgumentTypeError(f"must be between {minimum} and {maximum}")
        return parsed

    return parse


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run sequential, fixed-size requests against a llama.cpp server."
    )
    parser.add_argument(
        "--base-url",
        required=True,
        help="llama.cpp server base URL, for example http://127.0.0.1:8080",
    )
    parser.add_argument("--prompt-file", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--n-predict", type=bounded_int(1, MAX_PREDICTED_TOKENS), default=32)
    parser.add_argument("--warmup", type=bounded_int(0, MAX_WARMUPS), default=1)
    parser.add_argument("--repeat", type=bounded_int(1, MAX_REPEATS), default=5)
    parser.add_argument("--seed", type=bounded_int(0, 2**31 - 1), default=42)
    parser.add_argument("--timeout", type=bounded_int(1, MAX_TIMEOUT_SECONDS), default=120)
    args = parser.parse_args()
    if args.n_predict * (args.warmup + args.repeat) > MAX_TOTAL_PREDICTED_TOKENS:
        parser.error(
            "n_predict multiplied by warmup plus repeat must not exceed "
            f"{MAX_TOTAL_PREDICTED_TOKENS} tokens"
        )
    return args


def completion_url(base_url: str) -> tuple[str, str]:
    try:
        parsed = urlsplit(base_url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        fail("--base-url must be a valid HTTP or HTTPS URL without credentials")
    if (
        parsed.scheme not in ("http", "https")
        or hostname is None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("", "/")
    ):
        fail("--base-url must be an HTTP or HTTPS origin without credentials, path, or query")

    host = f"[{hostname}]" if ":" in hostname else hostname
    authority = host if port is None else f"{host}:{port}"
    sanitized_origin = f"{parsed.scheme}://{authority}"
    return f"{sanitized_origin}/completion", sanitized_origin


def load_prompt(path: Path) -> tuple[str, bytes]:
    try:
        raw = path.read_bytes()
    except OSError:
        fail("Could not read --prompt-file")
    if not raw or len(raw) > MAX_PROMPT_BYTES:
        fail(f"Prompt must contain between 1 and {MAX_PROMPT_BYTES} bytes")
    try:
        prompt = raw.decode("utf-8")
    except UnicodeDecodeError:
        fail("--prompt-file must contain UTF-8 text")
    return prompt, raw


class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(
        self,
        request: Request,
        response: Any,
        code: int,
        message: str,
        headers: Any,
        new_url: str,
    ) -> None:
        return None


def request_completion(
    url: str,
    prompt: str,
    *,
    n_predict: int,
    seed: int,
    timeout: int,
) -> dict[str, Any]:
    payload = {
        "prompt": prompt,
        "n_predict": n_predict,
        "temperature": 0,
        "top_p": 1.0,
        "top_k": 0,
        "min_p": 0.0,
        "seed": seed,
        "ignore_eos": True,
        "cache_prompt": False,
        "stream": False,
    }
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    started = time.monotonic()
    opener = build_opener(ProxyHandler({}), RejectRedirects)
    try:
        with opener.open(request, timeout=timeout) as response:
            status = response.status
            body = response.read(MAX_RESPONSE_BYTES + 1)
    except HTTPError as error:
        fail(f"llama.cpp returned HTTP {error.code}; response body was not saved")
    except (URLError, TimeoutError, OSError):
        fail("Could not complete the llama.cpp request; endpoint details were not printed")
    elapsed_ms = (time.monotonic() - started) * 1000
    if status != 200:
        fail(f"llama.cpp returned HTTP {status}")
    if len(body) > MAX_RESPONSE_BYTES:
        fail("llama.cpp response exceeded the 1 MiB safety limit")
    try:
        result: Any = json.loads(body)
        timings = result["timings"]
        prompt_tokens = timings["prompt_n"]
        prompt_ms = timings["prompt_ms"]
        predicted_tokens = timings["predicted_n"]
        predicted_ms = timings["predicted_ms"]
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        fail("llama.cpp response did not include valid timing fields")

    numeric_values = (prompt_ms, predicted_ms)
    if (
        not isinstance(prompt_tokens, int)
        or isinstance(prompt_tokens, bool)
        or prompt_tokens < 0
        or not isinstance(predicted_tokens, int)
        or isinstance(predicted_tokens, bool)
        or predicted_tokens != n_predict
        or any(
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(value)
            or value < 0
            for value in numeric_values
        )
        or predicted_ms <= 0
    ):
        fail("llama.cpp response contained invalid timing values or token count")

    return {
        "client_elapsed_ms": round(elapsed_ms, 3),
        "prompt_tokens": prompt_tokens,
        "prompt_ms": prompt_ms,
        "predicted_tokens": predicted_tokens,
        "predicted_ms": predicted_ms,
        "decode_tok_s": round(predicted_tokens * 1000 / predicted_ms, 6),
    }


def summarize(runs: list[dict[str, Any]]) -> dict[str, Any]:
    rates = [run["decode_tok_s"] for run in runs]
    return {
        "decode_tok_s": {
            "count": len(rates),
            "mean": round(statistics.mean(rates), 3),
            "median": round(statistics.median(rates), 3),
            "sample_sd": round(statistics.stdev(rates), 3) if len(rates) > 1 else None,
            "min": min(rates),
            "max": max(rates),
        },
        "total_client_elapsed_ms": round(
            sum(run["client_elapsed_ms"] for run in runs), 3
        ),
    }


def write_report(path: Path, report: dict[str, Any]) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    try:
        file_descriptor = os.open(path, flags, 0o600)
    except FileExistsError:
        fail("--output already exists; choose a new path")
    except OSError:
        fail("Could not create --output")

    try:
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as output:
            json.dump(report, output, indent=2, sort_keys=True)
            output.write("\n")
    except OSError:
        try:
            path.unlink()
        except OSError:
            pass
        fail("Could not write the benchmark report")


def main() -> None:
    args = parse_args()
    url, sanitized_origin = completion_url(args.base_url)
    prompt, raw_prompt = load_prompt(args.prompt_file)
    if args.output.resolve(strict=False) == args.prompt_file.resolve(strict=False):
        fail("--output must not be the same file as --prompt-file")

    runs: list[dict[str, Any]] = []
    for index in range(args.warmup + args.repeat):
        kind = "warmup" if index < args.warmup else "measured"
        run = request_completion(
            url,
            prompt,
            n_predict=args.n_predict,
            seed=args.seed,
            timeout=args.timeout,
        )
        run["kind"] = kind
        run["sequence"] = index + 1
        runs.append(run)

    measured_runs = [run for run in runs if run["kind"] == "measured"]
    report = {
        "schema_version": 1,
        "created_at": datetime.now(UTC).isoformat(),
        "endpoint": f"{sanitized_origin}/completion",
        "workload": {
            "prompt_sha256": hashlib.sha256(raw_prompt).hexdigest(),
            "prompt_bytes": len(raw_prompt),
            "n_predict": args.n_predict,
            "temperature": 0,
            "top_p": 1.0,
            "top_k": 0,
            "min_p": 0.0,
            "seed": args.seed,
            "ignore_eos": True,
            "cache_prompt": False,
            "warmup": args.warmup,
            "repeat": args.repeat,
            "timeout_seconds": args.timeout,
        },
        "runs": runs,
        "summary": summarize(measured_runs),
    }
    write_report(args.output, report)
    print(f"Saved {len(measured_runs)} measured runs to {args.output}")


if __name__ == "__main__":
    main()
