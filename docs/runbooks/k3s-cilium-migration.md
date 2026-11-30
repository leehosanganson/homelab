# Plan a direct K3s migration from Flannel to Cilium

## Status and scope

This is an approved production-migration plan that does not require a separate lab, at the operator's request. The lab gate is waived, not passed. A direct production canary has less evidence and more risk than a successful lab rehearsal. This plan stages the work through reviewed pull requests (PRs), host prerequisites, a secondary Cilium overlay, and one-worker-at-a-time CNI migration. Do not skip a verification or rollback gate because the operator approved the overall rollout.

PR #1294 is the prerequisite PR only. It must not install Cilium. A separate reviewed PR will add the secondary Cilium overlay after the host prerequisites are active. The separate CNI takeover and policy-provider handoff remain production rollout steps and must follow the order below. Do not commit to `main`, apply unreviewed GitOps resources, label a node, drain or reboot a node, disable K3s NetworkPolicy, remove Flannel, or clean policy rules outside the sequence below.

The target is the existing eight-node K3s cluster. The intended result is Cilium-managed pod networking and Kubernetes NetworkPolicy enforcement, with Traefik, Authentik, storage, DNS, egress, and existing services working. Keep kube-proxy enabled. Do not change Cloudflare Tunnel, the Service CIDR, or unrelated applications.

## Current evidence

A live read-only check on 2026-11-28 found all eight nodes Ready, no Pending pods, and all listed CloudNativePG clusters healthy. Cilium `1.20.5` lists Kubernetes `1.35` and `1.36` as e2e-tested; seven nodes run K3s `v1.36.6+k3s1` and the GPU node runs `v1.35.6+k3s1`. This does not prove the exact K3s, host-firewall, or existing-policy-provider migration will work.

The current PodCIDR is `10.42.0.0/16` and the Service CIDR is `10.43.0.0/16`. The operator confirmed that candidate Cilium PodCIDR `10.44.0.0/16` is unused across LAN, VPN, routed, and reserved networks. The seven NixOS hosts and the Ubuntu GPU host currently have Flannel CNI configuration at `/var/lib/rancher/k3s/agent/etc/cni/net.d/10-flannel.conflist` and CNI binaries under `/var/lib/rancher/k3s/data/cni`.

PR #1294 is merged, and all seven NixOS K3s nodes have completed the controlled activation and reboot. Each has matching active and booted generations, `geneve` and `xt_CT` loaded, Flannel configuration present, K3s active, and peer-scoped UDP `6081` firewall rules.

The secondary-agent installation exposed a NixOS prerequisite: Cilium 1.20.5's route reconciler creates a netlink handle for `NETLINK_ROUTE`, `NETLINK_XFRM`, and `NETLINK_NETFILTER`, even when Cilium encryption is disabled. On 2026-11-28, all seven NixOS nodes lacked the `xfrm_user` module, and `ip xfrm state list` returned `Protocol not supported`; their Cilium agents exited with the same error. The Ubuntu GPU node had `xfrm_user` loaded. The NixOS configuration now includes `xfrm_user` in boot-loaded K3s modules; the subsequent live status shows all eight Cilium pods Running, but the HelmRelease remains failed, so this prerequisite alone did not restore the release.

A read-only check on 2026-11-29 found Cilium health reachable on only one of eight nodes. Remote TCP probes to host port `4240` time out, and NixOS firewall rules do not allow that port. Cilium logs also report that `iptables -m socket --transparent` is unsupported because `xt_socket` is missing. PR #1325 adds a peer-scoped TCP `4240` allow rule and boot-loads `xt_socket` on NixOS nodes. During the first host rollout, `k3s-work-04` loaded `xt_socket` and allowed peer probes to TCP `4240`, but Cilium then failed to install its DNS-proxy `TPROXY` rule because `xt_TPROXY` was not loaded. The kernel has `xt_TPROXY` and its dependencies available, but hardening prevents runtime module loading. Add `xt_TPROXY` to the boot-loaded NixOS module list before continuing the rollout. These are host-health and transparent-proxy prerequisites only; Flannel and K3s NetworkPolicy remain active, and this finding does not authorize CNI takeover or policy handoff.

