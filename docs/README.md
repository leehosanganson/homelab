# Documentation Index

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
- [runbooks/cnpg-operator-adoption.md](runbooks/cnpg-operator-adoption.md) — Checklist for adopting the CloudNativePG operator into Flux
- [runbooks/cnpg-recovery-readiness.md](runbooks/cnpg-recovery-readiness.md) — Prepare a database-specific replacement, verification and cutover review package; not an executable restore procedure
- [runbooks/homelab-shutdown-startup.md](runbooks/homelab-shutdown-startup.md) — Whole-homelab planned shutdown and startup sequence with live-state safety gates
- [runbooks/cluster-recovery.md](runbooks/cluster-recovery.md) — Full-cluster recovery flow (Flux bootstrap, Velero restore, CNPG recovery)
- [runbooks/cluster-migration-k3s-to-talos.md](runbooks/cluster-migration-k3s-to-talos.md) — End-to-end migration flow from K3s to Talos (preflight, restore, cutover, rollback)
- [runbooks/workflows-testing-validation.md](runbooks/workflows-testing-validation.md) — Testing & Validation procedures for PR branches in-cluster via FluxCD
- [runbooks/authentik-sso.md](runbooks/authentik-sso.md) — Authentik sign-in, first administrator setup, backup verification, and access management
- [runbooks/remote-browser.md](runbooks/remote-browser.md) — Remote browser profile cutover, access, and rollback
- [runbooks/iac-terraform-opentofu-provisioning.md](runbooks/iac-terraform-opentofu-provisioning.md) — Terraform/OpenTofu provisioning of NixOS VMs on Proxmox
- [runbooks/iac-nixos-configurations.md](runbooks/iac-nixos-configurations.md) — NixOS configurations, provisioning and rebuilding VMs
- [runbooks/k3s-cilium-cleanup.md](runbooks/k3s-cilium-cleanup.md) — Remaining host cleanup, Flux retirement order, and recovery gates
- [runbooks/k3s-cilium-acceptance-tests.md](runbooks/k3s-cilium-acceptance-tests.md) — Cross-node connectivity and allowed/denied Mini-QR checks
- [runbooks/pve-migration-to-nixos.md](runbooks/pve-migration-to-nixos.md) — Migrating native Ubuntu PVE VMs to the NixOS IaC framework (stateless teardown/rebuild, peer-redundancy uptime; Pi-hole as the worked example)
- [runbooks/technitium-dns-cluster.md](runbooks/technitium-dns-cluster.md) — Technitium DNS cluster bootstrap, restricted access, client resolver behavior, and recovery
