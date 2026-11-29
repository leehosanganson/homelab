# Run a bounded llama.cpp decode benchmark

Use this procedure to measure decode speed against an existing llama.cpp server with sequential, fixed-size requests. The helper does not change Kubernetes or deployment state. Do not use it during active user traffic, for answer-quality evaluation, or to test a model that is not already running.

## Before you start

- Use Python 3.11 or newer and `uv`.
- Select a trusted server endpoint. The helper sends the prompt directly to that endpoint over HTTP or HTTPS; it ignores environment proxy settings and rejects URL credentials and redirects.
- Do not use a prompt that contains secrets or personal data. The report stores a SHA-256 hash and byte count for the prompt, not its text or generated output.
- Choose a private output path that does not already exist. The report is created with owner-only permissions and is not overwritten.
- Confirm the target model, quantization, context size, runtime flags, and available device memory. Record them separately; the report only records request settings and timings.
- For a single-slot production server, confirm that the slot is idle and that an approved quiet window is available. Do not run concurrent benchmark clients or interrupt an active request.

## Run the benchmark

From the repository root, create a plain-text prompt file outside the repository and select a new report path outside the repository. Use a short prompt representative of the workload and keep it identical across compared runs.

```bash
uv run --no-project python scripts/benchmark_llama_cpp.py \
  --base-url http://127.0.0.1:8080 \
  --prompt-file /path/to/prompt.txt \
  --output /path/to/private-run-001.json
```

The default is one warm-up request followed by five measured requests. Each request asks for 32 generated tokens with a fixed seed, temperature zero, and prompt caching disabled. Requests run sequentially. The helper limits the prompt to 64 KiB, each request to 256 tokens, total requested tokens to 4,096, repetitions to 20, warm-ups to three, and each request timeout to 180 seconds.

Use a different output path for each run. To change the workload, use explicit options such as `--n-predict 32 --warmup 1 --repeat 5 --seed 42 --timeout 120`; apply the same values to every candidate being compared.

## Check the result

The JSON report contains the sanitized endpoint, prompt hash, request settings, warm-up and measured runs, server-reported prompt and decode timings, client wall time, and summary statistics. `decode_tok_s` is calculated from llama.cpp's `predicted_n / predicted_ms`; `client_elapsed_ms` includes request and response overhead. Compare repeated samples and report the mean, median, spread, hardware, model file, context, runtime flags, and any other active GPU workload.

The helper sets `ignore_eos` so each request reaches its requested token count. Its generated text is intentionally not saved, so these measurements do not verify answer quality. Use a separate bounded correctness or quality check before promoting a model or runtime change.

If the endpoint returns invalid timing data, a non-success status, a redirect, or more than 1 MiB of response data, the helper stops without writing a report. Select a fresh output path and resolve the endpoint or server issue before trying again.
