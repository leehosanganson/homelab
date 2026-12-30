# Factory Workers

Factory's Workers run the agents on two computers: `lhs-desktop`, and a virtual machine on the Mac mini. The Controller they connect to is in [factory.md](factory.md).

Their shared setup is a small flake of its own, [`nixos/factory-worker`](../../nixos/factory-worker). The `nix-config` repository imports it and keeps only what belongs to one computer: secrets, limits, and starting the virtual machine on the Mac. Paths below that start with `hosts/` are in `nix-config`.

| Part | Where |
| --- | --- |
| Agents, tools, instructions, sandbox and the way to the AI gateway | `nixos/factory-worker/worker.nix` |
| Keeping only the Factory program new (`lhs-desktop`) | `nixos/factory-worker/self-update.nix` |
| The virtual machine and its updates | `nixos/factory-worker/vm/` |

## Linux desktop

`hosts/lhs-desktop/factory-worker.nix` runs one job at a time. On the desktop the system-wide agent settings are mounted only inside the Worker service. The host sandbox does not isolate agents from the network. The desktop does not have the virtual machine's outbound network restrictions.

Run `./rebuild.sh` in `nix-config`. It takes the newest `nixos/factory-worker` and `dotfiles` first, so a change here needs no change there. System sops-nix uses the desktop's existing age identity to install `factory-remote-worker-secret`, `anthropic-oat` and `litellm-pi-api-key`. Only HAProxy gets the gateway key among these services. The Worker contacts the Controller directly over HTTPS. No incoming port is needed. The Worker then keeps its own Factory program up to date (`systemctl status factory-worker-update`); the desktop itself changes only with a rebuild.

On first start, `factory-worker-tls` creates a separate client identity. Have the ingress administrator add **only** `/var/lib/factory-worker-tls/client.crt` to the trusted client certificates for `factory-worker.homelab.leehosanganson.dev`, keeping the Mac's trust. Until then the desktop cannot connect. Never send `client.key`. Renew before the certificate expires (one year). See Factory's `docs/features/kubernetes.md`, “A certificate for the Worker”.

Check `systemctl status factory-worker-main haproxy`, `journalctl -u factory-worker-main -b` and the `lhs-desktop` entry in Factory. Transport errors retry. After sleep, power loss or a restart check the interrupted job before retrying it; Factory does not automatically replay it. Rebuild between jobs, because a rebuild can restart the Worker.

Monitor `df -h /var/lib/factory-worker`. Weekly Nix garbage collection and Docker pruning do not remove Worker data. Factory `1d43a81` predates automatic cleanup of finished ticket workspaces. If space runs low, stop the Worker between jobs, back up its state and remove only confirmed obsolete workspaces or caches. Preserve projects and active sessions. To undo the switch immediately use `sudo nixos-rebuild switch --rollback`; remove the desktop certificate from ingress trust if retiring the machine. Rollback does not erase state or the client identity.

## Mac mini

`mac-mini` runs a small Linux virtual machine, `factory-vm`, in which [Factory](https://github.com/leehosanganson/factory) lets AI agents work. Factory's sandbox needs Linux, and on macOS itself an agent could read the owner's files and keys.

| Part | Where |
| --- | --- |
| Start the machine at login and keep it running | `hosts/mac-mini/factory-worker.nix`, `hosts/mac-mini/factory-vm.yaml` |
| Skills, sub-agents and instructions for Claude | `ai/.config/ai` in the `dotfiles` repository |
| The Claude token | `anthropic-oat` in sops |
| Pi's list of models | `pi/.pi/agent/models.json` in the `dotfiles` repository |
| The key of the AI gateway for Pi | `litellm-pi-api-key` in sops |

## Secrets

The Mac decrypts `anthropic-oat` and `litellm-pi-api-key` and sends only these two values into the machine, at login and then every hour. The age key never enters the machine. After changing one, run `./rebuild.sh --update-secrets` in `nix-config` on the Mac.

Agents see the Claude token, because Claude Code needs it. They never see the gateway key: Pi asks HAProxy inside the machine, and HAProxy adds the key. It passes on only `/v1/chat/completions`, `/v1/responses` and `/v1/models`. Every agent on the machine can use the gateway this way, so set a spending limit on that key in the gateway.

The Worker's own Factory credentials were put in `/var/lib/factory-worker-secret` inside the machine by hand. A rebuild does not touch them; a new machine needs them again.

## Updates

Every ten minutes the machine looks for a new commit on `main` of this repository and of `dotfiles`, and for a new Factory `dev` build. It builds first, waits until no agent is working, switches, and goes back if the Worker does not stay up. So a change to `nixos/factory-worker/` reaches it by itself after the merge; a change to `hosts/mac-mini/` needs `./rebuild.sh` on the Mac.

A switch on the Mac restarts the machine only when `launchd` sees a change in how it is started. That stops a working agent, so do it when none works. A new version of Lima is used from the next start on.

## A new machine

When `~/factory-vm/state/factory` is gone, the Mac creates a machine from a plain image. Then:

1. On the Mac, remove `~/factory-vm/known_hosts` and run `ssh-keygen -R '[127.0.0.1]:60022'`, because the new machine has a new key.
2. The plain image does not know our SSH keys yet. Sign in with `LIMA_HOME=~/factory-vm/state limactl shell factory` and run `sudo nixos-rebuild switch --flake 'github:leehosanganson/homelab?dir=nixos/factory-worker#factory-vm'`.
3. Put `client.crt`, `client.key` and `shared` back in `/var/lib/factory-worker-secret`, owned by `factory-worker` and with mode 400.
4. On the Mac, run `factory-send-secrets`.

## Look inside

On the Mac: `ssh -p 60022 127.0.0.1`, then `systemctl status factory-worker-main factory-update`. The Mac's own logs are `~/factory-vm/vm.log` and `~/factory-vm/secrets.log`.