The Ubuntu GPU node `k3s-gpu-01` runs Ubuntu 24.04.4, K3s `v1.35.6`, kernel `6.8.0-149-generic`, and cgroup v2. Its kernel supports BPF, Geneve, and `xt_CT`; module loading is not locked. Its CNI binary and config paths match the planned Cilium paths. A persistent `/etc/modules-load.d/k3s-cilium-prerequisites.conf` loads `geneve` and `xt_CT`, both are loaded now, and persistent UFW UDP `6081` rules allow only the seven other K3s node IPs: `192.168.1.151`, `192.168.1.152`, `192.168.1.154`, `192.168.1.156`, `192.168.1.157`, `192.168.1.158`, and `192.168.1.159`. UFW remains default-deny for routed traffic. Existing UFW forward rules allow only `10.42.0.0/16` to `10.42.0.0/16` and `10.43.0.0/16` to `10.43.0.0/16`; `FLANNEL-FWD` also allows traffic to and from `10.42.0.0/16`. A read-only route and firewall check on 2026-11-29 found the GPU host sends `10.44.0.2` to its default gateway, while `10.42.7.10` uses `flannel.1`. This is the pre-install state and does not predict the route or firewall behavior after Cilium starts. Mixed-PodCIDR forwarding is unproven and remains a stop gate. Preserve existing UFW rules and do not guess at broad routed allowances.

The Cilium migration guide marks migration from an existing NetworkPolicy provider as untested and recommends a lab trial. Keep Cilium policy enforcement disabled during mixed-CNI migration. After every node uses Cilium, enable Cilium's Kubernetes NetworkPolicy enforcement in `default` mode through a separate reviewed change and verify both allowed and denied traffic before relying on policy isolation. K3s's embedded controller remains configured until a separate cleanup plan is reviewed; do not assume its existing iptables rules enforce policy for Cilium-managed Pods, and do not remove those rules as part of enabling Cilium. Never assume a Ready NetworkPolicy object proves enforcement.

Earlier checks found zero disruptions allowed for the `immich-db-primary` and `paperless-db-primary` budgets and found `k3s-work-03` hosting only DaemonSet pods. These are historical observations, not a current maintenance plan or canary selection. Recheck node placement, workload state, capacity, and every relevant PDB immediately before any drain; let the eviction API enforce each budget and never bypass a PDB. This overlay PR selects no canary node.

## Migration model

Cilium will first run as a secondary Geneve overlay using Cluster Pool IPAM and `10.44.0.0/16`; Flannel remains the active CNI. `CiliumNodeConfig` will select no nodes by default. Migrate one worker at a time by cordoning and draining it, enabling Cilium CNI only for that node, rebooting it, and verifying the migrated node before uncordoning. Keep Flannel available until every node is migrated and the policy-provider handoff is planned.

During mixed-CNI migration, Flannel and Cilium Pods must communicate across distinct PodCIDRs. Keep Cilium policy enforcement disabled while the K3s policy controller remains the intended provider; the Cilium Helm values set `ipv4NativeRoutingCIDR: 10.42.0.0/16` so traffic to Flannel-managed Pods keeps its original Cilium Pod IP instead of being masqueraded to the Flannel tunnel interface address. Keep host routes for `10.42.0.0/16` through Flannel. For replies to Cilium Pods, the Flannel node must send destinations in `10.44.0.0/16` through its Cilium-installed route and Geneve datapath to the node that owns the destination PodCIDR. Verify that return route and traffic on the canary before proceeding; if either is missing, stop and do not add speculative routes. Cilium's migration guide says this existing-provider transition is untested. After all nodes use Cilium, a reviewed change may enable Cilium policy enforcement in `default` mode; the K3s controller and its existing rules remain untouched until a separate cleanup plan is reviewed.

### Temporary Flux chart-fetch workaround

If deployed, the production root Kustomization includes a temporary NetworkPolicy exception that permits only source `10.42.0.0/32` to reach `app=source-controller` on TCP `9090`. Earlier chart fetches succeeded while this rule was present, and timeouts recurred after it was removed, but that sequence does not prove the rule caused recovery. The exact packet path and root cause remain unproven; this exception is a temporary mitigation, not evidence that NetworkPolicy enforcement or Cilium-to-Flannel source preservation is accepted. Do not broaden the source or port. Remove the exception only after source-controller reachability and Flux health are verified without it, with the Cilium source and return path understood. Keep the work01 cutover gated until Cilium's HelmRelease and the required Flux health preflight pass.

