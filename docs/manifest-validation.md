# Manifest validation

The `manifests` job of the `ci` workflow builds Kustomize roots, renders production aggregates and runs kubeconform. Schema checks currently allow missing external schemas; passing CI is not proof that every custom resource was schema-validated. HelmRelease resources are checked as resources, not expanded into chart-generated Pods. Live rollout, routing, backup and recovery checks remain separate.

## Direct-manifest policy check

The workflow runs `scripts/validate-manifest-policy.py` against the pull request's base revision, the previous commit on pushes, or main for manual runs. It compares stable resource/container/rule identities and rejects new violations; it does not declare existing debt compliant. Fixing a violation removes it from the next base, so reintroducing it is rejected. Renaming a noncompliant resource is treated as new debt and needs remediation rather than a blanket exemption.

The check builds the application, infrastructure and monitoring production aggregates. For direct Pods, Deployments, StatefulSets, DaemonSets, Jobs and CronJobs, it checks non-root execution, no privilege escalation, dropped capabilities, privileged mode and literal environment values. Readiness is checked for regular long-running containers, not init or batch containers. It also reports ConfigMaps, ExternalSecrets and ingress resources stored under base directories. These are a subset of repository rules, not a full security audit. Database layout, file-generator conventions, writable paths, capability additions and image compatibility still require review.

Existing violations are not permanent approved exceptions. The comparison prevents additions while separate changes address the backlog. A root VPN or init container that needs a justified exception cannot silently add new debt; maintainers must review that requirement and adjust the policy deliberately. The script has no service-specific allowlist. Build or parse failures stop the check rather than produce a clean result.

For a local check, use Python 3 with `PyYAML==6.0.3` and Kustomize on PATH, then run `python3 scripts/validate-manifest-policy.py --baseline /path/to/trusted/base-checkout`. The baseline is a separate checkout of the intended target revision; do not use the candidate checkout as its own baseline to claim regression coverage. Temporary mutation checks verified that introducing privilege escalation in a rendered workload fails and restoring it passes; malformed YAML fails closed. Those checks are scratch evidence, not committed service-specific tests.
