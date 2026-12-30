# Factory trial

[Factory](https://github.com/leehosanganson/factory) is a team workplace where coding agents work as teammates. This is a trial at `https://factory.homelab.leehosanganson.dev`. The Controller, UI and database run in this cluster. The Worker, where agents run, is on another machine. This page describes the configured state in Git; it is not evidence of a live rollout.

The manifests come from Factory's own repository. `kubernetes/apps/factory` adds the address, secrets, image versions, storage class and a CloudNativePG database. There is **no backup**: the namespace is not in the Velero schedule and `factory-db` has no Barman store. The `backups: enabled` label does not change that. Both volumes are kept on the NAS if they are deleted.

## How Factory stays up to date

Factory publishes images with the tag `dev` after every change on its main branch that passed its checks. Renovate has its own job for Factory, `renovate-factory`, which looks for a new one every 3 minutes and opens one pull request, `renovate-factory/factory-dev`. It moves the two image digests in `overlays/default/kustomization.yaml` and the Factory commit in `base/kustomization.yaml`, and merges on the next run after the checks here pass. The usual Renovate job runs every 6 hours, and an update merges only on a run that finds no newer one, which is too slow for Factory. Flux then applies it. The commit is always one that passed Factory's checks. It can be a little newer than the images when changes follow each other quickly, because `dev` then waits for the newest one.

The Controller restarts with every update. An agent at work keeps working and reports when the Controller is back.

- **Stop the updates:** set `"enabled": false` in the Factory rule of `kubernetes/infra/renovate/overlays/default/factory.json`.
- **Go back:** stop the updates, then revert the update's commit. An older Factory may refuse a database that a newer one changed, and there is no backup.
- **Update less often:** replace `dev` with `nightly`. That tag moves once a day.

## Secrets

These were made on 2026-12-25.

| Key Vault secret | Value |
| --- | --- |
| `factory-admin-password` | `openssl rand -hex 32`. The password of `admin`, used on the first start only |
| `factory-api-key` | `openssl rand -hex 32` |
| `factory-model-key-secret` | `openssl rand -hex 32`. Never change it: saved AI keys cannot be read without it |
| `factory-operator-token` | `openssl rand -hex 32` |
| `factory-github-client-secret` | From the GitHub OAuth app of Factory |
| `factory-google-client-secret` | From the Google OAuth client of Factory |
| `factory-authentik-client-secret` | `openssl rand -hex 32`. Authentik and Factory both read it |
| `factory-db-password` | `openssl rand -hex 32` |
| `factory-remote-worker-secret` | `openssl rand -hex 32`. The Worker holds the same value |

Never make `factory-model-key-secret` again.

## Sign-in with Authentik

`kubernetes/infra/authentik/overlays/default/blueprint-factory.yaml` makes the provider and the application `factory` in Authentik, and gives access to the group `homelab-allowlist` only. Authentik applies the file again when it changes and about every hour, so a change made by hand to those settings does not last. Add people to the group in the admin interface.

The callback address is `https://factory.homelab.leehosanganson.dev/ui/sign-in/oidc/callback`. To roll back, remove the file and its lines in `kustomization.yaml` and `values.yaml`, then delete the application and the provider `Factory` in Authentik: removing the file does not delete them. Signing in to Factory with a password keeps working.

## The Worker's entrance

The Worker has its own address, `https://factory-worker.homelab.leehosanganson.dev`. There, Traefik asks for a certificate and accepts only `worker-client.crt`. It passes on `POST` requests below `/v1/worker/` and nothing else. The Worker secret is still required. The main address refuses every Worker.

An allowed-address list cannot do this here: Traefik sees the address of a node, not of the visitor. For the same reason, wrong passwords from one person slow down sign-in for everyone.

The key was made on the Worker's machine and stays there. `worker-client.crt` is public and holds one certificate for each machine: the Mac mini's and that of `lhs-desktop` (valid until 2027-12-29). To renew it, or to add a machine, make a pair there with the command in [Factory's guide](https://github.com/leehosanganson/factory/blob/main/docs/features/kubernetes.md#a-certificate-for-the-worker), and put the new certificate into `worker-client.crt`. One file can hold several. To shut a machine out, take its certificate out of the file. Traefik keeps connections that are already open, so also change `factory-remote-worker-secret` when a machine was stolen.

After every change to `worker-entrance.yaml`, or to Traefik, check the lock:

```bash
curl -sS -X POST https://factory-worker.homelab.leehosanganson.dev/v1/worker/claims
```

It must fail with a certificate error. An HTTP answer means that the lock is open: remove the `IngressRoute`.

## Check a rollout

```bash
kubectl -n factory get externalsecret,cluster,certificate,pods
kubectl -n factory rollout status deploy/controller --timeout=10m
kubectl -n factory logs deploy/controller --tail=50
```

The Controller restarts until the database is ready. Then sign in as `admin`. After changing a secret or `settings.env`, run `kubectl -n factory rollout restart deploy`.

## The Worker

There are two, on `lhs-desktop` and in a virtual machine on the Mac mini (192.168.1.240). Their setup is in [factory-worker.md](factory-worker.md); this part is about the one on the Mac. For another computer, start with [Factory's Worker guide](https://github.com/leehosanganson/factory/blob/main/docs/features/nix-worker.md). It needs `https://factory-worker.homelab.leehosanganson.dev` as `controller_base_url`, its certificate and key as `client_cert_file` and `client_key_file`, and the value of `factory-remote-worker-secret`.

The machine follows this repository's `nixos/factory-worker`, `dotfiles` and the `dev` build by itself. Every 10 minutes, `factory-update.service` reads the commit of the newest `dev` image, which exists only when that build passed its checks. It builds that commit with the newest `main` of both repositories, waits for one minute without an agent at work, and switches. A version that does not stay up is undone, and tried again only when one of the three has a newer commit. The other packages stay as they are in `nixos/factory-worker/flake.lock`.

In the virtual machine:

```bash
sudo journalctl -u factory-update -n 50     # what the last updates did
sudo systemctl start factory-update         # look for an update now; returns when it is done
sudo systemctl stop factory-update.timer    # pause updates until the next start of the machine
sudo rm /var/lib/factory-update/skip        # try a version again that did not stay up
```

Claude Code signs in there with a token from `claude setup-token`. It lasts one year; see `.github/expiring-credentials.toml`.
