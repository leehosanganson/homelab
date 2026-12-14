# Technitium DNS cluster

This runbook covers the two NixOS Technitium DNS servers described in the
flake. It documents a manually initialized cluster and the declarative DNS
state that the NixOS hosts reconcile when they are running as its primary.

| Host | VM ID | Proxmox node | Static IPv4 | vCPU / memory / disk |
| --- | ---: | --- | --- | --- |
| `technitium-1` | 211 | `pve01` | `192.168.1.211` | 2 / 2048 MiB / 20 GiB |
| `technitium-2` | 212 | `pve04` | `192.168.1.212` | 2 / 2048 MiB / 20 GiB |

The VMs use the `local-lvm` datastore. Their NixOS configuration is in
`nixos/hosts/technitium-{1,2}`, the shared service/firewall and reconciliation
policy is in `nixos/modules/technitium.nix`, and the reconciliation program and
mocked API tests are in `nixos/scripts/`.

## Network and management access

Technitium DNS clustering synchronizes configuration between nodes; each node
still answers DNS independently. The upstream clustering design uses encrypted
node-to-node TLS (DANE-EE) on the Technitium web-service port. The NixOS module
opens DNS TCP/UDP port 53 to routed clients, without a source-subnet restriction,
and permits HTTPS TCP port 53443 only from the other configured Technitium
node. Admin HTTP TCP port 5380 is permitted only on `eth0` from the HAProxy
hosts (`192.168.1.251`, `.252`, and `.253`); it is not open to general clients.
The HAProxy HTTPS routes use the wildcard certificate and forward HTTP to each
node's port 5380:

- `https://technitium-1.infra.leehosanganson.dev` → `192.168.1.211:5380`
- `https://technitium-2.infra.leehosanganson.dev` → `192.168.1.212:5380`

These browser routes are available after the HAProxy and Technitium NixOS
configurations have been activated. TLS terminates at HAProxy; its backend
connection to Technitium uses HTTP on the private network. HTTPS port 53443
remains peer-only and is not the browser backend. Because these resolvers use
private IP addresses, perimeter routing and firewalls must prevent DNS, admin,
and peer traffic from being exposed to the public internet/WAN; do not add
public port forwarding. SSH remains key-only under the shared NixOS hardening
policy.

Before the proxy route is available, or when direct local access is needed, use
an SSH local port forward to loopback, for example:

```sh
ssh -L 5380:127.0.0.1:5380 ansonlee@192.168.1.211
```

Then open `http://127.0.0.1:5380` locally. Use the corresponding IP for the
second server. A local forward to `127.0.0.1:53443` can be used for HTTPS after
Technitium enables it. Protect the initial administrator account and use
Technitium's HTTPS/DANE-protected cluster connection for node-to-node traffic.
Do not add broad firewall access for the admin web service.

## Manual cluster initialization and join

Both hosts use the approved, fixed cluster identifier
`technitium-cluster.infra.leehosanganson.dev`. Technitium does not let this
identity change after initialization. Do not use another identifier.

Cluster creation and joining remain manual. Do not automate either action.
After both nodes are installed and reachable on their static IPs:

1. Configure administrator access and the HTTPS service in Technitium's web
   console. Upstream recommends a valid certificate before cluster
   initialization where available. If it is unavailable, review Technitium's
   certificate-validation options and risks before proceeding; the cluster
   uses DANE-EE for node-to-node authentication after joining.
2. Log in to `technitium-1`, then use **Administration > Cluster > Initialize >
   New Cluster**. Set the cluster domain to
   `technitium-cluster.infra.leehosanganson.dev` and the primary IP to
   `192.168.1.211`.
3. Log in to `technitium-2`, then use **Administration > Cluster > Initialize >
   Join Cluster**. Enter the primary node address `192.168.1.211` and the
   joining node's own address `192.168.1.212`. Provide the primary
   administrator credentials in the UI only.
4. Confirm both nodes appear in the cluster, the secondary synchronizes, and
   DNS answers on both addresses. Check DNS and cluster logs for TLS/DANE or
   zone-sync errors.

