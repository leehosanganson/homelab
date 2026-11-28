# Plan a direct K3s migration from Flannel to Cilium

## Status and scope

This is an approved production-migration plan that does not require a separate lab, at the operator's request. The lab gate is waived, not passed. A direct production canary has less evidence and more risk than a successful lab rehearsal. This plan stages the work through reviewed pull requests (PRs), host prerequisites, a secondary Cilium overlay, and one-worker-at-a-time CNI migration. Do not skip a verification or rollback gate because the operator approved the overall rollout.

PR #1294 is the prerequisite PR only. It must not install Cilium. A separate reviewed PR will add the secondary Cilium overlay after the host prerequisites are active. The separate CNI takeover and policy-provider handoff remain production rollout steps and must follow the order below. Do not commit to `main`, apply unreviewed GitOps resources, label a node, drain or reboot a node, disable K3s NetworkPolicy, remove Flannel, or clean policy rules outside the sequence below.

The target is the existing eight-node K3s cluster. The intended result is Cilium-managed pod networking and Kubernetes NetworkPolicy enforcement, with Traefik, Authentik, storage, DNS, egress, and existing services working. Keep kube-proxy enabled. Do not change Cloudflare Tunnel, the Service CIDR, or unrelated applications.

## Current evidence

A live read-only check on 2026-11-28 found all eight nodes Ready, no Pending pods, and all listed CloudNativePG clusters healthy. Cilium `1.20.5` lists Kubernetes `1.35` and `1.36` as e2e-tested; seven nodes run K3s `v1.36.6+k3s1` and the GPU node runs `v1.35.6+k3s1`. This does not prove the exact K3s, host-firewall, or existing-policy-provider migration will work.

The current PodCIDR is `10.42.0.0/16` and the Service CIDR is `10.43.0.0/16`. The operator confirmed that candidate Cilium PodCIDR `10.44.0.0/16` is unused across LAN, VPN, routed, and reserved networks. The seven NixOS hosts and the Ubuntu GPU host currently have Flannel CNI configuration at `/var/lib/rancher/k3s/agent/etc/cni/net.d/10-flannel.conflist` and CNI binaries under `/var/lib/rancher/k3s/data/cni`.

On all seven NixOS nodes, the required `geneve` and `xt_CT` kernel modules exist but are not loaded, and `kernel.modules_disabled=1` prevents loading them at runtime. PR #1294 adds them to the boot module list. A NixOS reboot is required before Cilium is installed. The PR adds peer-scoped Geneve UDP `6081` rules to the shared NixOS firewall for the seven other cluster-node IPs, rather than opening the port to the full LAN. Because these hosts switch from `main` hourly with up to 15 minutes of random delay, the firewall change can reach hosts at different times after merge.

The Ubuntu GPU node `k3s-gpu-01` runs Ubuntu 24.04.4, K3s `v1.35.6`, kernel `6.8.0-149-generic`, and cgroup v2. Its kernel supports BPF, Geneve, and `xt_CT`; module loading is not locked. Its CNI binary and config paths match the planned Cilium paths. UFW is active with default deny for incoming and routed traffic. It allows Flannel VXLAN UDP `8472` but not Geneve UDP `6081`. Its routed rules currently mention PodCIDR `10.42.0.0/16` and Service CIDR `10.43.0.0/16`, but not the candidate `10.44.0.0/16`. Before installing Cilium, add a persistent UDP `6081` allowance only from the seven other K3s node IPs: `192.168.1.151`, `192.168.1.152`, `192.168.1.154`, `192.168.1.156`, `192.168.1.157`, `192.168.1.158`, and `192.168.1.159`. Add only the routed-network allowances proven necessary by the canary tests. Preserve the existing UFW rules.

The Cilium migration guide marks migration from an existing NetworkPolicy provider as untested and recommends a lab trial. It disables Cilium policy enforcement during migration. We will keep K3s's NetworkPolicy controller active during the mixed-CNI phase, but its behavior with Cilium-managed pods is not proven by the existing Mini QR test. Verify both allowed and denied traffic on the canary before continuing. Never assume a Ready NetworkPolicy object proves enforcement.

The current disruption budgets for `immich-db-primary` and `paperless-db-primary` allow zero disruptions. `k3s-work-03` currently hosts only DaemonSet pods, no PVC-backed workload pods, and no application workload pods, so it is the leading candidate for the first worker canary. The zero-disruption budgets do not block a drain of `k3s-work-03` if no protected database pod is on that node; verify actual placement and let the eviction API enforce every relevant budget. Recheck node placement, workload state, capacity, and budgets immediately before any drain; do not bypass a PDB.

## Migration model

