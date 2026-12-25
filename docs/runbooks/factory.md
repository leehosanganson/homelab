# Factory trial

[Factory](https://github.com/leehosanganson/factory) is a team workplace where coding agents work as teammates. This is a trial at `https://factory.homelab.leehosanganson.dev`. The Controller, UI and database run in this cluster. The Worker, where agents run, is on another machine. This page describes the configured state in Git; it is not evidence of a live rollout.

The manifests come from Factory's own repository. `kubernetes/apps/factory` adds the address, secrets, image location, storage class and a CloudNativePG database. There is **no backup**: the namespace is not in the Velero schedule and `factory-db` has no Barman store. The `backups: enabled` label does not change that. Both volumes are kept on the NAS if they are deleted.

## Before the first rollout

Do these before merging. Flux applies `main`, and a `COMMIT` that is left in stops the whole `apps-production` Kustomization, not only Factory.

1. Replace both `COMMIT` in `kubernetes/apps/factory/base/kustomization.yaml` with one full Factory commit that is on GitHub.
2. In Harbor, create the private project `factory` and a robot account that can only pull from it. If the account expires, add it to `.github/expiring-credentials.toml`.
3. Build the Controller and UI images from that commit for `amd64` and push them. Then replace both `IMAGE-TAG` in `kubernetes/apps/factory/overlays/default/kustomization.yaml`.

   ```bash
   tag=trial-$(git rev-parse --short=12 HEAD)
   docker build --platform linux/amd64 --target controller -t "harbor.leehosanganson.dev/factory/factory-controller:$tag" .
   docker build --platform linux/amd64 --target web -t "harbor.leehosanganson.dev/factory/factory-ui:$tag" .
   docker push "harbor.leehosanganson.dev/factory/factory-controller:$tag"
   docker push "harbor.leehosanganson.dev/factory/factory-ui:$tag"
   ```

4. Create the Key Vault secrets below.
5. Make Traefik see [the real client address](#the-real-client-address).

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

```bash
for name in admin-password api-key model-key-secret operator-token db-password remote-worker-secret; do
  az keyvault secret set --vault-name lhs-kubernetes-keyvault --name "factory-$name" --value "$(openssl rand -hex 32)" --output none
done
```

Run the loop once only. A second run would replace the values.

## The real client address

Traefik does not see who connects. HAProxy opens its own connection to a node, and the node replaces the address again. On 2026-12-25, 14 test requests reached an application as `10.44.5.151`, `10.44.6.187` and `10.44.7.186`: the three control-plane nodes.

For Factory this means that the Worker gets error 403, because `FACTORY_WORKER_ADDRESSES` in `settings.env` never matches, and that wrong passwords from one person slow down sign-in for everyone. Do not add `10.44.0.0/16` to `FACTORY_WORKER_ADDRESSES`: that opens the Worker routes to every visitor, with only the Worker secret in the way.

The fix is the PROXY protocol, in this order. It touches every application behind Traefik, so make it a separate change:

1. In the Traefik values, set `ports.websecure.proxyProtocol.trustedIPs: ["10.44.0.0/16"]`. Check that other applications still open.
2. In `nixos/modules/haproxy.nix`, add `send-proxy-v2` to the three servers of `backend k3s`. Update one HAProxy machine at a time.

To undo it, go in the opposite order. A device that connects straight to a node, or a Pod, can still claim another address, so the Worker secret stays the real lock.

## Check a rollout

```bash
kubectl -n factory get externalsecret,cluster,certificate,pods
kubectl -n factory rollout status deploy/controller --timeout=10m
kubectl -n factory logs deploy/controller --tail=50
```

The Controller restarts until the database is ready. Then sign in as `admin`. After changing a secret or `settings.env`, run `kubectl -n factory rollout restart deploy`.

## The Worker

Set up the other machine with [Factory's Worker guide](https://github.com/leehosanganson/factory/blob/main/docs/features/nix-worker.md). It needs `https://factory.homelab.leehosanganson.dev` as `controller_base_url` and the value of `factory-remote-worker-secret`. Put the address it connects from in `FACTORY_WORKER_ADDRESSES`: `192.168.1.240` is the Mac mini, which is right only if its virtual machine shares the Mac's address.
