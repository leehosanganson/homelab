# Prepare a replacement-database recovery plan

Use this procedure before a planned CloudNativePG (CNPG) restore rehearsal or database cutover. Its outcome is a complete review package for one database. It does not execute recovery, authorize production changes, or establish that recovery works. Do not use it as an incident restore command sequence. The repository has no validated replacement-cluster cutover procedure; the stop gates in [cluster recovery](cluster-recovery.md#phase-4--cnpg-database-recovery) still apply.

## Prerequisites

Identify the database owner, reviewer, target namespace, original Cluster, acceptable data-loss window, and required recovery time. Obtain access to the manifest revision, backup metadata, and operational evidence without copying credentials into the plan. Use an isolated rehearsal environment and separate writable backup storage. Do not grant a rehearsal access to write to the production archive.

The declared operator is CNPG 1.28.4 and the Barman Cloud plugin is 0.7.0. Confirm the actual running versions separately; a repository pin is not deployment evidence. Match the database image, PostgreSQL major version, extensions, storage requirements and application schema. Immich uses the VectorChord PostgreSQL image and requires its extensions; the generic operator default is not a substitute.

## 1. Identify the correct backup source

Record the source Cluster, ObjectStore, storage location, WAL archive `serverName`, base-backup identifier and time, PostgreSQL major version, and requested recovery target. Record evidence that the required write-ahead log (WAL) chain is available through that target. Object existence or a healthy backup resource alone is not enough.

Compare both `spec.plugins` and `spec.externalClusters` in the source manifest. Immich currently archives to `immich-db-pg17`, but its external recovery source names `immich-db-backup`. Treat these as different archives. Stop if the chosen archive cannot be shown to contain the needed database version and writes. Do not change production archive names as a shortcut.

## 2. Define isolation and preservation

Record a new replacement Cluster name and separate new claims. Preserve the original Cluster, claims and backup data. Define a different destination archive `serverName` for any writes from the replacement; the source archive and replacement destination must not collide. Explain how storage credentials and permissions prevent rehearsal writes to production backups.

List every Flux reconciliation owner that could apply, change or prune either database and its dependants. Application databases belong to `apps-production`; Authentik belongs to `infra-production`. Specify a reviewed ownership and pruning plan before any resource change. Removing a resource from a pruning Kustomization is not a safe preservation strategy by itself. Prevent the normal `initdb` configuration from racing recovery. Stop if safe ownership is uncertain.

## 3. Prepare the replacement and verification design

Prepare a separate, reviewed recovery manifest using the version-matched CNPG and Barman plugin documentation. Do not edit bootstrap settings on an initialized Cluster. Name the exact backup source and recovery target, compatible image and extensions, credentials, storage, destination archive, and generated database service names. Render the candidate revision locally and inspect the full diff; this step does not apply it.

Define application-specific checks with expected results and an evidence owner. Include representative records near the recovery target, required users and permissions, extensions, and application-level reads. A table count or Ready status alone is not sufficient. Rehearse the design only under a separately approved isolated procedure. Attach the result, duration, failures and remaining limits; do not mark an unperformed rehearsal as successful.

## 4. Prepare the cutover and fallback decision

Name the application configuration keys or secrets that select the database host, and identify every writer, worker and connection pool. Define how writes stop, how in-flight work drains, and how the restored database is checked before connections change. Record the exact replacement service and configuration revision, restart order, authentication impact, and expected application checks. Authentik requires an explicit fail-closed access check and an approved administrative recovery path.

Define a fallback before enabling writes. Once the replacement accepts writes, returning to the original database can lose or split new data. Git rollback does not roll back database state. Specify who decides, how both sides are preserved, and how new writes are reconciled. If this cannot be done safely, the plan must say to stop writers and escalate rather than promise automatic rollback.

## 5. Review and hand off

The review package must contain the exact manifest revision, source and destination archive identities, backup and WAL evidence, isolated rehearsal evidence, data checks, ownership and pruning plan, cutover steps, fallback limits, and named approvals. Record all missing evidence as open work. Do not authorize execution while any required item is missing.

The owner and reviewer must agree that the package covers the specific database and recovery target. Execution needs its own approved operational procedure. Retire original data only after successful application checks, a verified new backup and restore plan, an agreed retention period, and explicit approval. This document does not authorize deletion, deployment, or cutover.
