# Private Forgejo onboarding

Forgejo owns the repositories, issues, project boards, and build history. GitHub serves public read-only copies of selected repositories. Nothing creates a GitHub mirror automatically.

## Access and project tracking

1. Before rollout, create the Azure Key Vault entries referenced in `kubernetes/apps/forgejo/overlays/default/secrets.yaml`. Use `forgejo` as the database username to match the PostgreSQL bootstrap owner. Verify that External Secrets and the database backup store are ready.
2. From a workstation authorized to access Kubernetes, run `kubectl -n forgejo port-forward svc/forgejo-http 3000:3000`. Keep the default loopback bind. Open `http://localhost:3000` and sign in with the admin credentials from Key Vault. Do not add a public DNS route, tunnel, or ingress.
3. Create a private test repository. Verify browser access and Git clone/push over the forwarded HTTP connection. Use a Forgejo token for Git, not the admin password. In a signed-out session, verify repository access is denied.
4. Create issues for user stories and add them to a project board with Backlog, In Progress, and Done columns.

## Publish a GitHub mirror

1. Use an empty, dedicated public GitHub repository. Disable GitHub Actions in the target repository and verify it is disabled before the first mirror sync. Review the source repository's full history, branches, and tags for anything that must stay private. Test update and deletion behavior on a disposable mirror before using a real project.
2. In the Forgejo repository settings, add a **push mirror** to the GitHub HTTPS URL using a GitHub credential limited to that repository and the permissions needed for its refs. Enter it through Forgejo, not in Git, Kubernetes manifests, or CI settings.
3. Verify a commit and tag arrive, then verify browsing and cloning while signed out. Do not push directly to GitHub. Issues, project boards, and build results stay private in Forgejo.
4. To stop publishing, remove the push mirror and revoke its credential. This does not recall content already published. To rotate the credential, replace it and test a new sync before revoking the old one.

## Enable one trusted runner

The runner overlay is not included in production by default. It allows network access only to Forgejo and cluster DNS. It cannot fetch public actions or dependencies with this policy. Start with shell steps and tools already in the runner image. Shell steps share the runner environment and can read its registration file; do not use this runner for unreviewed branches, forks, or untrusted code.

Before enabling the runner, confirm the cluster passed the [NetworkPolicy enforcement checks](k3s-cilium-network-policy-enforcement.md). Under an approved pilot, create the restricted namespace from `kubernetes/apps/forgejo-runner/overlays/default/namespace.yaml`, then apply the runner policy and use a credential-free test pod in `forgejo-ci` with the runner's `app: forgejo-runner` label. Verify that Forgejo and cluster DNS are reachable and that the Kubernetes API, unrelated workloads, and external services are blocked. If any check fails, stop before registering or starting the runner.

1. Enable Actions on one private pilot repository. Create a **repository-level** registration token in that repository's Actions runner settings. From a trusted workstation with the matching runner version, use `forgejo-runner register` in an empty private directory. Register through the forwarded URL above, name the runner, and give it the `trusted-shell:host` label. Set the runner registration JSON's `address` to `http://forgejo-http.forgejo.svc.cluster.local:3000/` before transferring it to the cluster. Do not commit the file.
2. Under approved rollout, in the `forgejo-ci` namespace, provision the `forgejo-runner-registration` Secret with key `.runner` from the registration file, then apply the runner overlay or opt it into GitOps via a separate PR. Remove the local credential file securely when done.
3. Commit the following workflow as `.forgejo/workflows/smoke.yaml` on the trusted branch:

   ```yaml
   on: [push]
   jobs:
     smoke:
       runs-on: trusted-shell
       steps:
         - run: test "$(id -u)" -ne 0 && test ! -f /var/run/secrets/kubernetes.io/serviceaccount/token
   ```

4. Verify the smoke job succeeds and repeat the network checks from the runner pod before letting it handle real jobs. Do not add access to Docker, mirror credentials, or other private services to make builds pass.

## Recovery and rollback

Back up both the Forgejo repository volume and the CloudNativePG database. A database backup alone does not contain Git objects. Take a coordinated backup while stopping writes, and verify a restore in isolation before relying on the service. Disable outbound mirrors and runners on the restored instance until verification is complete. To pause the service, remove mirror registrations and revoke tokens, stop the runner, and confirm which resources Flux would prune before removing the Forgejo overlay. Preserve the retained data and backups.
