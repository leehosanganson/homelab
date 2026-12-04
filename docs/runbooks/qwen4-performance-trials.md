# Test Qwen4 performance without reducing context

Use this procedure to compare CPU instructions, prompt batch size, and MTP speculative decoding while retaining the current 65,536-token single-slot contract. Physical batch 128 is now the production default after same-context trials: five warm 42,616-input-token requests with 32 output tokens, seed 42, temperature zero, and prefix reuse disabled had median total times of 150.8 seconds versus 376.7 seconds at batch 32. This synthetic prompt-heavy result does not establish a universal generation speedup. MTP was slower on the matched medium workload and remains disabled. The procedures below describe the original batch-32 comparison; MTP overlays explicitly retain that historical control, and the batch-128 trial path is a compatibility alias for default. The trial overlays are not referenced by production. They render the same resource identities, ingress, secrets, and storage as production: they are **not isolated environments** and must not be applied alongside the live service.

## Plan and acceptance criteria

The ordered slices are CPU preflight and owner-approved activation, batch 64 then 128, and MTP preparation then activation. Compare each candidate with its immediate recorded baseline; do not combine unmeasured changes. Keep model checksum, context 65536, one slot, sampling, output budget, and client timeouts fixed. Local acceptance means CPU preflight fixtures pass, batch renders differ only in physical batch size, the draft downloader verifies before publication, production renders stay unchanged, and all existing model contracts pass. Live acceptance additionally requires repeated speed measurements, unchanged context, no memory failures, correct tool calls, and acceptable answer quality.

## Prerequisites and approval boundaries

Follow [testing and validation](workflows-testing-validation.md) before any live trial. Record the candidate commit and rendered diff. Require an approved isolated target with separate source/storage/routes, or a reviewed service-scoped production Git change and authorized merge. Do not switch the shared Flux source, directly patch the managed Deployment, mount production storage in a second server, or assume a trial overlay name provides isolation. Rendering an overlay does not apply it.

The CPU trial requires explicit maintenance approval covering all workloads on the GPU VM, the infrastructure owner, current VM configuration, backups/recovery, shutdown/startup, and rollback. The VM is not in this repository's OpenTofu node map or inspected state. Do not turn on the global `use_host_instruction` switch, add an incomplete VM definition, import the VM blindly, or use `nixos-anywhere`. Resolve the authoritative VM configuration owner before any mutation.

## 1. CPU preflight

Read-only inspection on 2026-12-04 identified VM 131, `k3s-gpu-01`, on `pve03`; recheck identity before use. Its configured CPU was `x86-64-v2-AES`, eight cores and 20480 MiB RAM, with no pending CPU change. The physical host was an AMD Ryzen 7 5700X exposing AVX, AVX2, F16C, and FMA. Guest flags lacked those instructions. The service used eight threads and had no CPU quota or throttling. The earlier README RAM figure is historical, not current live capacity.

1. From the repository root, save host and guest `/proc/cpuinfo` to an operator-owned scratch directory. For the inspected environment, `ssh root@pve03.home.lab 'grep -E "^(processor|flags)" /proc/cpuinfo'` reads host flags; `kubectl exec -n llm deploy/llama-cpp -c llama-cpp -- grep -E '^(processor|flags)' /proc/cpuinfo` reads guest flags. Use the approved explicit Kubernetes context. Do not store these snapshots in Git.
2. Run `python3 scripts/qwen4-cpu-preflight.py --host-cpuinfo <host-file> --guest-cpuinfo <guest-file>`. Exit 1 reports missing instructions; exit 2 is invalid input. All CPU flag sets are intersected, so one incompatible CPU cannot hide behind the first entry.
3. Have the VM owner prepare a change limited to this VM using its authoritative management path. Prefer `host` only if migration constraints permit; a compatible modern baseline exposing the required instructions is an alternative. Review the exact configuration diff and previous CPU value. This runbook intentionally does not prescribe an unmanaged `qm set` shortcut.
4. After separately approved shutdown/startup, confirm node readiness, GPU availability, all affected workloads, and guest CPU flags. Confirm the loaded llama.cpp backend uses the exposed instructions. Do not claim success solely from flags. Reconfirm context 65536 and record tensor placement, host/GPU memory, and baseline measurements.
5. Stop for node/GPU failures, unrelated workload damage, or no optimized backend. The VM owner restores only the captured CPU configuration through the same authorized path and performs the approved shutdown/startup. Verify the full node, not only the model pod. Do not reinstall the guest.

## 2. Batch trials