## Ordered rollout

### 1. Prepare and review the host-prerequisite PR

1. PR #1294 is the prerequisite-only change; it did not install Cilium. The seven NixOS nodes have completed its Geneve, `xt_CT`, and peer-scoped UDP `6081` firewall rollout. A separate `xfrm_user` prerequisite is now required before their Cilium agents can start.
2. The GPU host's persistent module loading and peer-scoped UDP `6081` rules are in place and verified. No Cilium CNI takeover has occurred.
3. PR #1312 has been merged and Flux has installed the secondary overlay, but the HelmRelease is failed. Do not add migration labels or change CNI or NetworkPolicy ownership. The mixed-PodCIDR route/firewall behavior remains unproven; define and review exact routed rules using canary evidence before any node migration. Do not open UDP `6081` to the full LAN, alter the GPU route firewall by guesswork, or weaken UFW's default-deny behavior.

### 2. Load and verify host kernel prerequisites

1. All seven NixOS nodes completed the earlier Geneve and `xt_CT` prerequisite rollout. The `xfrm_user` prerequisite is present in the NixOS configuration. PR #1325 adds peer-scoped TCP `4240` access and boot-loaded `xt_socket`; the first rollout exposed the additional need for boot-loaded `xt_TPROXY` so Cilium can install DNS-proxy rules. Merge the reviewed prerequisite change before continuing, then roll it out one node at a time using the normal NixOS maintenance procedure, with fresh workload and PDB checks before each drain; stop on any blocked eviction or failed recovery.
2. After each node boots, verify `xfrm_user`, `xt_socket`, and `xt_TPROXY` are loaded, `ip xfrm state list` opens successfully, peer TCP `4240` health probes work, and Cilium has no `TPROXY` rule reconciliation errors. Also check existing firewall rules, Flannel, K3s, and the policy controller. Verify the Cilium agent on that node becomes Ready and health probes work. Do not label nodes, change CNI ownership, or hand off NetworkPolicy enforcement as part of this prerequisite rollout.
3. On `k3s-gpu-01`, verify the persistent module file, loaded `geneve` and `xt_CT` modules, and all seven peer-scoped UDP `6081` rules. This prerequisite work is complete; do not reboot the GPU host as part of this stage.
4. Confirm all nodes remain on Flannel, all eight nodes are Ready, and the cluster workloads remain healthy. The unresolved routed-forwarding behavior for `10.44.0.0/16` is a blocker for node migration, not permission to add speculative UFW rules.
5. Respect all PDBs and current node placement for every later drain. Never use `--disable-eviction` or another PDB bypass.

### 3. Verify the secondary overlay installation

1. PR #1312 initially installed Cilium `1.20.5` in `infra-production`, with Cluster Pool IPAM `10.44.0.0/16`, Geneve UDP `6081`, the verified K3s CNI paths, `policyEnforcementMode: never`, `bpf.hostLegacyRouting: true`, and kube-proxy replacement disabled. This follow-on policy change sets `default`; do not activate it until every node uses Cilium and the separate [NetworkPolicy enforcement procedure](k3s-cilium-network-policy-enforcement.md) is approved and its preflight passes. The Cilium unmanaged-pod watcher was configured not to restart Flannel pods. The `CiliumNodeConfig` selector matched no nodes by default; do not add a migration label.
2. The current HelmRelease in `kube-system` is failed with `InstallFailed`/`RetriesExceeded`, and `infra-production` is not Ready. All eight Cilium agent pods are Running, but Cilium health is degraded. PR #1325 has been activated on `k3s-work-04`, where peer TCP `4240` probes now succeed and `xt_socket` is loaded. The agent still reports `xt_TPROXY` missing while installing DNS-proxy rules. Keep `k3s-work-04` cordoned until a reviewed `xt_TPROXY` prerequisite is merged and deployed there. Do not retry the HelmRelease until all required host checks pass.
3. After the host prerequisite rollout, verify every Cilium agent and operator is healthy, no pods are managed by Cilium, every node remains on Flannel, and the new IP pool is `10.44.0.0/16`. Confirm peer-scoped firewall rules. The Geneve data path and mixed-PodCIDR forwarding cannot be proven until a canary has a Cilium-managed Pod; test them there before uncordoning. Verify existing service, DNS, egress, storage, ingress, and allow/deny NetworkPolicy behavior remains unchanged. Stop on any deviation.

