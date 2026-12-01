# Complete the K3s Cilium cleanup

Use this procedure to finish the transition from Flannel and K3s's policy controller. It requires a reviewed change and maintenance approval. This document is not evidence that host cleanup has run. Do not use it to install a new cluster or recover a broken cluster.

Cilium uses `10.44.0.0/16`, Geneve UDP `6081`, and the K3s CNI paths. Kube-proxy remains enabled. Flux owns the HelmRelease through `infra-production`. The Helm values now enable CNI globally; migration labels are no longer required. The old `cilium-node-config` override remains temporarily; its settings match the global CNI settings. Keep it until the new Helm revision has been verified on every node.

## Preconditions

1. Record the Git revision, node readiness, Cilium status on every node, Flux status, workload health, and current disruption budgets. Stop on degraded health or a blocked eviction.
2. Confirm every non-host-network workload uses a Cilium address and has a Ready Cilium endpoint. Run the [network acceptance checks](k3s-cilium-acceptance-tests.md). Save the results and application-specific DNS, ingress, egress, and storage checks.
3. Investigate repeated Cilium restarts before further host cleanup. Correlate previous container termination times and logs with node events, kubelet/K3s logs, memory pressure, and reboots. Simultaneous restarts do not establish a Cilium defect.
4. Back up each host's K3s configuration, CNI files, routes, and IPv4/IPv6 firewall rules. Identify the exact legacy chains and references to remove. Obtain a reviewed host-specific cleanup and rollback patch; this runbook deliberately provides no blanket firewall deletion command.

## Ordered changes

1. Reconcile the reviewed global-CNI values and wait for the Cilium HelmRelease and all agents to be Ready. Confirm effective agent configuration writes `05-cilium.conflist` on every node. Run acceptance again. Do not change IPAM pools or masks.
2. After step 1 has passed on the deployed revision, use a separate PR to replace the node-config overlay's resources with `resources: []`. Keep its Flux owner and path. Wait for that revision to reconcile and verify `kube-system/k3s-cilium-migration` is absent. A third PR can then remove the empty directory, `fluxcd/clusters/production/cilium-node-config.yaml`, and its root reference. Remove obsolete node labels only after confirming recreated agents no longer depend on them. `dependsOn` alone does not guarantee same-revision ordering; do not combine these retirement steps.
3. In a separate reviewed host change, set `--flannel-backend=none` and `--disable-network-policy` on every K3s server. Use the [NixOS rebuild procedure](iac-nixos-configurations.md#2-rebuilding) for NixOS hosts and an explicitly reviewed persistent configuration for the Ubuntu GPU host. Roll out one host at a time with normal eviction and fresh disruption-budget checks. Preserve kube-proxy and control-plane quorum.
4. Disabling the controller does not remove its existing iptables rules. Apply only the reviewed, host-specific legacy-rule cleanup, with a saved rollback and validation after each host. Do not flush firewall tables or run `k3s-killall.sh`. Keep the Cilium host-mark workaround until both the legacy rules and its necessity have been checked.
5. Remove the host-mark rule and its regression test in a separate reviewed change only after host-to-pod probes, Flux chart fetches, application health, and allowed/denied policy checks pass without it. Keep Cilium-required kernel modules and peer-scoped Geneve/health access.
6. Trace source-controller traffic before removing `source-controller-cilium-bootstrap`. Its narrow `10.42.0.0/32` exception has an unproven packet path and previously coincided with chart-fetch recovery. Verify chart fetches and Flux health without the exception in an approved window; restore the reviewed exception if that change fails. Do not broaden it.
7. Review the old `ipv4NativeRoutingCIDR: 10.42.0.0/16` masquerade exemption, Flannel routes/files, and UDP `8472` allowance only after legacy networking is absent. Change them separately from policy-provider cleanup and verify source addresses, DNS, external access, NodePort/ServiceLB, and storage paths.

## Monitoring and final checks

The monitoring overlay defines a Cilium PodMonitor and restart/target-down alerts. Agent metrics use TCP `9962`; operator metrics use TCP `9963`. The NixOS configuration permits those ports only from peer node IPs. With the current iptables masquerade configuration, a live capture showed remote scrapes arriving on the LAN interface from Prometheus's node IP, not its Pod IP. Recheck the packet source after changing masquerading or host routing. Before accepting monitoring, verify the actual source addresses, apply the reviewed NixOS configuration, and configure equally narrow persistent rules on the Ubuntu GPU host if required. Confirm every expected target is scraped and the alerts are loaded; a manifest alone does not prove collection.

Before calling cleanup complete, test a new or rebuilt node without a migration label, a controlled reboot, same-node and cross-node policy denial, large-packet traffic, and required application paths. Record the revision and results in the PR. Keep local recovery access and the previous NixOS generations available until the agreed observation period ends.

## Stop and recovery

Stop on an unexpected allowed connection, a failed required connection, agent errors, Flux degradation, or lost node readiness. Keep Cilium policy enforcement enabled. Do not revert it to `never` as a convenient rollback. Restore only the failing step's reviewed Git or host-rule change using the saved materials; do not reintroduce Flannel on already-running Cilium workloads by guesswork. If the rollback is not established, preserve evidence and escalate before touching another node.

References: [Cilium on K3s](https://docs.cilium.io/en/stable/installation/k3s/), [K3s policy-controller cleanup](https://docs.k3s.io/networking/networking-services#network-policy-controller), and [Flux dependencies](https://fluxcd.io/flux/components/kustomize/kustomizations/#dependencies).
