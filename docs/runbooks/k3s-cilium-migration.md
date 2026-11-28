# Plan a K3s migration from Flannel to Cilium

## Status and scope

This document is a **migration plan, not an approved procedure**. The accompanying draft PR includes a Cilium Helm release configured for a secondary overlay, opens candidate Geneve UDP port 6081 in the shared NixOS firewall, and adds per-node CNI configuration that selects no nodes by default. Merging the PR would change production: NixOS auto-upgrades could apply the firewall change, and Flux would install Cilium and create its secondary overlay. Do not merge or reconcile it until the lab trial and other stop gates below pass and the production rollout is separately approved. Do not change K3s networking flags, disable the existing policy controller, remove Flannel, clean firewall rules, restart K3s, reboot nodes, or uncordon `k3s-work-02` based on this document alone.

The target is the existing eight-node K3s cluster. The intended outcome is Cilium-managed pod networking and Kubernetes NetworkPolicy enforcement, with the existing Traefik and Authentik routes continuing to work. This plan does not select kube-proxy replacement, change Cloudflare Tunnel, migrate other services, or change the Kubernetes Service CIDR.

## Observed starting state

A read-only inventory on 2026-11-28 found eight Ready nodes: three embedded-etcd servers, four NixOS workers, and the Ubuntu GPU worker `k3s-gpu-01`. Seven nodes run K3s `v1.36.6+k3s1`; the GPU worker runs `v1.35.6+k3s1`. All current node PodCIDRs are within `10.42.0.0/16`, and every observed Service IP is within `10.43.0.0/16`. The three NixOS server configurations have no `cluster-cidr` or `service-cidr` override; K3s documents defaults of `10.42.0.0/16` and `10.43.0.0/16`. Flannel remains the active VXLAN CNI. The full Service CIDR is therefore confirmed from the server configuration and K3s defaults, not from the API Service IP alone.

Cilium `1.20.5` is the version in its official K3s and migration guides. Its Kubernetes requirements list both 1.35 and 1.36 as e2e-tested versions, so the Kubernetes minor-version compatibility gate is closed for the live cluster. This does not replace an exact K3s lab rehearsal or prove every K3s patch-level integration.

Six NixOS hosts were reachable for read-only checks; `k3s-ctrl-02` was not checked because SSH host-key verification failed. The six reachable hosts use `/var/lib/rancher/k3s/data/cni` for CNI binaries and `/var/lib/rancher/k3s/agent/etc/cni/net.d` for CNI configuration, with `10-flannel.conflist` present. Their kernel configs include the documented core eBPF, BTF, cgroup, routing, and Geneve support. The live modules needed by Cilium's default iptables masquerading include `ip_set`, `ip_set_hash_ip`, `xt_set`, `xt_comment`, and address-type support; `geneve` and the `xt_CT` target were not loaded. This PR adds those two modules to the shared NixOS K3s module, but they still need a build, controlled activation, and live verification. SSH access to the Ubuntu GPU host was denied, so its kernel, CNI paths, and firewall remain unverified. `k3s-work-02` is Ready and schedulable.

The K3s NetworkPolicy controller and required module readiness were checked on all seven NixOS nodes after the module rollout; current-boot logs showed no matching policy-sync or iptables rule-append errors. A focused live test also confirmed that both Traefik replicas can reach Mini QR through its Service and Pod IP, while an unrelated Homepage pod is denied through both paths. This is not exhaustive testing of every policy or path, and it does not prove that kube-router policies will behave correctly on mixed Flannel/Cilium nodes. Cilium's migration guide says an existing NetworkPolicy provider is an untested migration case and disables Cilium policy enforcement during migration, so that transition remains a lab gate.

## Candidate design

