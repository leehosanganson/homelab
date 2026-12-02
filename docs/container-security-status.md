# Container security status

This change enforces container-level non-root execution, no privilege escalation, and dropping all Linux capabilities for direct application containers that already declare a non-zero user ID, either on the Pod or the container. It does not change those user IDs. The SearXNG configuration init container no longer runs privileged: its existing root-owned copy and ownership change retain only `CHOWN` after dropping all other capabilities.

## LinuxServer startup regression

Live monitoring after the hardening merge found Bazarr, Lidarr, Prowlarr, qBittorrent, Radarr and Sonarr failing during s6-overlay startup. The logs report that `/run` belongs to root while the process uses UID 1000 and cannot repair its permissions. The follow-up restores only these six containers' pre-hardening security settings. Their existing non-zero user IDs remain unchanged; this restores the previous configuration but does not prove recovery or resolve the original hardening gap. Other containers retain their new restrictions. Live recovery must be checked after a separately approved merge.

## Remaining review work

The repository rule in `AGENTS.md` is the target, not a claim that every current workload meets it. Images without an explicit non-zero user ID need an image-specific compatibility check before enforcement. This includes init processes, database entrypoints, VPN containers, device access, and images that create their own users. Helm-generated Pods are outside the direct-manifest test. These are unresolved gaps, not permanent approved exceptions.

The SearXNG setup container still runs as root to copy the mounted configuration and change its owner. Its scope is restricted to the configuration mounts. Before copying, it takes ownership of the writable configuration directory so a repeated init run can replace previously copied files with only `CHOWN`; it returns ownership to 977:977 afterward. A future non-root copy design must prove correct volume ownership before removing this temporary root requirement. The Gluetun VPN containers require separate review of network administration, tunnel device access, and startup permissions. Home Assistant capability and device requirements also need their own review. Do not apply a blanket user or capability change to these workloads.

Read-only root filesystems and readiness probes are not added here. Each application needs its writable paths and a meaningful health check identified first. No live rollout, image startup, VPN leak, device-access, or readiness test was performed. Keep the PR draft until the affected workloads have been checked in an approved isolated environment.

## Verification

Temporary before-and-after checks built the production application aggregate and inspected rendered container boundaries for workloads with an explicit non-zero user ID. They also checked that the SearXNG setup container is not privileged and retains only `CHOWN`. These audit-specific checks are not added to the repository test suite. Use `kustomize build kubernetes/apps/overlays/production` for the existing manifest build check. A scratch user-namespace check reproduced a failed second copy with only `CHOWN`, then verified two copies with the ownership-reset command and final owner 977:977. This used host tools, not the pinned BusyBox image or a Kubernetes Pod. Static verification and this focused check cannot prove application compatibility.
