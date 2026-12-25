# Factory trial

[Factory](https://github.com/leehosanganson/factory) is a team workplace where coding agents work as teammates. This is a trial at `https://factory.homelab.leehosanganson.dev`. The Controller, UI and database run in this cluster. The Worker, where agents run, is on another machine. This page describes the configured state in Git; it is not evidence of a live rollout.

The manifests come from Factory's own repository. `kubernetes/apps/factory` adds the address, secrets, image location, storage class and a CloudNativePG database. There is **no backup**: the namespace is not in the Velero schedule and `factory-db` has no Barman store. The `backups: enabled` label does not change that. Both volumes are kept on the NAS if they are deleted.

## Change the Factory version

Flux applies `main`. An address or an image that does not exist stops the whole `apps-production` Kustomization or leaves Factory without a Pod, so do these in order.

1. Choose a Factory commit that is on GitHub and build the two images from it. Sign in to Harbor with an account that may push to the project `factory`.

   ```bash
   tag=trial-$(git rev-parse --short=12 HEAD)
   docker build --platform linux/amd64 --target controller -t "harbor.leehosanganson.dev/factory/factory-controller:$tag" .
   docker build --platform linux/amd64 --target web -t "harbor.leehosanganson.dev/factory/factory-ui:$tag" .
   docker push "harbor.leehosanganson.dev/factory/factory-controller:$tag"
   docker push "harbor.leehosanganson.dev/factory/factory-ui:$tag"
   ```

   On 2026-12-25 `docker push` was refused with `unauthorized` although the account had the right to push. `skopeo copy docker-daemon:IMAGE docker://IMAGE` worked with the same account. The cause is not known.

2. In one change, put the full commit twice in `kubernetes/apps/factory/base/kustomization.yaml` and the tag twice in `kubernetes/apps/factory/overlays/default/kustomization.yaml`.

## Secrets

These were made on 2026-12-25. The Harbor project `factory` is private, and the robot account can only pull from it. It expires; see `.github/expiring-credentials.toml`.

| Key Vault secret | Value |
| --- | --- |
| `factory-admin-password` | `openssl rand -hex 32`. The password of `admin`, used on the first start only |
| `factory-api-key` | `openssl rand -hex 32` |
| `factory-model-key-secret` | `openssl rand -hex 32`. Never change it: saved AI keys cannot be read without it |
| `factory-operator-token` | `openssl rand -hex 32` |
| `factory-db-password` | `openssl rand -hex 32` |
| `factory-remote-worker-secret` | `openssl rand -hex 32`. The Worker holds the same value |
| `factory-harbor-username` | The robot account's full name, such as `robot$factory+k3s-pull` |
| `factory-harbor-password` | The robot account's secret |

Never make `factory-model-key-secret` again.

## The Worker's entrance

The Worker has its own address, `https://factory-worker.homelab.leehosanganson.dev`. There, Traefik asks for a certificate and accepts only `worker-client.crt`. It passes on `POST` requests below `/v1/worker/` and nothing else. The Worker secret is still required. The main address refuses every Worker.

An allowed-address list cannot do this here: Traefik sees the address of a node, not of the visitor. For the same reason, wrong passwords from one person slow down sign-in for everyone.

The key was made on the Worker's machine and stays there. `worker-client.crt` is public. To renew it, or to add a machine, make a pair there with the command in [Factory's guide](https://github.com/leehosanganson/factory/blob/main/docs/features/kubernetes.md#a-certificate-for-the-worker), and put the new certificate into `worker-client.crt`. One file can hold several. To shut a machine out, take its certificate out of the file. Traefik keeps connections that are already open, so also change `factory-remote-worker-secret` when a machine was stolen.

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

It runs in a virtual machine on the Mac mini (192.168.1.240). Set it up with [Factory's Worker guide](https://github.com/leehosanganson/factory/blob/main/docs/features/nix-worker.md). It needs `https://factory-worker.homelab.leehosanganson.dev` as `controller_base_url`, its certificate and key as `client_cert_file` and `client_key_file`, and the value of `factory-remote-worker-secret`.