- The draft HelmRelease pins Cilium chart `1.20.5`, matching the version in the official K3s and live-migration guides. The official Kubernetes requirements for Cilium `1.20` list Kubernetes 1.35 and 1.36 as e2e-tested; exact K3s integration still requires the lab trial.
- Use Cluster Pool IPAM with candidate PodCIDR `10.44.0.0/16`. This is only a proposed range; before production use, verify it does not overlap any LAN, VPN, routed, reserved, or cluster ranges. The current inventory does not prove it is unused.
- Use Geneve rather than Flannel's VXLAN overlay, on candidate UDP port `6081`. The draft opens that port in the shared NixOS firewall, but the node's existing firewall and network path must still be verified; the Ubuntu GPU host is managed separately.
- Keep kube-proxy enabled. Kube-proxy replacement is a separate change and is not required for Cilium NetworkPolicy.
- Follow Cilium's secondary-overlay migration model: first establish Cilium without taking over the CNI configuration, then migrate one node at a time through an explicit per-node configuration. The draft chart values use the K3s CNI binary and configuration paths observed on six reachable NixOS nodes; confirm them on the seventh NixOS node and the Ubuntu GPU node before installation. The `infra-production` Kustomization includes the Cilium HelmRelease and waits for it to become Ready and for the `ciliumnodeconfigs.cilium.io` CRD to be Established before the dependent `CiliumNodeConfig` Kustomization can apply. That per-node resource matches only nodes explicitly labeled `io.cilium.migration/k3s-cilium=true`. Do not apply that label through GitOps or by hand until the rollout is separately approved. Do not switch all nodes through a single uncoordinated Git or auto-upgrade rollout.
- Keep policy enforcement disabled during the network-provider transition only if an approved plan accepts that risk. Cilium documents an existing NetworkPolicy provider as an untested migration case. K3s also documents that disabling its policy controller does not remove the rules it previously created.

## Stop gates before production installation or migration

The draft PR prepares a secondary-overlay Helm release, but it is not safe to merge or reconcile that release until all gates below have evidence and an operator has separately approved the production rollout plan. The later CNI takeover and policy transition require additional approval; a merged PR does not authorize those actions.

1. **Lab trial (open):** Rehearse the exact K3s releases, embedded-etcd topology, NixOS kernel/module configuration, Ubuntu GPU host, CNI paths, current Flannel setup, storage, ingress, DNS, egress, NetworkPolicies, and rollback in an isolated representative cluster. A Kind trial alone does not validate these host and K3s differences. No lab cluster or local Kind/K3d/Minikube installation was available during this check; Docker is in use by unrelated containers and was not modified.
2. **Version support (minor-version evidence complete):** Cilium `1.20` lists Kubernetes 1.35 and 1.36 as e2e-tested. Keep the exact K3s patch integration in the lab trial; do not require Kubernetes version alignment based only on the old inventory.
3. **Network inventory (partly complete):** PodCIDR `10.42.0.0/16` and Service CIDR `10.43.0.0/16` are confirmed. The six inspected NixOS hosts have routes for their `10.42.0.0/16` pod network and `192.168.1.0/24` LAN, with no `10.44.0.0/16` route. The full LAN/VPN/routed-network inventory, the GPU node's routes and K3s config, and proof that `10.44.0.0/16` is unused remain open.
4. **Host compatibility (partly complete):** The six reachable NixOS hosts have the documented core eBPF/kernel configuration and CNI paths. The draft now loads `geneve` and `xt_CT`, which were not loaded on those hosts; build and live verification are still required. Inspect the unreachable `k3s-ctrl-02` and the Ubuntu GPU host, including their kernel features, CNI paths, cgroup configuration, and firewall behavior. Kernel version alone is not proof.
5. **Controller and rule transition:** Design and test how K3s's kube-router policy controller is disabled consistently on all three servers and how any old `KUBE-NWPLCY`/`KUBE-POD-FW` rules are identified and removed safely on every node. Do not use `k3s-killall.sh` or broad firewall cleanup as an unreviewed shortcut.
6. **Ordered rollout:** NixOS auto-upgrades are configured to switch hourly with a randomized delay of up to 15 minutes and do not reboot. Define how to prevent this shared NixOS change, including the candidate firewall rule, from activating on multiple hosts without coordination; verify how module loading behaves with kernel-module locking enabled. Verify whether the Ubuntu GPU host firewall also needs Geneve UDP port `6081` opened and arrange its separately managed change if required. Define a staged process for workers, the Ubuntu GPU node, and embedded-etcd servers; do not start with a control-plane node.
7. **Security and recovery:** In the lab, test allowed and denied policy traffic while nodes use mixed Flannel/Cilium networking, including Mini QR through Traefik and direct Service/Pod IP access. Confirm the existing kube-router policy controller continues to protect migrated and unmigrated workloads until its reviewed handoff, and rehearse a node-level rollback to Flannel. Preserve the existing Authentik route, TLS Certificate, and Secret. Define observable rollback checks before starting.
8. **Approval:** Have the exact production configuration and runbook reviewed, then obtain separate explicit authorization for each production rollout stage. A draft or merged PR is not authorization to reconcile, activate hosts, reboot, or uncordon nodes.