1. Render `kustomize build kubernetes/apps/llama.cpp/overlays/trial-batch-64` and then `trial-batch-128`. The default is now `-ub 128`; the batch-64 overlay changes only that value to 64, and the batch-128 overlay is a compatibility alias for default. For a new comparison against the historical batch-32 control, prepare a separately reviewed override. The JSON patch tests the old value before replacing it, and automated tests compare the complete resource set. The logical batch remains 512.
2. Select one candidate through the approved deployment path, never by applying these production-identity overlays as an isolated service. Record actual allocations: larger batches can cause automatic fitting to move target weights back to CPU. Verify the context and one slot again.
3. Compare prompt processing and generation separately. If memory failures, startup failures, worse placement, or slower total tasks occur, restore the recorded baseline through the approved Git delivery path. Keep CPU settings fixed throughout these comparisons.

## 3. MTP preparation and trial

The Q4_0 sidecar pin is `ggml-org/Qwen4-35B-A3B-GGUF`, revision `06c1bf24df22f0045948928730f4ac8169a81f30`, file `mtp-Qwen4-35B-A3B-Q4_0.gguf`, SHA-256 `8dd9648352fd1f95c83998acac8850aa993dc24ced00209708212c1aa08a35a1`, size 1069870752 bytes. These values came from the publisher's file metadata, not a completed local artifact download. The existing target model and checksum remain unchanged. The current publisher uses split target files; do not replace the pinned single-file target as part of this trial.

The pinned engine commit `59b716523` has Qwen4-specific MTP code in `src/models/qwen4exp.cpp`: `nextn_flags` supports a sidecar, `build_arch_graph` selects the MTP decoder graph, the MTP graph requires one NextN block, and the target exposes the HC-wide hidden state. This is stronger evidence than generic `--help` flags but does not prove this artifact pair loads or produces valid output. Draft and target metadata/hidden widths, cache support, startup memory, and tool behavior remain live gates.

1. Render `kustomize build kubernetes/apps/llama.cpp/overlays/trial-mtp-prepare`. It adds a non-root, checksum-verifying downloader and does not enable speculation. It writes only the named sidecar and its partial file. Existing corrupt final files block startup and are preserved. The preparation still causes a rollout/download if selected; it is not a read-only command when applied.
2. Confirm enough storage and an approved test target before download. A failed checksum must not be bypassed. Do not delete or overwrite the target model or shared storage as recovery.
3. Render `kustomize build kubernetes/apps/llama.cpp/overlays/trial-mtp`. It adds only `--spec-type draft-mtp --spec-draft-model /models/mtp-Qwen4-35B-A3B-Q4_0.gguf` on top of preparation. It retains baseline batch 32, not the batch trials. Activate only through the reviewed path after approving the memory and compatibility experiment.
4. Require successful draft/target loading, matching hidden-state dimensions, exact context 65536, Q4 cache support, sufficient GPU/host headroom, streamed output, tool-call correctness, and acceptance-rate observations. Draft memory can displace target weights and make generation slower. The approximately 1.07 GB file size is not the runtime memory requirement.
5. Reject the candidate on startup/cache errors, memory pressure, invalid tools, quality regressions, or no repeatable total-time improvement. Restore the recorded non-speculative configuration through the approved Git path. Leave verified cached sidecar data in place; deletion is not required for rollback. No image upgrade or target replacement is implicitly authorized.

## 4. Comparable measurements and completion

Use identical fixed prompts for short text, coding/tool continuations, and roughly 40k-token inputs within the existing output budget. Perform at least five warm repetitions, document cold-start observations separately, and never drop caches on the shared host. Record model/image pins, actual placement, CPU flags/backend, batch settings, context, reasoning settings, host/GPU memory, queue delay, time to first token, prompt and generation rates, total time, longest stream gap, draft acceptance, and request-correlated CPU/GPU/I/O/memory pressure. Keep raw prompts/output private when needed.

A faster tiny request does not establish long-context or agent quality. Retain only a repeatable end-to-end improvement with no context reduction and acceptable tool/answer quality. Record rejected candidates as well. Until these live gates pass, report the work as locally validated trial preparation, not a proven speedup.

## Local checks and references

Run `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s scripts/tests -p 'test_qwen4*.py'`, render all four trial overlays and production, and inspect the production render against the base commit. The model tests execute fake-network downloader cases for both target and sidecar. No live inference or CPU configuration change is part of these checks.

- [Proxmox CPU types and migration](https://pve.proxmox.com/pve-docs/qm.1.html#_cpu_type)
- [Publisher artifact metadata](https://huggingface.co/api/models/ggml-org/Qwen4-35B-A3B-GGUF/revision/06c1bf24df22f0045948928730f4ac8169a81f30?blobs=true)
- [Pinned Qwen4 graph implementation](https://github.com/ggml-org/llama.cpp/blob/59b716523/src/models/qwen4exp.cpp)
- [Pinned speculation driver](https://github.com/ggml-org/llama.cpp/blob/59b716523/common/speculative.cpp)
- [Service contracts](../../kubernetes/apps/llama.cpp/README.md)