Cilium will first run as a secondary Geneve overlay using Cluster Pool IPAM and `10.44.0.0/16`; Flannel remains the active CNI. `CiliumNodeConfig` will select no nodes by default. Migrate one worker at a time by cordoning and draining it, enabling Cilium CNI only for that node, rebooting it, and verifying the migrated node before uncordoning. Keep Flannel available until every node is migrated and the policy-provider handoff is planned.

During migration, Flannel and Cilium pods must communicate across distinct PodCIDRs. Cilium policy enforcement remains disabled while K3s policy rules continue to run. Cilium's migration guide says this existing-provider transition is untested. Do not switch policy enforcement, stop K3s's policy controller, or remove stale policy rules until all nodes use Cilium and a separate, reviewed handoff step is ready.

## Ordered rollout

### 1. Prepare and review the host-prerequisite PR

1. Keep PR #1294 limited to the NixOS boot module and shared Geneve firewall prerequisites plus this runbook. It must not contain Cilium HelmRelease, CRD, or `CiliumNodeConfig` resources.
2. Obtain required human review and required checks. Do not merge if the PR includes Cilium installation or a node-selection label.
3. After the prerequisite PR merges, wait for the NixOS auto-upgrades to switch the new configuration. Verify the desired configuration and peer-scoped Geneve firewall rules are present on each of the seven NixOS nodes before scheduling its reboot. Do not manually switch multiple hosts together.
4. On `k3s-gpu-01`, open Geneve UDP `6081` only from the seven NixOS K3s node IPs. The following UFW loop creates persistent, source-scoped rules; run it only after the prerequisite PR has been reviewed and the host change is approved:

   ```bash
   for peer in 192.168.1.151 192.168.1.152 192.168.1.154 192.168.1.156 192.168.1.157 192.168.1.158 192.168.1.159; do
     sudo ufw allow from "$peer" to any port 6081 proto udp
   done
   ```

   Confirm the rules are present and preserve UFW's default-deny behavior. Do not open UDP `6081` to the full LAN. Keep the CNI migration blocked until the required routed traffic for mixed PodCIDRs has an explicit, reviewed rule set; do not guess at broad UFW route allowances.

### 2. Load and verify host kernel prerequisites

1. Select one NixOS worker at a time. Start with `k3s-work-03` only if fresh state still shows no application or PVC-backed pods and all required capacity is available. If a relevant eviction is blocked by a PDB, stop; never use `--disable-eviction` or a PDB bypass.
2. Cordon and normally drain the selected worker, apply its merged NixOS configuration using `nixos/scripts/rebuild.sh`, reboot only that node, and wait for it to become Ready. Keep control-plane quorum intact and do not reboot more than one node at a time.
3. Verify `geneve` and `xt_CT` are loaded after boot, `kernel.modules_disabled=1`, the Flannel CNI config still exists, K3s is active, and the K3s policy controller reports successful startup and sync. Verify existing workload, DNS, storage, and ingress health before uncordoning.
4. Repeat for the remaining NixOS nodes only after the previous node passes every check. If a database PDB allows zero disruptions for the node, use the documented CNPG maintenance procedure to move the primary off that node, then confirm a normal drain is allowed. Stop if a PDB still blocks eviction. Do not disable the NixOS host auto-upgrade service as an ad hoc shortcut.
5. On the GPU node, load `geneve` and `xt_CT` using its approved Ubuntu host procedure, then verify both modules and the UDP `6081` peer rules. Do not reboot it as part of this prerequisite stage.

### 3. Install the secondary overlay

1. Prepare a separate reviewed PR that adds Cilium `1.20.5` to `infra-production`, with Cluster Pool IPAM `10.44.0.0/16`, Geneve UDP `6081`, the verified K3s CNI paths, `policyEnforcementMode: never`, `bpf.hostLegacyRouting: true`, and kube-proxy replacement disabled. Keep the Cilium unmanaged-pod watcher from restarting Flannel pods.
2. Require the Cilium HelmRelease and `CiliumNodeConfig` CRD health gates before applying the dependent node-config resource. The node selector must match no nodes by default. Do not add the migration label in this PR.
3. After review and merge, wait for Flux to apply the secondary overlay. Verify every Cilium agent and operator is healthy, Cilium reports zero pods managed by Cilium, every node remains on Flannel, and the new IP pool is `10.44.0.0/16`. Confirm the peer-scoped firewall rules are present. The Geneve data path cannot be proven until the canary has a Cilium-managed Pod; test it there before uncordoning. Verify existing service, DNS, egress, storage, ingress, and allow/deny NetworkPolicy behavior remains unchanged. Stop on any deviation.

### 4. Migrate one worker as a production canary