The cluster reconciler does not initialize or join nodes. It checks the local
cluster state on every run. It makes no API writes unless the cluster is
initialized, the reported cluster domain exactly matches the fixed identifier,
and the local node is explicitly reported as `Self` with role `Primary`. An
uninitialized, mismatched, secondary, unavailable, or unauthorized node fails
that run. The systemd timer tries again in five minutes. After promotion, the
new primary passes the same check and reconciles; the former primary stops
writing as soon as it is no longer reported as primary.

## Declarative DNS and block lists

The shared NixOS module owns the desired state through its non-secret
`homelab.technitium.clusterDomain`, `blockListUrls`, `allowedDomains`,
`forwarders`, and `zones` options. It serializes those values into a JSON file
in the Nix store. The Python reconciler reads that file at runtime; it contains
no desired DNS data constants. The API token remains external and is loaded
only at runtime from the SOPS credential.

The primary reconciler sets only `enableBlocking=true`, the exact block-list
URLs below, and the forwarders. Other Technitium settings are not submitted to
the settings API and remain unchanged. It submits a setting only when the
current value differs.

- Hagezi Pro: `https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@latest/adblock/pro.txt`
- Hagezi Popup Ads: `https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@latest/adblock/popupads.txt`
- Hagezi Fake: `https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@latest/adblock/fake.txt`
- Hagezi NSFW: `https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@latest/adblock/nsfw.txt`
- Allow list: `!file:///nix/store/<hash>-technitium-allowlist.txt`

Technitium reads a block-list URL that starts with `!` as an allow list. A
listed domain and all its subdomains are never blocked. The module writes the
`allowedDomains` option (`dmhy.org` and `assrt.net`, which the media apps use
and Hagezi NSFW blocks) to a file in the Nix store. Both hosts have that file
because the reconciler configuration refers to it. A change to the list
changes the store path, so the URL changes and both nodes reload their lists.
Deploy `technitium-2` no later than `technitium-1`: if the secondary gets the
new URL before it has the file, it logs that the allow list was not found and
does not apply it until its next list update (every 24 hours).

The reconciler sets the forwarders to `1.1.1.1` and `9.9.9.9` over UDP, the
same upstream servers that Pi-hole used. The cluster syncs this setting to the
secondary. Without forwarders, Technitium resolves names itself from the root
servers, which gave occasional `SERVFAIL` answers that Pi-hole did not give.

It also ensures that `home.lab` and `homelab.leehosanganson.dev` are Primary
zones and members of the auto-created catalog
`cluster-catalog.technitium-cluster.infra.leehosanganson.dev`. The module's
`zones` option declares the 17 `home.lab` host-to-address mappings and the apex
and wildcard A records in `homelab.leehosanganson.dev`; both latter records
point to `192.168.1.250`.

The reconciler adds missing address records with overwrite disabled. It does
not replace whole zones or delete records. Technitium does not provide a
reliable ownership marker for these records in this workflow, so an existing
record with a different address is retained and the desired address is added
beside it. Review such conflicts manually if an exact single-address answer is
required. Removing obsolete managed records is also a manual cleanup task.

Before any writes, reconciliation fails if a target zone is disabled, an exact
desired A record is disabled, or duplicate exact desired records make the
current state ambiguous. Enable the zone or record, or remove duplicate records
in Technitium, then let the timer retry.

## Enabled configuration and deployment gate

`homelab.technitium.reconciliation.enable` is set to `true` in both host
configurations. Building those configurations does not activate them. Until a
gated NixOS deployment activates a host, its reconciler service and timer do
not run. Activation enables a timer that can write the declared block-list,
zone-membership, and DNS-record state, so treat deployment as a write operation.
Do not activate either host until the deployment gate below is satisfied.

The SOPS key `technitium-api-token` is present in the secrets source pinned by
`nixos/flake.lock`. The credential value is not stored in this repository or
Nix. It is read at runtime from that external SOPS file. Keep it as a
Technitium API token for a dedicated account, not an administrator password.
Do not put its value in a tracked file, Nix option, command argument,
environment variable, or URL.