## Production rollout outline after all gates pass

The following outline is not executable until the stop gates are closed and the rollout is separately approved.

1. Capture fresh health, node, PodCIDR, Service CIDR, route, CNI-file, storage, ingress, DNS, and policy-enforcement baselines. Confirm control-plane quorum and workload recovery capacity. Do not proceed if a check is missing or unhealthy.
2. Apply only the approved preparatory Cilium configuration. Confirm Cilium is healthy on every intended node, its secondary overlay uses the verified distinct PodCIDR and encapsulation, no node has selected Cilium as its primary CNI, Flannel connectivity is unchanged, and the Cilium IPAM pool has no collision.
3. Select one worker with an approved workload and disruption plan. Cordon and drain it. Respect PodDisruptionBudgets and stop if an eviction is blocked; do not force deletion. Keep `k3s-work-02` cordoned unless a later separately approved decision changes that state.
4. Apply the approved per-node Cilium CNI selection for that node, then perform only the specifically approved activation or reboot step. Reboot no more than one node at a time. Verify the node's Pod IP, API access, DNS, egress, cross-node traffic, storage mounts, Traefik routing, and Cilium status before uncordoning it.
5. Test both allowed and denied NetworkPolicy traffic from representative pods on different nodes. Verify that Mini QR is reachable through Traefik and Authentik, while direct Service and Pod IP access from an unrelated pod is denied. Do not rely only on a Ready policy object or a successful HTTP request.
6. Repeat one node at a time only after the prior node passes every check. Stop on any loss of control-plane quorum, Cilium health, workload readiness, storage access, ingress, DNS, or expected policy behavior.
7. After every node has migrated and the old policy-provider rules have a tested cleanup procedure, complete the approved transition: enable Cilium policy enforcement, verify allowed and denied traffic again, remove Flannel and K3s policy-controller configuration as planned, and confirm no stale CNI or policy rules remain.
8. Record final node, PodCIDR, CNI, policy, ingress, and workload evidence. Keep the rollback procedure available until the agreed observation period passes.

## Recovery and rollback boundary

If a node fails any post-migration check, keep it cordoned and stop the rollout. Do not uncordon it or apply firewall cleanup to hide the failure. Use only the node rollback sequence proven in the lab and approved for production; it must restore a valid CNI configuration, recover that node's workloads, and preserve cluster quorum. If that sequence is not available or its preconditions are not met, stop and escalate rather than improvising.

Disabling K3s's NetworkPolicy controller does not remove its existing iptables rules. Do not manually delete `KUBE-NWPLCY` or `KUBE-POD-FW` chains until a per-node cleanup procedure has been tested and approved. Continue to treat Mini QR's direct-backend isolation as unverified until an unrelated-pod denial test passes.

## Official references

- [K3s basic network options](https://docs.k3s.io/networking/basic-network-options)
- [K3s networking services](https://docs.k3s.io/networking/networking-services)
- [Cilium 1.20.5 installation using K3s](https://docs.cilium.io/en/v1.20/installation/k3s/)
- [Cilium 1.20 Kubernetes requirements](https://docs.cilium.io/en/v1.20/network/kubernetes/requirements/)
- [Cilium 1.20 cluster migration guide](https://docs.cilium.io/en/v1.20/installation/k8s-install-migration/)
- [Cilium 1.20 system requirements](https://docs.cilium.io/en/v1.20/operations/system_requirements/)
- [K3s server networking defaults](https://docs.k3s.io/cli/server)
- [Cilium per-node configuration](https://docs.cilium.io/en/stable/configuration/per-node-config/)
