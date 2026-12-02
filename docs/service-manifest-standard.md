# Service Manifest Standard

Use this standard for new Kubernetes services and focused changes to existing services. It defines the intended layout, not a claim that every older service already follows it. Follow [AGENTS.md](../AGENTS.md) for repository rules and [Add a service](runbooks/add-service.md) for the ordered procedure.

## Scope and evidence

**Configured** means the resource is declared in Git and selected by an aggregate. **Historical** means a document records an earlier configuration or operation. **Live-verified** means an operator checked the target cluster at a recorded time and revision. A manifest, successful render, or old runbook does not prove live health, backup coverage, or a completed migration.

## Placement and selection

- `kubernetes/apps/<service>/`: end-user applications.
- `kubernetes/infra/<service>/`: cluster foundations, operators, and shared infrastructure.
- `kubernetes/monitoring/<service>/`: metrics, logs, dashboards, and related monitoring services.

Use `base/` for reusable workload definitions and `overlays/default/` for environment-specific configuration. The `default` directory is a service overlay name, not a separate deployment environment. Production normally selects it from `kubernetes/<category>/overlays/production/kustomization.yaml`. Some existing infrastructure uses `overlays/production/` directly; follow that component's established path for focused changes rather than renaming it.

Keep the existing aggregate model: `apps-production`, `infra-production`, and `monitoring-production` point to their category's production overlay under [fluxcd/clusters/production](../fluxcd/clusters/production/). Add a service overlay to the appropriate aggregate's `resources` list. This standard does not change Flux topology or introduce per-service Flux resources. Removal from an aggregate can prune live resources, including stateful resources; review that risk before removal.

## Base and overlay responsibilities

| Location | Contents |
| --- | --- |
| `base/kustomization.yaml` | Reusable resource list; plain workload manifests or a HelmRelease |
| `base/` | Deployment, Service, reusable PVC definitions, and other environment-neutral resources |
| `base/db/` | Database workload, Service, reusable storage, or CloudNativePG Cluster definitions, with a local `kustomization.yaml` |
| `overlays/default/kustomization.yaml` | Base reference, overlay resource list, generators, and targeted patches |
| `overlays/default/` | Non-sensitive configuration, ExternalSecret references, Helm values files, routes, certificates, and environment-specific storage patches |
| `overlays/default/db/` | Environment-specific database configuration, secrets, backup resources, and storage patches, with a local `kustomization.yaml` when used as a resource directory |

Group database files under `db/` in both layers. The base includes its database base; the service overlay includes its database overlay where needed. Do not reference that database base a second time from the overlay and produce duplicate resources. A patch is a `patches` entry, not a standalone resource. Older layouts such as `immich/base/db.yaml` and environment-specific resources in `n8n/base/db/` are legacy examples, not templates for new services; this documentation does not move them.

Keep routes, hostnames, TLS (Transport Layer Security) certificate settings, and authentication choices in the overlay. Put environment-specific storage classes, capacity, NAS paths, and static volume bindings there too, as resources or patches to reusable base PVCs (PersistentVolumeClaims). Keep cluster-scoped PVs (PersistentVolumes) explicit and review their ownership and reclaim policy separately.

## Plain manifests or Helm

