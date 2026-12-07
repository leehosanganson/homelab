# Langfuse operations

Langfuse is the self-hosted LLM tracing and evaluation service at [langfuse.homelab.leehosanganson.dev](https://langfuse.homelab.leehosanganson.dev). It collects traces from coding agents and LLM clients, and hosts datasets, experiments, and scores for evaluating harnesses, models, and skills. This page describes the configured state in Git; it is not evidence of a live rollout.

## Components

| Component | Source | Notes |
| --- | --- | --- |
| Web and worker | `langfuse` HelmRelease, chart `langfuse/langfuse` | Configured in `kubernetes/apps/langfuse/overlays/default/values.yaml` |
| PostgreSQL | CloudNativePG `langfuse-db` | Users, projects, API keys, prompts, datasets; Barman backups to `lhshomelabbackup/langfuse` |
| ClickHouse | `langfuse-clickhouse` StatefulSet | Single node; traces, observations, and scores; 20 Gi `synology-retain` volume |
| Valkey | Bundled chart sub-chart | Queue and cache; no durable data |
| Object storage | Garage bucket `langfuse` in `monitoring` | Raw event uploads under `events/` |

ClickHouse runs as a plain StatefulSet instead of the chart's operator-managed cluster. The chart option needs the ClickHouse operator and a three-node Keeper ensemble, which does not fit the cluster's memory budget. Browsers download batch exports and attached media through presigned URLs, and those URLs point at the cluster-internal Garage endpoint. Batch exports are therefore disabled. The chart cannot turn off media upload, so traces that attach images or files will not show them in the UI; plain text traces are unaffected.

## Prerequisites before the first rollout

Create these Azure Key Vault secrets. Use URL-safe values for passwords, because Langfuse builds connection strings from them.

| Key Vault secret | Value |
| --- | --- |
| `langfuse-salt` | `openssl rand -base64 32` |
| `langfuse-encryption-key` | `openssl rand -hex 32` |
| `langfuse-nextauth-secret` | `openssl rand -base64 32` |
| `langfuse-clickhouse-password` | `openssl rand -hex 24` |
| `langfuse-db-username` | `langfuse` |
| `langfuse-db-password` | `openssl rand -hex 24` |
| `langfuse-garage-s3-access-key` | Garage key ID, from the commands below |
| `langfuse-garage-s3-secret-key` | Garage secret key, from the commands below |
| `langfuse-blob-sas` | SAS token for the `langfuse` container in `lhshomelabbackup` |
| `langfuse-init-user-email` | Admin login email |
| `langfuse-init-user-password` | Admin login password |
| `langfuse-init-project-public-key` | `pk-lf-` followed by a random string |
| `langfuse-init-project-secret-key` | `sk-lf-` followed by a random string |

Create the `langfuse` blob container in the `lhshomelabbackup` storage account. Then create the Garage bucket and a key scoped to it:

```bash
kubectl -n monitoring exec garage-0 -c garage -- /garage bucket create langfuse
kubectl -n monitoring exec garage-0 -c garage -- /garage key create langfuse
kubectl -n monitoring exec garage-0 -c garage -- /garage bucket allow --read --write langfuse --key langfuse
```

`key create` prints the key ID and secret key once. Store them in Key Vault as shown above.

On first start, Langfuse creates the `Homelab` organization, the `Agent Evals` project with the configured API keys, and the admin user from the `LANGFUSE_INIT_*` values. Public sign-up is disabled.

## Verify a rollout

```bash
kubectl -n langfuse get externalsecret
kubectl -n langfuse get cluster langfuse-db
kubectl -n langfuse get pods
kubectl -n langfuse logs deploy/langfuse-web --tail=50
kubectl -n langfuse logs deploy/langfuse-worker --tail=50
```

Expect every ExternalSecret to report `SecretSynced`, the CNPG cluster to be healthy, and all pods to be ready. The web log should show that the PostgreSQL and ClickHouse migrations finished. Then sign in with the admin credentials and send one test trace using the project API keys.

## Backup coverage

PostgreSQL has daily Barman backups with seven-day retention. ClickHouse trace data and the Garage `events/` prefix are not backed up: the `langfuse` namespace is not in the Velero schedule, and a retained Synology volume is not an independent backup. Treat trace history as rebuildable. Keep important evaluation datasets reproducible from their source.
