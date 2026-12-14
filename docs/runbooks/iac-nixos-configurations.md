# Infrastructure as Code (IaC) — NixOS Configurations

Use this guide to define and build a NixOS VM configuration, build the installer ISO, install the system, and update an installed host. For Proxmox access, ISO upload, VM hardware and OpenTofu setup, use the [provisioning guide](iac-terraform-opentofu-provisioning.md). This is not a migration procedure for existing Ubuntu VMs.

## Overview

The entire homelab is provisioned using a two-layer, fully declarative IaC approach:

- **Layer 1 — VM Lifecycle (OpenTofu):** OpenTofu manages the virtual hardware boundary of each NixOS VM on Proxmox — CPU, memory, disk, and network configuration. It starts new VMs (`started = true`), waits for guest SSH, then invokes Layer 2 through `nixos/scripts/provision.sh`. See [iac-terraform-opentofu-provisioning.md](./iac-terraform-opentofu-provisioning.md) for the full Terraform provisioning guide.
- **Layer 2 — OS & Configuration (NixOS):** Host configuration lives in [`nixos/`](../../nixos/) as a Nix Flake. Initial installation and explicit reinstallation use `nixos-anywhere` + `disko`; installed-host updates use `nixos/scripts/rebuild.sh`. Every change is declarative and reproducible.

## Directory Structure

```
nixos/
├── flake.nix          # Main flake entry point
├── flake.lock
├── hosts/             # Per-VM host configurations
│   ├── haproxy-{1,2,3}/
│   └── ...
├── keys/              # Pre-generated SSH host keys for sops-nix Day-0 bootstrap
│   └── <hostname>/etc/ssh/
├── modules/           # Reusable NixOS modules
│   ├── sops-bootstrap.nix
│   ├── haproxy.nix
│   └── ...
└── scripts/           # Provisioning and bootstrap scripts
    ├── provision.sh
    └── rebuild.sh
```

## Prerequisites

- **Nix with flakes enabled** — the `nix` CLI must have `experimental-features = nix-command flakes` set.
- **nixos-anywhere available** — either in your PATH or invoked via `nix run`.
- **Root SSH access to the Proxmox nodes** — required for uploading the installer ISO. Separate root SSH access to the target VM is required for installation and rebuilds.
- **sops age keys** — the age private key for decrypting secrets must be available locally; the corresponding public key must already be registered as a recipient in the GitHub Repository.

---

## Usage

### Build the host configuration and installer

Choose the exact hostname declared under `nixosConfigurations` in `nixos/flake.nix`. For a new host, add its configuration under `nixos/hosts/`, declare it in the flake, and review its disk layout, network settings, services, root SSH access and secret inputs. The hostname must match the OpenTofu `nodes` key. Add new source files to Git so the flake can see them; never add private keys.

From the repository root, replace `<hostname>` with that declared hostname:

```bash
nix flake check ./nixos --no-build --no-write-lock-file
nix build './nixos#nixosConfigurations.<hostname>.config.system.build.toplevel' --no-link --no-write-lock-file
nix build ./nixos#packages.x86_64-linux.installer --no-write-lock-file
# Installer output: result/iso/nixos-minimal-*.iso
```