### Canary network evidence required before changing GPU forwarding rules

Do not add a GPU UFW routed rule based only on route lookup or assumed Cilium behavior. During the separately approved worker canary, use temporary, least-privilege test endpoints on the canary and on `k3s-gpu-01`; keep the GPU endpoint on Flannel. Run this matrix:

| Source | Destination | Required evidence |
| --- | --- | --- |
| Flannel Pod on `k3s-gpu-01` | Cilium-managed Pod on canary | TCP succeeds on the test listener; record routes, packet path, and GPU UFW counters. |
| Cilium-managed Pod on canary | Flannel Pod on `k3s-gpu-01` | Reverse TCP succeeds; record the same evidence. |
| Flannel Pod on a non-GPU node | Cilium-managed Pod on canary | TCP succeeds across CNI types; record routes and packet path. |
| Cilium-managed Pod on canary | Flannel Pod on a non-GPU node | Reverse TCP succeeds; record the same evidence. |

For each GPU direction, collect before/after UFW forward-rule counters and packet observations on the GPU host, plus the active route lookup for the relevant Pod IP. Confirm DNS from both CNI types; do not rely on ping alone. Do not change UFW rules during this evidence collection.

Before uncordoning the canary, verify ClusterIP and direct Pod-IP access to Mini QR. From sources on both CNI types, confirm Traefik is allowed to the protected Mini QR backend and an unrelated source is denied through both the Service IP and direct Pod IP. Record the source/destination Pod IPs and node placement so each result proves which CNI handled each endpoint. Also verify required DNS, egress, storage, ingress, and existing GPU workload paths. Use the approved test window and remove temporary test endpoints after collecting results.

Only propose a GPU UFW change if observed packets and counters show a specific denied flow that the approved Cilium design requires. Scope any rule to the necessary source, destination, protocol, and direction; keep UFW's default routed-deny policy and Geneve peer restrictions. Review that exact rule separately before applying it, then rerun the failed and allowed-path tests. If evidence does not identify a narrow rule, stop and redesign rather than broadening access. This procedure defines evidence to collect; it does not establish that forwarding currently works or authorize a firewall change.

### 4. Migrate one worker as a production canary

1. Recheck cluster health, control-plane quorum, storage, all PDBs, node placement, and the exact rollback materials. Record the source revision and Flannel CNI config contents for the selected node. Do not start while a PDB blocks an eviction required for the planned drain or a critical service is degraded.
2. Cordon and normally drain only `k3s-work-03`. Stop if an eviction is blocked. Add the documented Cilium migration label to that node only, restart only that node's Cilium agent so it writes the Cilium CNI config, and reboot only that node using the approved host procedure.
3. Before uncordoning, verify the node is Ready, its replacement PodCIDR is in `10.44.0.0/16`, Cilium reports the node healthy, and the Kubernetes API, DNS, Service IPs, Pod IPs, cross-node traffic, internet egress, storage mounts, Traefik, Authentik, and UFW forwarding behavior work.
4. Test an allowed and a denied NetworkPolicy path from pods on both Flannel and Cilium nodes. Include Mini QR through Traefik and direct Service IP and Pod IP checks from an unrelated pod. If any required denial fails or any allowed path breaks, keep the canary cordoned and stop. Use only the rollback procedure in section 6; do not continue to another node.
5. If all checks pass, uncordon the canary and observe workload recovery before considering the next worker. Do not choose the GPU node or an embedded-etcd server as the first canary.

### 5. Continue and complete the migration

