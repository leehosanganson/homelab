# Run the on-demand Cilium acceptance checks

The checked-in test resources exercise allowed DNS, ClusterIP, and direct Pod-IP paths through temporary Pods. Their base is exposed through `kubernetes/apps/tests/cilium-acceptance/overlays/test`; the runner applies that test overlay on demand. It creates a unique namespace, runs the checks, deletes the namespace, and verifies that it is absent. The overlay is not included in a production GitOps overlay.

The default checks do not test NetworkPolicy enforcement, denied traffic, storage, or cross-CNI paths. Keep the current K3s policy controller, Cilium policy mode, and kube-proxy settings unchanged.

## Requirements

- Run only after all intended nodes use Cilium and the cluster is healthy.
- Use a kubeconfig context that points to the intended K3s cluster.
- The context must show every node Ready and labeled `io.cilium.migration/k3s-cilium=true`.
- At least two nodes must be schedulable; pod anti-affinity places the client and server on different nodes to exercise cross-node traffic.
- The Cilium DaemonSet must complete its rollout.
- The runner requires `kubectl`, `jq`, and Bash.

## Run

From the repository root, provide the exact kubeconfig context name:

```bash
scripts/k3s-cilium-acceptance.sh --context <kubeconfig-context>
```

The runner uses only the supplied context. It refuses to continue if the context is missing, any node is not Ready or lacks the Cilium migration label, or the Cilium DaemonSet rollout does not complete.

A successful run prints `PASS` for cross-node placement, the service DNS/ClusterIP request, and the direct Pod-IP request. It then deletes its uniquely named namespace and confirms that the namespace no longer exists. The script exits with an error if the Pods are not on distinct nodes, either request fails, or namespace cleanup cannot be verified.

The server and client are non-root BusyBox Pods with read-only root filesystems, dropped Linux capabilities, disabled service-account token mounts, and small resource limits. The server uses a temporary `emptyDir`; no persistent volume is created.

## Cleanup after an interrupted run

The runner attempts cleanup on normal exit, errors, `SIGINT`, and `SIGTERM`. It deletes only the namespace UID confirmed by the create response. The delete also checks the resource version from the cleanup lookup, so a change between lookup and deletion causes cleanup to fail rather than retry against a different state.

If cleanup is not confirmed, inspect the printed namespace in the same Kubernetes context. Do not delete by name alone. If the create UID is unknown or differs from the current UID, stop and ask the cluster operator to establish ownership. If the UID matches, use that UID and the resource version from the same lookup as Kubernetes `DeleteOptions` preconditions. Stop on a conflict and verify absence before reporting cleanup complete.

## Optional Mini-QR TCP checks

In an approved test window, add `--verify-mini-qr` to check Mini-QR ingress. The runner requires one Ready Mini-QR backend, a Ready Traefik Pod on another node with `nc`, and a temporary client on a node other than the backend. The opt-in overlay adds a pinned Python container to the temporary client; it does not modify Traefik.

Traefik must connect to both the Service IP and Pod IP before and after the negative probes. The temporary client must connect to the synthetic server as a control, but must time out on both Mini-QR paths. A refusal or probe error is inconclusive and fails the run. No probe sends HTTP or other application data to Mini-QR. A TCP timeout does not identify which policy or network component dropped traffic.