1. Recheck cluster health, control-plane quorum, storage, all PDBs, node placement, and the exact rollback materials. Record the source revision and Flannel CNI config contents for the selected node. Do not start while a PDB blocks an eviction required for the planned drain or a critical service is degraded.
2. Cordon and normally drain only `k3s-work-03`. Stop if an eviction is blocked. Add the documented Cilium migration label to that node only, restart only that node's Cilium agent so it writes the Cilium CNI config, and reboot only that node using the approved host procedure.
3. Before uncordoning, verify the node is Ready, its replacement PodCIDR is in `10.44.0.0/16`, Cilium reports the node healthy, and the Kubernetes API, DNS, Service IPs, Pod IPs, cross-node traffic, internet egress, storage mounts, Traefik, Authentik, and UFW forwarding behavior work.
4. Test an allowed and a denied NetworkPolicy path from pods on both Flannel and Cilium nodes. Include Mini QR through Traefik and direct Service IP and Pod IP checks from an unrelated pod. If any required denial fails or any allowed path breaks, keep the canary cordoned and stop. Use only the rollback procedure in section 6; do not continue to another node.
5. If all checks pass, uncordon the canary and observe workload recovery before considering the next worker. Do not choose the GPU node or an embedded-etcd server as the first canary.

### 5. Continue and complete the migration

1. Repeat the canary procedure one node at a time, redoing fresh workload and PDB checks before every node. Migrate remaining workers before the GPU node and control-plane nodes. For the GPU worker, verify its GPU workloads and UFW rules before and after the change. Migrate embedded-etcd servers one at a time and preserve etcd quorum.
2. After all nodes have Cilium CNI, verify all Pods have Cilium-assigned Pod IPs and all workloads, storage, DNS, egress, ingress, and policies work. Keep Flannel and its configuration available until this whole-cluster acceptance check passes.
3. Perform the K3s NetworkPolicy-controller handoff only in a separate reviewed change. Disable the embedded controller consistently on all K3s servers, enable Cilium policy enforcement, and verify allowed and denied policy traffic before removing old rules or Flannel. K3s documents that disabling its policy controller does not remove old rules; do not manually delete `KUBE-NWPLCY` or `KUBE-POD-FW` chains without a reviewed cleanup plan.
4. Observe the cluster through an agreed stable period before removing the old CNI, old firewall allowances, or rollback materials.

## Rollback

Before the first node migration, preserve that node's exact `10-flannel.conflist`, existing Flannel CNI binaries, current host firewall state, and the node's pre-migration label and CNI status. Confirm the approved rollback can restore a Flannel CNI config and recover networking without broad firewall cleanup. The Cilium migration guide does not provide a tested rollback for this cluster's existing NetworkPolicy provider, so do not claim rollback is proven.

If the canary fails, keep that node cordoned and stop the cluster rollout. Restore only the known Flannel configuration and prior node configuration for the canary, reboot only that node if required by the reviewed recovery steps, and verify the node plus its workloads before uncordoning. Do not remove Cilium from the whole cluster, delete policy chains, use `k3s-killall.sh`, or change other nodes during a canary rollback. If the approved node recovery does not restore networking, preserve evidence and escalate rather than improvising.

## Acceptance checks

- Every node remains Ready and etcd quorum remains healthy throughout the rollout.
- Cilium is healthy on every intended node; each migrated Pod uses `10.44.0.0/16`, while unmigrated Flannel Pods remain reachable.
- DNS, ClusterIP and Pod-IP traffic, egress, storage, Traefik, and Authentik work across both migrated and unmigrated nodes.
- NetworkPolicy allows the intended Traefik path and denies unrelated access to Mini QR through both Service and Pod IPs.
- No drain bypasses a PDB, and every reboot is limited to one node at a time.
- A failed canary can be returned to a Ready Flannel node using only the reviewed rollback steps.

## Official references

- [K3s basic network options](https://docs.k3s.io/networking/basic-network-options)
- [K3s networking services](https://docs.k3s.io/networking/networking-services)
- [Cilium 1.20.5 installation using K3s](https://docs.cilium.io/en/v1.20/installation/k3s/)
- [Cilium 1.20 Kubernetes requirements](https://docs.cilium.io/en/v1.20/network/kubernetes/requirements/)
- [Cilium 1.20 cluster migration guide](https://docs.cilium.io/en/v1.20/installation/k8s-install-migration/)
- [Cilium 1.20 system requirements](https://docs.cilium.io/en/v1.20/operations/system_requirements/)
- [K3s server networking defaults](https://docs.k3s.io/cli/server)
- [Cilium per-node configuration](https://docs.cilium.io/en/stable/configuration/per-node-config/)
