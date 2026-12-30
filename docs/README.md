# Documentation Index

Use this index for navigation and document status. **Configured** describes Git declarations, **historical** records an earlier state, and **live-verified** requires dated checks against a specific target and revision. Inclusion here does not mean a procedure has been executed or that a service has backup or restore coverage.

## Service Standards

- [service-manifest-standard.md](service-manifest-standard.md) — Intended service layout, aggregate selection, namespace ownership, configuration, and backup decisions; older manifests can differ.
- [runbooks/add-service.md](runbooks/add-service.md) — New-service lifecycle: local checks first, then separately approved rollout and rollback.
- [../.github/expiring-credentials.toml](../.github/expiring-credentials.toml) — Inventory of expiring credentials (robot accounts, SAS tokens). A daily workflow opens a GitHub issue 30 days before each expires; add an entry whenever you create a time-limited credential and update `expires` when you renew it.

## Infrastructure & Architecture

- [homelab-architecture/](homelab-architecture/) — Homelab architecture diagrams and images (`homelab-diagram.dot`, `homelab-diagram.svg`, `server-rack.jpg`)

### Diagram-as-Code Workflow

Architecture diagrams are authored as Graphviz `.dot` files and rendered to SVG. The pre-commit hook in `tools/hooks/pre-commit` automates this — install it once after cloning:

```bash
bash tools/install-hooks.sh
```

Then any staged `.dot` file is automatically re-rendered to SVG on commit. Requires `dot` (Graphviz) in your PATH — provided by `nix develop`.

## Runbooks

- [runbooks/authentik-service-onboarding.md](runbooks/authentik-service-onboarding.md) — Onboarding services with native OIDC or Traefik Forward auth
- [runbooks/hermes-dashboard.md](runbooks/hermes-dashboard.md) — Hermes Dashboard access, Authentik setup, and verification
- [runbooks/cnpg-operator-adoption.md](runbooks/cnpg-operator-adoption.md) — Historical adoption record and version-specific upgrade guidance; check current configured and live versions before use
- [runbooks/cnpg-recovery-readiness.md](runbooks/cnpg-recovery-readiness.md) — Prepare a database-specific replacement, verification and cutover review package; not an executable restore procedure
- [runbooks/homelab-shutdown-startup.md](runbooks/homelab-shutdown-startup.md) — Whole-homelab planned shutdown and startup sequence with live-state safety gates
- [runbooks/cluster-recovery.md](runbooks/cluster-recovery.md) — Recovery flow with Authentik gates and a CNPG stop boundary; requires a separate approved database recovery/cutover plan, not a validated end-to-end restore
- [runbooks/cluster-migration-k3s-to-talos.md](runbooks/cluster-migration-k3s-to-talos.md) — Talos migration planning/reference procedure, not evidence that the configured K3s platform was migrated; recheck prerequisites and recovery gates
- [manifest-validation.md](manifest-validation.md) — CI scope, direct-manifest regression policy and remaining validation limits
- [runbooks/workflows-testing-validation.md](runbooks/workflows-testing-validation.md) — Testing & Validation procedures for PR branches in-cluster via FluxCD
- [runbooks/authentik-sso.md](runbooks/authentik-sso.md) — Authentik sign-in, first administrator setup, backup verification, and access management
- [runbooks/remote-browser.md](runbooks/remote-browser.md) — Remote browser profile cutover, access, and rollback
- [runbooks/langfuse.md](runbooks/langfuse.md) — Langfuse prerequisites, rollout checks, and backup coverage
- [runbooks/factory.md](runbooks/factory.md) — Factory trial prerequisites, client address fix, rollout checks and Worker
- [runbooks/factory-worker.md](runbooks/factory-worker.md) — Factory's Workers on `lhs-desktop` and the Mac mini: setup, secrets, updates, a new machine
- [runbooks/iac-terraform-opentofu-provisioning.md](runbooks/iac-terraform-opentofu-provisioning.md) — Terraform/OpenTofu provisioning of NixOS VMs on Proxmox
- [runbooks/iac-nixos-configurations.md](runbooks/iac-nixos-configurations.md) — Build NixOS host configurations and installer images, install systems and update hosts
- [runbooks/k3s-cilium-cleanup.md](runbooks/k3s-cilium-cleanup.md) — Remaining host cleanup, Flux retirement order, and recovery gates
- [runbooks/k3s-cilium-acceptance-tests.md](runbooks/k3s-cilium-acceptance-tests.md) — Cross-node connectivity and allowed/denied Mini-QR checks
- [runbooks/technitium-dns-cluster.md](runbooks/technitium-dns-cluster.md) — Technitium DNS cluster bootstrap, restricted access, client resolver behavior, and recovery
- [runbooks/monitoring-alert-diagnosis.md](runbooks/monitoring-alert-diagnosis.md) — Read-only alert triage and escalation; does not authorize live changes.
