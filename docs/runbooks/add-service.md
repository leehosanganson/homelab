# Add a Service

Use this runbook to add one service to an existing production aggregate. The outcome is a reviewed manifest change with local evidence and, only after approval, a verified rollout or a safe rollback. Do not use it to bootstrap a cluster, recover lost data, migrate the platform, or bypass a service-specific cutover gate.

## Prerequisites and stop conditions

- Read [AGENTS.md](../../AGENTS.md), the [manifest standard](../service-manifest-standard.md), and the nearest service examples. Identify the service owner, category (`apps`, `infra`, or `monitoring`), namespace owner, image or chart version, dependencies, and intended clients.
- Have Git and Kustomize available for local checks. For schema checks, use the tool versions pinned in [ci-tools](../../.github/actions/ci-tools/action.yml) and the schema settings in the [`manifests`](../../.github/workflows/manifests.yml) workflow. Its CI (continuous integration) checks do not prove live behavior.
- Record configuration and external secret references, route and authentication design, persistent data and backup decisions, success criteria, rollout window, and a rollback target. Never include credential values in review evidence.
- Obtain separate approval before any merge that triggers deployment or any live test. This written procedure does not grant it. For live checks, confirm the Kubernetes context, namespace, aggregate, expected revision, and authorized access first.

Stop if namespace ownership, credentials, backup requirements, dependencies, rollout authorization, or data preservation is unclear. Stop on unexpected local output. Resolve the issue before retrying; do not use direct cluster applies to bypass review.

## 1. Plan the change locally

From the repository root, inspect `git status --short` and the relevant `kubernetes/<category>/overlays/production/kustomization.yaml`. Preserve unrelated work. Choose an unused service name or confirm this is an approved extension of the existing service. Identify the aggregate that owns it and check for duplicate resource names and namespace declarations.

Record whether the service is plain manifests or a HelmRelease, stateless or stateful, internal or routed, and native OIDC or ForwardAuth if needed. Use the [authentication onboarding runbook](authentik-service-onboarding.md) for provider bindings, allowed and denied users, callback behavior, TLS, and bypass checks. Mini QR's staged cutover gate takes priority over this general procedure.

## 2. Write the service manifests

Create `base/` and `overlays/default/` under the chosen category. Follow the [manifest standard](../service-manifest-standard.md) for database grouping in both layers, configuration generators, ExternalSecrets, storage, namespace ownership, and Helm sources. Add only the service overlay to the existing category production aggregate. Do not change Flux topology.

For ForwardAuth, keep the callback file in the same service overlay with namespace `authentik`. Keep app resources explicitly in the app namespace and use targeted patches, not a blanket namespace transformer. For native OIDC, use the application's vendor-defined callback instead.

For persistent data, document backup selection and recovery limits before enabling writes. If changing a shared backup schedule or namespace policy is necessary, include that explicit change and its wider effect in review; do not assume the service is covered. [Cluster recovery](cluster-recovery.md) is a planning boundary, not proof of a tested restore for this new service.

## 3. Render and inspect locally

Run the following from the repository root. Set `CATEGORY` to the chosen category and `SERVICE` to the actual directory name. The shell checks limit the aggregate target; the service directory must already exist. These commands write only temporary local files and do not contact the cluster.

```bash
CATEGORY=apps
SERVICE=your-service
case "$CATEGORY" in apps|infra|monitoring) ;; *) exit 1 ;; esac
SERVICE_OVERLAY="kubernetes/$CATEGORY/$SERVICE/overlays/default"
AGGREGATE="kubernetes/$CATEGORY/overlays/production"
test -d "$SERVICE_OVERLAY" || exit 1
RENDER_DIR=$(mktemp -d)
printf 'Local renders: %s\n' "$RENDER_DIR"
kustomize build --load-restrictor LoadRestrictionsRootOnly "$SERVICE_OVERLAY" \
  > "$RENDER_DIR/service.yaml" || exit 1
kustomize build --load-restrictor LoadRestrictionsRootOnly "$AGGREGATE" \
  > "$RENDER_DIR/production.yaml" || exit 1
git diff --check
git diff --stat
git status --short
```

