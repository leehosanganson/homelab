# Renovate review

The dependency reviewer performs open-ended local inspection and external research. Automatic compaction lets it continue without a step or research-count cap. The workflow pins OpenCode 1.19.6 so the context-budget calculation remains reproducible.

For the local model's 65,536-token server context, `limit.input: 60000` and `compaction.reserved: 16384` trigger compaction at 43,616 tokens in this runtime. This leaves room for the largest observed tool-result growth plus the configured 8,192-token output allowance. The allowance includes reasoning tokens; a live replay exhausted the former 4,096-token allowance and stopped before delivery. Increasing the reserve by the same amount preserves the observed context-growth safety margin. It is not a guarantee against arbitrarily large tool results. These shared settings also affect other local-model agents.

The LiteLLM local-model configuration requests `reasoningEffort: "low"`. OpenCode 1.19.6 and its OpenAI-compatible adapter send this as `reasoning_effort`; the pinned LiteLLM and Qwen4 server support it. This leaves thinking enabled and preserves the context and output allowances. It applies to all agents using `litellm/local-model`, not the direct `llama-cpp` provider.

The LiteLLM provider's whole-request timeout is 1,200,000 milliseconds (20 minutes); incoming stream data does not reset it. The stream-idle timeout remains 60 seconds. A failed replay spent about 92 seconds processing input and generated at about 8.5 tokens per second until the former 600-second request timeout. At that speed, the full output allowance needs about 17.6 minutes including input processing. These observations justify a larger finite allowance, not a guarantee of completion or a measured speedup from low reasoning. The workflow's 45-minute job limit still bounds the full review. LiteLLM's `local-model` route uses `timeout: 1200` seconds, while other routes retain the global 600-second default. Gateway streaming timeouts bound reads, not total stream duration; the client still enforces the whole-request deadline. Changing the gateway file also updates its rollout checksum; deploying it requires separate approval.

## Review flow

The agent does not post anything. It has no shell, no GitHub token, and can only delegate to the read-only `dependency-explore` subagent, because general subagents allow every tool. Its final message is the review. `scripts/renovate-review-publish.py` checks that the message has every section and a GO or NO-GO recommendation, then the workflow posts it. A run whose agent output fails this check fails without posting. If OpenCode exits with an error after a recovered provider error, the workflow still posts a valid review, and the run stays failed so the error is not hidden.

Each PR has one review comment, marked `<!-- renovate-review:sticky -->`. A new review edits that comment instead of adding another. Older comments from before this flow stay as they are.

Before starting the agent, `scripts/renovate-review-prepare.py` hashes the changed lines of the PR diff. If the sticky comment already covers that hash, the run stops early. A Renovate rebase onto a newer `main` keeps the same hash, so it does not start a new review. A new version or digest changes the hash and does.

The reviewer does not judge release age. Renovate enforces `minimumReleaseAge` with its `renovate/stability-days` status, and `internalChecksFilter: "strict"` stops Renovate from opening a PR until a version passes it. The workflow copies that status into the comment as the release age at the last run. When a later run skips the review because the diff is unchanged, it still updates that line if the status changed.

The agent reads the PR diff from its prompt and the exact reviewed commit under `review-context/`. Files in the repository root are the trusted base revision and hold the agent rules and configuration.

The `renovate-review` workflow accepts a manual `pr_number` input for replaying an existing open, same-repository Renovate PR. Run it from the trusted workflow revision; it validates the target and checks out the exact PR head under `review-context/`. A replay of an already reviewed diff stops early; set `force` to review it again.

Run the local regression checks with `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s scripts/tests -p test_renovate_review.py`. These validate the context-budget contract, the target guard, the review scripts, and the agent permission boundary, not live model quality or end-to-end completion.
