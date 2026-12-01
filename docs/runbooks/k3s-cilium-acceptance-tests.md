# Verify K3s Cilium networking

Use this procedure after a Cilium upgrade, host change, or NetworkPolicy change. It checks cross-node DNS, Service and Pod-IP access, and Mini-QR ingress isolation. Run it in an approved test window against the intended cluster.

## Requirements

- Bash, `kubectl`, and `jq`, with an explicit kubeconfig context.
- Every node Ready, a CiliumNode resource for every node, Cilium policy mode `default`, and a completed Cilium DaemonSet rollout.
- At least two schedulable nodes for the temporary client and server.
- One Ready Mini-QR backend, a Ready Traefik pod with `nc` on another node, and a test client scheduled away from the backend. If placement does not meet these conditions, the runner fails rather than claiming coverage.

## Run

```bash
scripts/k3s-cilium-acceptance.sh --context <context>
```

The runner creates a unique temporary namespace. It verifies cross-node placement, DNS/Service access, and direct Pod-IP access. It then checks that Traefik can open TCP connections to Mini-QR through both its Service IP and Pod IP, while an unrelated client times out on both paths. Positive controls run before and after the denial checks. Refused connections, execution errors, or changed endpoint identities fail the run. Mini-QR probes send no HTTP requests or application data.

The temporary workloads use non-root containers with resource limits and no persistent storage. The runner deletes only the namespace UID it created, uses deletion preconditions, and verifies absence. Stop if any check or cleanup fails; a TCP timeout alone does not identify which network component dropped the packet.

For a limited connectivity check without Mini-QR, use `--connectivity-only`. This mode does not validate policy isolation and is not sufficient to accept a policy or Cilium configuration change.

## Interrupted cleanup

The runner attempts cleanup on exit, errors, and interruption. If cleanup fails, inspect the printed namespace in the same context. Confirm its UID matches the UID printed at creation before taking any action. Do not delete an unknown or replacement namespace by name. Use the matching UID and the resource version from the same lookup as Kubernetes deletion preconditions, then verify absence.

## Scope

Passing this test proves only the exercised cross-node paths. It does not prove same-node denial, egress isolation, host-network isolation, NodePort/ServiceLB behavior, large-packet delivery, storage access, or recovery after a node reboot. NetworkPolicies are additive: another allow policy can widen access. Mini-QR egress and local-host access are not restricted by its ingress policy.

Before expanding default-deny coverage, inventory each application's DNS, ingress, database, monitoring, backup, and external dependencies. Introduce policies one namespace at a time and test both allowed and denied traffic. Do not deploy a blanket cluster policy from an incomplete inventory.