These commands check and build artifacts locally. They do not create a VM, partition a disk, activate a configuration or prove that its services work. Building needs access to the private flake input described below. Upload the exact ISO using the [OpenTofu preparation steps](iac-terraform-opentofu-provisioning.md#upload-to-proxmox), then review the VM plan before installation.

### 1. Provisioning

Provisioning is driven by the Terraform/OpenTofu module, which calls `nixos/scripts/provision.sh` to apply the flake onto each VM via `nixos-anywhere`.

Manual provisioning is only for an approved initial install or destructive reinstall. Confirm the exact VM, target disks, backups, and service recovery plan before proceeding. Explicitly boot the target into the installer ISO and verify its identity and root mount. The script skips a target whose `/` is on a block device, including installed Ubuntu; this is not a migration or update. An SSH detection failure falls through to provisioning, so the guard is not a substitute for these checks. Stop if the target or boot state is uncertain.

Run from the repository root; replace `<hostname>` with the flake host name and `<target-ip>` with the verified installer IP:

```bash
./nixos/scripts/provision.sh <hostname> <target-ip>
```

#### SSH Host Keys (Day-0 Bootstrap)

Before running `provision.sh`, pre-generate an SSH host key pair and place it under `nixos/keys/<hostname>/etc/ssh/`. `nixos-anywhere` will inject these into the installer VM so that:

1. The target VM has its host keys ready on first boot.
2. With the required `bootstrap-vm` private key included in that directory, sops-nix can decrypt secrets immediately via the [`sops-bootstrap.nix`](../../nixos/modules/sops-bootstrap.nix) module, which points `age.sshKeyPaths` at `/etc/ssh/bootstrap-vm` (copied from the supplied key directory by `provision.sh`; the script does not generate or rename keys).

### 2. Rebuilding

For an installed host, run from the repository root. Use the flake hostname and the host's configured static IP, not its old installer DHCP address. Verify the intended host and root SSH access first. After activation, confirm SSH and the expected services still work; stop the rollout if either check fails. Do not use `provision.sh` for updates.

```bash
./nixos/scripts/rebuild.sh <hostname> <target-ip>
```

To intentionally pull the latest secrets revision before deploying, pass the optional flag. This changes `nixos/flake.lock`; review that change:

```bash
./nixos/scripts/rebuild.sh --update-secrets <hostname> <target-ip>
```

### Cilium host identity compatibility

The shared K3s module declares an IPv4 `mangle OUTPUT` rule for traffic leaving through `cilium_host`. It applies Cilium's host mark (`0xc00/0xf00`) before the filter table, retaining Cilium's proxy, encryption, and overlay mark exclusions. This avoids a dual-provider ordering conflict: kube-router's local-node `ACCEPT` can end filter processing before `CILIUM_OUTPUT` marks the packet, so Cilium later treats the host probe as `world` and denies it. The compatibility rule does not accept traffic, change either policy engine, or affect forwarded Pod traffic. Its add/check and stop commands manage only this exact rule. Recheck the mark values against the installed Cilium version when upgrading; the exclusions follow Cilium 1.20.5's `pkg/datapath/iptables/iptables.go`.

This candidate is not yet rollout-verified. Validate it locally with `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s nixos/scripts -p test_k3s_cilium_host_mark.py` and `nix flake check ./nixos --no-build --no-write-lock-file`. These checks evaluate configuration and translate the rule; they do not prove live packet delivery. Host activation still requires an approved staged rollout through `nixos/scripts/rebuild.sh`. This module covers only the NixOS nodes, not the Ubuntu GPU node. A rollout must verify ordinary unmarked node-to-Pod health requests, stable controller restart counts, source artifact downloads, Flux reconciliation, and allowed and denied application paths before proceeding. No K3s policy-chain deletion or policy-engine retirement is part of this repair.

### K3s NetworkPolicy enforcement

K3s embeds kube-router's NetworkPolicy controller. The shared K3s module turns off `security.lockKernelModules` on K3s nodes, so the kernel loads the ipset, iptables-extension, nftables-expression, overlay-tunnel, and filesystem modules that K3s, Cilium, kube-router, and the CSI drivers request. It preloads only modules that must exist before first use (`overlay`, `br_netfilter`, `nf_conntrack`, `tun`) and blocks on-demand loading of rarely used protocols listed in `boot.blacklistedKernelModules`. Other hosts keep the lock from the hardening module. The kernel's lock cannot be undone while running: a node switched from a locked configuration stays locked until it reboots. If a K3s workload needs a blocked protocol, remove it from that list in a reviewed change. A Ready `NetworkPolicy` object does not prove enforcement: if the K3s log reports a network-policy controller startup or iptables sync error, treat all policies on that node as unenforced until the node configuration is corrected and verified.

After any change to these kernel settings, use the staged NixOS host rollout process. Before a host reboot, cordon and drain that node; respect PodDisruptionBudgets and stop if eviction is blocked rather than forcing it. Reboot only one node at a time, then verify its workloads recover before proceeding to another node. Do not restart K3s or reboot multiple cluster nodes together. Verify the K3s log reports the network-policy controller started and its policy sync succeeds, then test both an allowed source and a denied source against the selected workload before relying on policy isolation. Nodes not managed by this NixOS flake need equivalent prerequisites and separate verification; this procedure does not configure them.

### K3s control-plane timeouts

The K3s servers keep etcd on shared consumer NVMe drives, where a disk sync can stall for several seconds while other VMs write heavily. With upstream defaults, each stall changed the etcd leader, and a missed lease renewal made the whole K3s process exit, which also restarted that server's API server and etcd member. The shared K3s module therefore sets, on servers only, an etcd heartbeat of 500 ms with a 5 s election timeout; a 60 s lease, 40 s renew deadline, and 5 s retry period for the controller manager, cloud controller manager, and scheduler; and `CATTLE_ELECTION_*` values of 90 s, 60 s, and 5 s for K3s's own controllers. The cost is slower failover: a dead leader is replaced after up to 60 s (90 s for K3s's controllers), and etcd takes up to 5 s to detect a lost leader. Changing these settings restarts K3s, so roll them out one server at a time with the automatic-upgrade timers stopped on the other servers, and confirm etcd health and the new flags in the K3s command line before moving to the next server. While the rollout is in progress the members run different heartbeat and election values; etcd tolerates this, but finish the rollout rather than leave the cluster mixed.

---

## Secrets & SOPS

Each host imports [`sops-bootstrap.nix`](../../nixos/modules/sops-bootstrap.nix) which configures sops-nix to use the bootstrap SSH key injected during provisioning. This eliminates per-host key management — all hosts share the same Day-0 decryption capability.

Encrypted secrets are stored in the external repository and referenced by each host's NixOS configuration via `defaultSopsFile`.

### Private flake input access

The NixOS flake includes the private `sops-secrets` Git repository as an input. Automatic upgrades use `/etc/ssh/bootstrap-vm` as the SSH identity for Git fetches by the `nixos-upgrade` service. This private key must be present and usable by root, and its associated GitHub account must have read access to the private `sops-secrets` repository. Provision and manage the private key outside this repository; do not store credentials here. Public read access to the `homelab` repository is also required.

The service accepts GitHub's ED25519 host key only. NixOS pins the key in `/etc/ssh/ssh_known_hosts` with fingerprint `SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU`; host-key checking is strict, and per-user known-host files are not used. If GitHub rotates this key, upgrades fail closed until the pin is updated after verifying the new key.

### Automatic upgrades

Each configured NixOS host uses the built-in `system.autoUpgrade` service to pull and switch to the `main` branch configuration for its own hostname from the `nixos/` flake directory in the public `homelab` repository. The service runs hourly, with a randomized delay of up to 15 minutes to spread builds across hosts. It uses the committed `flake.lock` and does not automatically reboot. A host switches to the new configuration only after its build succeeds.

---

## CPU Configuration

By default, VMs use `x86-64-v3` as the CPU type in Terraform to balance portability across Proxmox nodes with modern instruction support.

To expose host CPU instructions directly (useful for specific AI workloads), set `use_host_instruction = true` in `terraform/terraform.tfvars`. The default is `false`.
