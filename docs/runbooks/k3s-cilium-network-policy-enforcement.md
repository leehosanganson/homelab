# Enable Cilium NetworkPolicy enforcement

Use this procedure after every K3s node runs Cilium and the live `policyEnforcementMode: never` setting has been confirmed to leave Kubernetes NetworkPolicies unenforced for Cilium-managed Pods. The outcome is Cilium `default` policy enforcement, with the K3s embedded controller left configured until a separate cleanup plan is reviewed. This is a dual-provider transition: Cilium's effect is established, but the interaction with any remaining K3s policy rules is not. This procedure does not disable K3s's controller, remove its iptables rules, or authorize a production rollout by itself.

## Impact and stop conditions

Cilium `default` mode activates enforcement for every Cilium endpoint selected by any active Kubernetes NetworkPolicy, not only Mini-QR. Audit all policies and selected Pods before activation; check existing allow rules and expected application paths. Since the K3s controller remains configured and its rules may remain on hosts, combined behavior is not proven. Stop and investigate if a path that should be allowed fails, an unauthorized path succeeds, Cilium reports policy errors, or application health degrades.

Do not start during mixed Flannel/Cilium operation, while any node or Cilium agent is unhealthy, while the Cilium HelmRelease is not Ready, or while the existing NetworkPolicies have not been audited. Do not delete K3s policy chains or bypass a PodDisruptionBudget (PDB).

## Prerequisites

- An approved change that sets `policyEnforcementMode: default` in `kubernetes/infra/cilium/overlays/production/release/values.yaml`.
- All K3s nodes use Cilium, all nodes are Ready, and the Cilium DaemonSet and HelmRelease are healthy.
- A current inventory of all Kubernetes NetworkPolicies and the Pods each policy selects, with owners confirming that the listed allow rules are intended.
- A reviewed and available acceptance procedure tests a positive TCP control, intended allowed Mini-QR access, and unauthorized TCP reachability to Mini-QR through both Service IP and Pod IP. It cleans up its temporary namespace and does not send HTTP requests to Mini-QR.
- An approved maintenance window and an operator able to revert the reviewed Git change if any stop condition occurs.

## Procedure

1. Record the Git revision and the current Cilium HelmRelease, agent readiness, node readiness, and workload health. Confirm every node is Cilium-managed and no Flannel-managed Pods remain. If any check fails, stop.
2. Inventory the active NetworkPolicies with `kubectl --context <context> get networkpolicies -A -o yaml`. Review each selector, ingress and egress direction, peer selector, and port against the Pods it selects. Resolve any unknown or unintended policy before continuing; Cilium `default` mode enforces policies on selected endpoints.
3. Review the exact Git change. It must set Cilium policy enforcement to `default`, leave kube-proxy replacement disabled, and leave the K3s `--disable-network-policy` setting unchanged. Do not modify `KUBE-NWPLCY` or `KUBE-POD-FW` chains.
4. After the change is approved and merged, allow Flux to reconcile it through the repository's normal GitOps process. Do not apply Helm values directly. Wait for the `kube-system/cilium` HelmRelease to report Ready and for all Cilium agents to return Ready before testing.
5. Verify the live Cilium setting reports `PolicyEnforcement: default`. Inspect the Mini-QR Cilium endpoint and confirm policy enforcement is enabled for ingress. Also verify the K3s policy controller is still configured and no host firewall or iptables cleanup was performed.
6. Run the reviewed acceptance procedure with the explicit cluster context. Confirm the positive TCP control succeeds, the authorized Traefik-to-Mini-QR TCP path succeeds, and unauthorized TCP connections to Mini-QR's Service IP and Pod IP both fail. Confirm temporary resources are removed. Do not issue HTTP requests to Mini-QR during these probes.
7. Check application health, DNS, Service access, Flux health, Cilium health, node readiness, and recent events. Record the exact revision and test results. If any acceptance check fails, stop; do not proceed to K3s controller cleanup.

## Rollback

If Cilium enforcement blocks an intended path or causes a workload failure, stop and assess a reviewed recovery. Reverting to `policyEnforcementMode: never` disables Cilium policy enforcement and returns to the known Mini-QR exposure; it is not a safe default rollback. Use that revert only as an approved emergency action with compensating isolation in place, then verify the live setting, Cilium health, and required application paths. If Cilium fails to block either unauthorized Mini-QR path, stop and keep enforcement enabled while investigating; do not revert to `never` as a response to a failed denial check. Do not disable the K3s controller, delete K3s policy chains, run `k3s-killall.sh`, or change kube-proxy as part of recovery. If GitOps recovery does not restore health, preserve evidence and escalate rather than making direct cluster edits.

## Separate K3s controller cleanup

Disabling K3s's embedded NetworkPolicy controller is a separate change. K3s documents that disabling the controller does not remove its existing iptables rules. Before disabling it on all servers, prepare and review a host-by-host backup, cleanup, validation, and rollback plan for those rules. Do not use `k3s-killall.sh` or manually flush policy chains as a shortcut.