1. Repeat the canary procedure one node at a time, redoing fresh workload and PDB checks before every node. Migrate remaining workers before the GPU node and control-plane nodes. For the GPU worker, verify its GPU workloads and UFW rules before and after the change. Migrate embedded-etcd servers one at a time and preserve etcd quorum.
2. After all nodes have Cilium CNI, verify all Pods have Cilium-assigned Pod IPs and all workloads, storage, DNS, egress, ingress, and policies work. Keep Flannel and its configuration available until this whole-cluster acceptance check passes.
3. After every node uses Cilium, enable Cilium Kubernetes NetworkPolicy enforcement in `default` mode through a reviewed configuration change. Follow [Enable Cilium NetworkPolicy enforcement](k3s-cilium-network-policy-enforcement.md): audit every active policy and selected Pod first, then verify allowed and denied traffic, including Mini QR through its Service IP and Pod IP. Keep the embedded K3s policy controller configured during this activation; do not assume its iptables rules enforce Cilium-managed Pod traffic.
4. Prepare a separate reviewed change before disabling K3s's embedded NetworkPolicy controller on all servers. K3s documents that disabling its controller does not remove the old rules; do not manually delete `KUBE-NWPLCY` or `KUBE-POD-FW` chains without a host-by-host backup, cleanup, and rollback plan.
5. Observe the cluster through an agreed stable period before removing the old CNI, old firewall allowances, or rollback materials.

## Rollback

Before the first node migration, preserve that node's exact `10-flannel.conflist`, existing Flannel CNI binaries, current host firewall state, and the node's pre-migration label and CNI status. Confirm the approved rollback can restore a Flannel CNI config and recover networking without broad firewall cleanup. The Cilium migration guide does not provide a tested rollback for this cluster's existing NetworkPolicy provider, so do not claim rollback is proven.

If the canary fails, keep that node cordoned and stop the cluster rollout. This runbook does not authorize host changes; use only a separately reviewed and explicitly authorized, node-scoped recovery procedure.

1. Preserve the exact Flannel CNI configuration and record the node's CNI files and migration label before recovery. If recovery changes a `CiliumNodeConfig` selector or its matching node label, do not assume the running agent has loaded the new configuration: Cilium applies per-node configuration changes only after the agent pod is recreated or the node is restarted.
2. Before restoring or removing any CNI file, verify that the replacement agent no longer applies the migration-specific CNI settings or writes/renames CNI files. Use startup logs and supported effective-configuration checks; do not infer safety from a missing configuration key or Helm values alone. Require explicit evidence that the replacement agent will leave the Flannel configuration untouched. If the effective behavior cannot be established, stop with the node cordoned and escalate.
3. Reboot only that node if the reviewed procedure requires it. Verify the node and its workloads before any separately authorized uncordon.

Do not remove Cilium from the whole cluster, delete policy chains, use `k3s-killall.sh`, or change other nodes during a canary rollback. If recovery does not restore networking, preserve evidence and escalate rather than improvising.

## Acceptance checks

- Every node remains Ready and etcd quorum remains healthy throughout the rollout.
- Cilium is healthy on every intended node; each migrated Pod uses `10.44.0.0/16`, while unmigrated Flannel Pods remain reachable.
- DNS, ClusterIP and Pod-IP traffic, egress, storage, Traefik, and Authentik work across both migrated and unmigrated nodes.
- NetworkPolicy allows the intended Traefik path and denies unrelated access to Mini QR through both Service and Pod IPs.
- No drain bypasses a PDB, and every reboot is limited to one node at a time.
- A failed canary can be returned to a Ready Flannel node using only the reviewed rollback steps.

For repeatable allowed DNS, ClusterIP, and direct Pod-IP checks using temporary resources, see [Run the on-demand Cilium acceptance checks](k3s-cilium-acceptance-tests.md). These checks do not validate NetworkPolicy denials or replace the migration-specific acceptance gates above.

## Official references

- [K3s basic network options](https://docs.k3s.io/networking/basic-network-options)
- [K3s networking services](https://docs.k3s.io/networking/networking-services)
- [Cilium 1.20.5 installation using K3s](https://docs.cilium.io/en/v1.20/installation/k3s/)
- [Cilium 1.20 Kubernetes requirements](https://docs.cilium.io/en/v1.20/network/kubernetes/requirements/)
- [Cilium 1.20 cluster migration guide](https://docs.cilium.io/en/v1.20/installation/k8s-install-migration/)
- [Cilium 1.20 system requirements](https://docs.cilium.io/en/v1.20/operations/system_requirements/)
- [K3s server networking defaults](https://docs.k3s.io/cli/server)
- [Cilium 1.20 per-node configuration](https://docs.cilium.io/en/v1.20/configuration/per-node-config/)
- [Cilium 1.20 policy enforcement modes](https://docs.cilium.io/en/v1.20/security/policy/intro/#policy-enforcement-modes)