Expect both builds to exit successfully and `git diff --check` to report no whitespace errors. Inspect new files as well as the tracked diff. Do not commit the rendered bundles; they can contain generated Secret data. Remove only the temporary directory you created after review.

Inspect both rendered files for resource identities, namespaces, selectors, Service ports, configuration references, volume references, routes, certificates, backup selection, and unintended changes to other services. For ForwardAuth, verify the callback remains in `authentik`, app resources remain in their own namespace, and the callback has no auth middleware. For Helm, the output includes a HelmRelease, not the installed chart workloads; review chart values and any separate chart validation required by the service.

Run the local schema-validation command from the `Validate rendered manifests with kubeconform` step in [`manifests`](../../.github/workflows/manifests.yml) against these rendered files with the same pinned versions and schema settings. Also run any relevant repository tests. Record exact commands, tool versions, exits, missing schemas, and skipped checks. Do not call an unavailable schema check a pass. Fix local failures before requesting deployment review.

## 4. Prepare review and rollout approval

Use the actual [PR template](../../.github/PULL_REQUEST_TEMPLATE/new-pull-request.md) when preparing the reviewed change under [CONTRIBUTING](../../.github/CONTRIBUTING.md). Include the affected overlay and aggregate, local results, secret references only, namespace and backup decisions, authentication checks, expected live revision, owner, and rollback plan. Update service-specific documentation and the [index](../README.md) as needed. Distinguish configured state from tests actually performed.

Stop here until the owner approves the rollout and any live access. Normal approved merge and Flux reconciliation is the default rollout path. The [branch-testing procedure](workflows-testing-validation.md) is an optional separately approved operation that changes the shared source for all Flux Kustomizations, not an isolated service test. Review its full effect and destination render before using it. Do not use it for Mini QR's staged cutover.

## 5. Verify the approved rollout

After the approved change reaches the target, use read-only checks in the confirmed context. Record the merged revision and require the owning Flux Kustomization's current generation to be ready with that exact `.status.lastAppliedRevision`. Then check the affected workload or HelmRelease, ExternalSecret synchronization without exposing values, PVC binding, dependencies, routes, and certificate readiness. Aggregate readiness alone does not prove the application works.

Exercise the owner's functional checks, required clients, and health paths. For authentication, test unauthenticated, allowed, and denied users, callback/TLS behavior, and alternate access paths using the onboarding runbook. For backups, record successful backup evidence and remaining restore gaps separately; do not claim restore coverage from configured resources. Keep the rollout open if required checks fail.

## 6. Stop or roll back on failure

Before merge, stop and fix the branch without making live changes. After deployment, stop further rollout and notify the owner with the revision, symptoms, and redacted evidence. Use the reviewed rollback plan and a reviewed Git change through the owning aggregate, then verify the rollback revision and service checks again. Do not blindly remove a new service from a pruning aggregate: this can delete resources or detach needed storage. Preserve data and shared Namespace ownership.

A Git revert cannot undo database writes or schema migrations. If persistent data is affected, preserve the original data and use a separately approved recovery plan; do not delete a Cluster or PVC, initialize a fresh database as recovery, or treat changing bootstrap settings as an in-place restore. Follow the [cluster recovery stop boundaries](cluster-recovery.md).

For ForwardAuth failures, follow the [service-specific rollback limits](authentik-service-onboarding.md#rollback-and-safety-limits): keep only the affected service offline with direct-access controls intact, rather than restoring an unprotected route. Do not alter Authentik's own ingress, identity database, shared users, or other services as an application rollback.

## Completion record

Record the service owner, paths, namespace owner, reviewed revision, local checks and their limits, rollout approval, live checks with time/context/revision, backup and restore evidence, and rollback outcome if used. Mark unavailable or unperformed checks explicitly. Without approved live verification, hand off as **locally checked; rollout not verified**, not as a running service.