Use plain Deployment and Service manifests when they are the appropriate maintained interface; see [Mini QR's base](../kubernetes/apps/mini-qr/base/kustomization.yaml). Follow the container security rules in AGENTS.md, including non-root execution and dropped capabilities. Keep non-sensitive environment settings in an overlay ConfigMap and use `envFrom` or `valueFrom` references; do not add literal values under container `env`.

Use a Flux HelmRelease when the service has a suitable chart; see [Immich's release](../kubernetes/apps/immich/base/release.yaml) and [values generator](../kubernetes/apps/immich/overlays/default/kustomization.yaml). Pin the chart version, reference a declared HelmRepository, and keep environment-specific values in the overlay. Shared chart sources are declared under [infra/helm](../kubernetes/infra/helm/). Do not confuse a local Kustomize build of a HelmRelease with a render or test of the chart's workloads.

## Configuration and secrets

Use `overlays/default/configmap.yaml` for non-sensitive key/value configuration and list it under overlay `resources`. Keep ExternalSecret manifests in overlay `secrets.yaml`; they reference the approved external secret store without putting credential values in Git. Put database-only secret references in the database overlay. Confirm referenced keys exist through the approved secret workflow before rollout; do not print their values.

For mounted configuration files and Helm values, keep the source file in the overlay and use `configMapGenerator` with `files:`. For an approved file-based Secret, use `secretGenerator` with `files:` and an approved non-committed source; never commit plaintext secret material. Do not hand-write file content into manifest `data` or `binaryData` blocks. Prefer ExternalSecret references for externally managed credentials; a generator does not make a plaintext source safe to commit.

Match generator names to workload volume references or HelmRelease `valuesFrom`. Set `disableNameSuffixHash: true` for fixed-name references as required by AGENTS.md. Helm values ConfigMaps in the current examples also carry `helm.toolkit.fluxcd.io/watch: "true"`. Confirm how the workload reloads changed configuration; a stable ConfigMap name alone does not restart a Pod.

## Namespace ownership and ForwardAuth exception

Declare each Namespace once in the appropriate aggregate or existing owner. Application namespaces are collected under [apps production namespaces](../kubernetes/apps/overlays/production/namespaces/); monitoring has a [production Namespace resource](../kubernetes/monitoring/overlays/production/namespace.yaml). For infrastructure, inspect the selected component and aggregate before adding a Namespace. Do not duplicate a shared Namespace in every service or assume a `namespace:` transformer creates it. Include any required aggregate LimitRange or other namespace policy in the review.

A single-namespace overlay may set `namespace:` when that matches every namespaced resource it contains. **ForwardAuth is a mixed-namespace exception:** keep the protected route, Middleware, direct-access controls, and explicit Certificate in the application namespace, but keep `callback-ingressroute.yaml` beside them in the service overlay with explicit `metadata.namespace: authentik`. The callback reaches the local outpost Service and must not use ForwardAuth middleware itself.

Do not set a blanket top-level `namespace:` on that mixed overlay or its enclosing aggregate. Keep its base namespace-neutral and use targeted namespace patches for the application's base resources. Do not relocate the callback into Authentik's service directory or create another aggregate entry for it. Review both namespaces in the rendered aggregate. [Mini QR's overlay](../kubernetes/apps/mini-qr/overlays/default/kustomization.yaml) shows the configured pattern; the [authentication onboarding runbook](runbooks/authentik-service-onboarding.md) defines authorization, certificate cutover, direct-access checks, and the Mini QR staged safety gate. Native OpenID Connect (OIDC) uses the application's own callback, not this outpost route.

## Storage and backup decisions

Record whether the service is stateless, can rebuild its data, or needs persistent storage. For persistent data, record the volume owner, capacity, storage class, reclaim policy, backup method, retention, recovery objective, and restore evidence or an explicit untested gap. Cover both application files and database data. A retained NAS volume is not an independent backup.

Inspect the actual [Velero schedule](../kubernetes/infra/velero/overlays/default/backup-schedule.yaml), including namespace and resource filters. Its `defaultVolumesToFsBackup` is false; pod-volume file backup needs the appropriate annotation and successful backup records. Aggregate `backups: enabled` labels alone do not prove coverage. A new namespace is not automatically included in the explicit schedule list.

For CloudNativePG (CNPG) databases, review the ObjectStore, scheduled backup, secret references, and write-ahead log archiving separately from PVC/object backup. For another database engine, choose and document a consistent backup method rather than assuming CNPG applies. Configuration is not a successful backup or a tested restore. Follow the [cluster recovery boundaries](runbooks/cluster-recovery.md), which require a separate approved database recovery and cutover plan; a Git revert does not restore data.

## Validation and handoff

Render the service overlay and its production aggregate locally, inspect namespace and cross-resource references, then run the schema checks in [flux-validate](../.github/workflows/flux-validate.yml) for a manifest change. Missing schemas are ignored by that workflow and CRD definitions are skipped; success is not complete schema or live coverage. Documentation-only changes do not trigger that path-filtered workflow by themselves.

Use [Add a service](runbooks/add-service.md) for local commands, review evidence, approved rollout, and rollback. Link operational instructions from the [documentation index](README.md), and label configured, historical, and live-verified evidence clearly.
