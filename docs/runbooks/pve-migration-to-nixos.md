# PVE VM Migration — native Ubuntu VM → NixOS provisioning framework

Runbook for migrating a **manually-managed native Ubuntu VM** on Proxmox VE to
the homelab's two-layer **NixOS IaC** framework (OpenTofu for the VM lifecycle +
`nixos-anywhere`/`disko` for the OS).

Throughout, **Pi-hole is used as the worked example**: the two Pi-hole DNS
resolvers (VM 102/103) were the first services migrated with this flow. The same
steps apply to any other stateless-to-lightly-stateful VM; *k3s are handled by a
follow-up runbook* (their cluster state lives in etcd, which changes the
cutover, so they're deliberately out of scope here).

## Core principle: verify what must survive

The flake declares OS and service configuration, but it does not preserve all
application data. Before migration, inventory the old VM's configuration,
secrets, records, local changes, and data. Compare them with the target flake.
Back up anything that must survive and verify that you can restore it. Do not
assume an arbitrary service or disk is disposable.

For Pi-hole, check the declared blocklists, upstream DNS servers, and local
records against the running service. Confirm access to the secrets needed by
the replacement. Decide whether query history or other local data must be
retained. A flake rebuild cannot recover data that was never declared or backed
up.

## Migration targets (Pi-hole example)

| VM  | Host       | IP             | Role                      |
| --- | ---------- | -------------- | ------------------------- |
| 102 | `pihole-1` | `192.168.1.132`| Pi-hole DNS (primary)     |
| 103 | `pihole-2` | `192.168.1.133`| Pi-hole DNS (secondary)   |

**Constraint: keep the IPs (and VM IDs) the same** so downstream consumers
(nameserver entries, HAProxy backends `pihole_1/2`, Homepage widgets) never
change.

For a different service, replace the table with that service's VM IDs/IPs and
its module.

---

## 1) Uptime strategy — keep a peer/backup running

Do not accept downtime. Before touching the target, ensure a **backup of the
service is already serving**. For Pi-hole, redundancy is built in:

- **All machines/routers configure redundant nameservers** — they list **both**
  `192.168.1.132` and `192.168.1.133`, so DNS keeps resolving if either
  Pi-hole goes down.
- Migrate **one at a time**: while VM 102 is rebuilt, `.133` still serves.
  Order: **secondary first, then primary last** (`.132` is the more commonly
  configured resolver, so keep it up until the end).

For other services with only one instance, provision the NixOS replacement on a
spare node/IP first, validate, then cut over.

---

## 2) Cutover — adopt the VM, then explicitly reinstall it

This is a destructive reinstall, not an in-place Ubuntu upgrade. Before starting,
approve a plan for the exact VM ID, Proxmox node, disks, hostname, and final IP.
Record backup locations, restore steps, and console access. Keep the peer or
replacement service working. Stop if backups, target identity, or service
continuity are not confirmed. The point of no return is disk partitioning by
`disko`; after that, rollback requires restoring a backup or rebuilding and
restoring the saved data.

1. On the management machine, start at the repository root. Confirm the target
   host is defined in the flake and in `terraform/terraform.tfvars`. Prepare
   bootstrap keys under `nixos/keys/<host>/etc/ssh/` and confirm secrets access.
   Build and upload the installer ISO as described in the
   [OpenTofu runbook](iac-terraform-opentofu-provisioning.md#iso). Use the exact
   uploaded file ID for `nixos_iso`.
2. Enter `terraform/` and initialise OpenTofu. Replace `<host>` with the flake
   hostname and `<vmid>` with the verified existing VM ID. Import adopts the
   existing VM; it does not install an OS. If it is already managed in state,
   inspect that entry instead of importing it again.

   ```bash
   cd terraform
   tofu init
   tofu import 'proxmox_virtual_environment_vm.nixos["<host>"]' <vmid>
   tofu plan
   ```

   Review every planned hardware, disk, network, and replacement change. Stop
   on unexpected destruction or a wrong target. **Do not treat import plus
   apply as a reinstall:** `provision.sh` skips a reachable installed system
   whose root mount is a block device, including Ubuntu. A successful apply
   can therefore leave Ubuntu installed.
3. With the reinstall plan approved, use the Proxmox console to attach/select
   the uploaded installer ISO and explicitly boot this VM into it. The resource
   uses disk-first boot and ignores later CDROM and boot-order changes, so
   changing `nixos_iso` alone does not force installer boot. Confirm the VM ID,
   installer environment, guest-agent IP, and root SSH access. Check that `/`
   is the installer overlay/tmpfs, not the installed block-device root. Stop
   if any check fails; do not bypass the guard.
4. From `terraform/`, review the plan again and apply with interactive approval:

   ```bash
   tofu plan
   tofu apply
   ```

   Layer 1 waits for guest SSH and invokes Layer 2 (`provision.sh`), which runs
   `nixos-anywhere` and `disko`. If an earlier apply already completed the
   `terraform_data.wait_for_guest_ssh` resource while Ubuntu was installed,
   apply alone does not rerun it. Only after the installer checks and destructive
   approval, mark that helper to run again, then review and approve apply:

   ```bash
   tofu taint 'terraform_data.wait_for_guest_ssh["<host>"]'
   tofu plan
   tofu apply
   ```

   If installation fails, stop and inspect the console and logs. Confirm the
   disk state and recovery plan before retrying. Do not assume the old Ubuntu
   system can still boot after partitioning has started.
5. Verify NixOS and the service on the configured static IP before touching the
   next VM. If checks fail, keep the peer serving and use the approved recovery
   plan. For Pi-hole, migrate `pihole-2` first, then `pihole-1`.

### Day-0 secrets

Runtime secrets are provided via **sops-nix** (encrypted in the external secrets
repo, decrypted at boot). For Pi-hole, the web/API admin password is injected
into the `pihole-ftl` service as the environment variable
`FTLCONF_webserver_api_pwhash` — so the generated `pihole.toml` stays read-only
(whether `readOnly` is on) and the password never lands in the repo.

**To add the Pi-hole password to sops:**

```bash
# 1. On any existing Pi-hole, generate the bcrypt hash of the password:
pihole setpassword        # or: pihole setpassword <secret>
# then read it back (it's stored under webserver.api.pwhash):
grep -E "pwhash" /etc/pihole/pihole.toml

# 2. Add a secret `pihole-web-pwhash` to the sops secrets repo containing the
#    env line that FTL expects:
#      FTLCONF_webserver_api_pwhash=<the-bcrypt-hash>
#    and push it (the `sops-secrets` flake input will pick it up on the next
#    `rebuild.sh --update-secrets`).
```

Then on the VM the `pihole-ftl` unit reads `/run/secrets/pihole-web-pwhash` via
`EnvironmentFile`, so no manual per-boot step is needed.

Regenerate any downstream API keys that still depend on the configured
password.

---

## 3) Verify — service answers on the new resolver

Run from the repository root. Replace `<host>` with the flake hostname and
`<ip>` with the configured static IP. Confirm `/etc/os-release` reports NixOS
and root SSH works before checking the service.

```bash
ssh root@<ip> 'cat /etc/os-release'
# Service up on the static IP (e.g. DNS)
dig @<ip> google.com +short

# Blocking/dedup logic works (e.g. blocklist domain must NOT resolve)
dig @<ip> doubleclick.net +short

# Web UI up (direct + via proxy/TLS if applicable)
curl -fsS -o /dev/null -w "%{http_code}\n" http://<ip>/admin/

# Subsequent configuration updates use rebuild, not reinstall
./nixos/scripts/rebuild.sh <host> <ip>
```

Confirm a downstream consumer that uses the *other* instance still worked while
this one was rebuilt (that's the uptime check), and that proxies/backends +
dashboards are green. Repeat the service checks after the rebuild. A successful
apply or rebuild alone does not prove service health.

---

## 4) Gotchas

- **Nix flakes only see git-tracked files** — `git add` new `nixos/hosts/<name>`
  dirs before `nix build`/`eval`, or you hit *"Path ... is not tracked by Git"*.
- **`nodes` map must match reality** — `tofu import` by VM ID and confirm
  `node` with `qm config <id>`, or OpenTofu duplicates the VM.
- **App-specific conflicts** — e.g. `services.pihole-ftl` conflicts with
  `services.dnsmasq`; check the module's assertions before importing it.
- **Web UI changes don't persist** — NixOS modules often default to read-only
  config; change the flake and rebuild instead of click-saving in the GUI.
