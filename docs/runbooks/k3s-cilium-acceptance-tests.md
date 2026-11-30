# Run the on-demand Cilium acceptance checks

The checked-in test resources exercise allowed DNS, ClusterIP, and direct Pod-IP paths through temporary Pods. Their base is exposed through `kubernetes/apps/tests/cilium-acceptance/overlays/test`; the runner applies that test overlay on demand. It creates a unique namespace, runs the checks, deletes the namespace, and verifies that it is absent. The overlay is not included in a production GitOps overlay.

These checks do not test NetworkPolicy enforcement, denied traffic, egress, ingress, storage, or cross-CNI paths. Do not treat a pass as proof of those behaviors. Keep the current K3s policy controller, Cilium policy mode, and kube-proxy settings unchanged.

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

The runner cleans up on normal exit, errors, `SIGINT`, and `SIGTERM`. `SIGKILL`, loss of the runner host, or an unavailable API server can prevent the cleanup handler from running or completing. The namespace name is printed when it is created. If the runner stops before reporting cleanup success, inspect that exact namespace and delete it only after confirming it belongs to this run:

```bash
kubectl --context <kubeconfig-context> get namespace <printed-namespace>
kubectl --context <kubeconfig-context> delete namespace <printed-namespace> --wait=true
```

Do not run denied-traffic probes or change policy enforcement as part of this acceptance procedure.
