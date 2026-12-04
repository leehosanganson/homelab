# Renovate review

The dependency reviewer performs open-ended local inspection and external research. Automatic compaction lets it continue without a step or research-count cap. The workflow pins OpenCode 1.19.6 so the context-budget calculation remains reproducible.

For the local model's 65,536-token server context, `limit.input: 60000` and `compaction.reserved: 16384` trigger compaction at 43,616 tokens in this runtime. This leaves room for the largest observed tool-result growth plus the configured 8,192-token output allowance. The allowance includes reasoning tokens; a live replay exhausted the former 4,096-token allowance and stopped before delivery. Increasing the reserve by the same amount preserves the observed context-growth safety margin. It is not a guarantee against arbitrarily large tool results. These shared settings also affect other local-model agents.

The `renovate-review` workflow accepts a manual `pr_number` input for replaying an existing open, same-repository Renovate PR. Run it from the trusted workflow revision; it validates the target and checks out the exact PR head under `review-context/`. Agent rules and configuration remain in the trusted checkout. A replay performs a real review and can post another summary comment, so do not launch duplicate runs for the same PR.

Measure workflow completion and comment delivery separately. A NO-GO recommendation is a completed review, not an execution failure. A comment posted after a recovered provider error can still accompany OpenCode exit code 1; do not hide that error or count it as a clean execution. Compare results by workflow revision, target commit, model, and runtime version. Historical connection-refused failures are a separate category from context-limit failures.

Run the local regression checks with `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s scripts/tests -p test_renovate_review.py`. These validate the context-budget contract and target guard, not live model quality or end-to-end completion.