Create the token through Technitium for a dedicated account with only the
permissions needed by the reconciler. The account needs Administration: View
(for cluster state), Settings: View and Modify, Zones: View and Modify, Zone:
View and Modify, and Zone: Delete (needed by the zone-options API). The token
is sent only in the HTTP `Authorization: Bearer` header. Systemd's
`LoadCredential` passes the SOPS-managed file to the process through its
credential directory; the program does not print it or include it in request
URLs.

The reconciler is safe to retry. If cluster, settings, zone, or record checks
fail during read-only preflight, the run makes no changes. An invalid token or
API outage at that stage also fails before writes. A later connection or
permission failure can occur after an earlier API write; the timer retries,
and each operation converges without duplicating exact existing records.
Successful runs only add or adjust the desired settings, catalog membership,
and missing records.

### Deployment gate

Before activating either enabled host configuration, repeat a read-only
preflight against the exact cluster domain and verify the intended primary,
connected secondary, required API permissions, and current desired-zone state.
Confirm that the token works on both nodes and that no conflicting or disabled
zones or desired records block safe reconciliation. Then evaluate and build
both host configurations. Only a separately authorized NixOS activation starts
the timer and allows reconciliation writes; do not run activation as part of
these build-only checks.

## Verification

Run the mocked API tests from the repository root:

```sh
python3 nixos/scripts/test_technitium_reconcile.py
```

They cover cluster and primary-role gates for both `nodes` and `clusterNodes`,
missing or malformed node data, API and authorization failures, exact
block-list and forwarder settings, writes of drifted settings only, the state
returned after a JSON settings write, preservation of unrelated settings and
DNS records, zone/catalog membership,
disabled-zone and disabled-record preflight, duplicate-record detection,
idempotence, and bearer-token handling. They do not connect to either server.

NixOS configurations can be evaluated and built without applying them from the
`nixos/` directory:

```sh
nix eval .#nixosConfigurations.technitium-1.config.system.build.toplevel.drvPath
nix eval .#nixosConfigurations.technitium-2.config.system.build.toplevel.drvPath
nix build .#nixosConfigurations.technitium-1.config.system.build.toplevel --no-link
nix build .#nixosConfigurations.technitium-2.config.system.build.toplevel --no-link
```

These checks do not access live Technitium nodes, initialize or join the
cluster, or activate the configurations. To verify live DNS after a separately
authorized setup, query both resolver addresses for a selected `home.lab` name,
the `homelab.leehosanganson.dev` apex, and a subdomain wildcard match. Also
confirm in the Technitium console that both zones are catalog members and that
the blocking configuration contains exactly the URLs above and the
forwarders are `1.1.1.1` and `9.9.9.9`.

Technitium clustering is not client failover. Configure each DNS client with
both `192.168.1.211` and `192.168.1.212` in its resolver list, with the desired
per-client ordering. The time and conditions for trying a secondary resolver
are client-dependent; listing both addresses does not guarantee immediate
retry or failover. The UCG Fiber router hands out both addresses through DHCP.
NixOS hosts with static `networking.nameservers` list `192.168.1.211` and
`192.168.1.212`; the k3s nodes add `1.1.1.1` as a last resort. Pods whose DNS
policy is `Default`, such as CoreDNS, copy the node's `resolv.conf` when they
start, so restart them after a node's resolvers change. There are no
subnet-based policy groups: all clients use the same DNS service policy.

## Recovery and change safety

The cluster has one primary node. If it is unavailable but unrecoverable,
Technitium provides a manual **Promote To Primary** action on a secondary node.
Promotion removes the old primary from the cluster; it is a recovery operation,
not automatic failover. Verify the old primary's state and plan how it will be
rejoined or rebuilt before promoting. Keep backups of any data that is not
replicated by cluster configuration, and validate zone state after recovery.

Do not run OpenTofu apply, provision these VMs, alter existing Pi-hole
configuration, or change client resolver settings as part of this work. VM
provisioning and NixOS installation follow the existing
[IaC runbooks](iac-terraform-opentofu-provisioning.md) and
[iac-nixos-configurations.md](iac-nixos-configurations.md) when separately
authorized.
