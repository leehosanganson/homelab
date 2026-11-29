# Hermes Dashboard

This runbook describes the self-hosted Hermes web dashboard route and the checks required before exposing it.

## Access and authentication

The Dashboard is served at `https://hermes.homelab.leehosanganson.dev` on port `9119`. It uses Hermes' self-hosted OpenID Connect (OIDC) provider with Authentik. The existing webhook route remains on its separate host, path, and port `8644`.

The Authentik provider issuer is `https://authentik.homelab.leehosanganson.dev/application/o/hermes-dashboard/`. Register the exact callback URL `https://hermes.homelab.leehosanganson.dev/auth/callback` with a public client that uses Authorization Code with Proof Key for Code Exchange (PKCE). Do not create a client secret for this public client.

Bind the Authentik application to the existing `homelab-allowlist` group. This binding is the access check for the Dashboard; the Hermes OIDC provider authenticates users but does not independently authorize an Authentik group claim.

Store the Authentik client ID in the SOPS-managed `hermes-env` environment file as `HERMES_DASHBOARD_OIDC_CLIENT_ID`. Do not commit client credentials. Without a client ID, Hermes must refuse to serve the non-loopback Dashboard because no authentication provider is active.

Before activation, verify OIDC discovery at the configured issuer returns the expected issuer and signing keys. If discovery returns not found or the client ID is absent, keep the Dashboard listener unavailable.

## Before live Authentik changes or deployment

Follow [Authentik SSO](authentik-sso.md) and [Authentik service onboarding](authentik-service-onboarding.md). Verify administrator sign-in and recovery, and verify a recent database backup before changing Authentik.

Traefik pod egress is source-NATed to the hosting node's LAN IPv4 address before it reaches Hermes. A packet capture confirmed this behavior for the active Traefik replicas. The Hermes firewall therefore allows the current K3s node IPv4 addresses only on ports `8644` and `9119`; both the K3s peer configuration and Hermes firewall rules use the shared inventory in `nixos/modules/k3s-node-ips.nix`. These connections use Hermes' existing LAN route and do not require static return routes to pod CIDRs. If the cluster egress path changes, capture the source address again before changing the allowlist.

## Verification

1. Confirm the Hermes Dashboard backend listens on `192.168.1.27:9119` and that the webhook listener still listens on `192.168.1.27:8644`.
2. Confirm the Hermes Service and EndpointSlice expose both named ports and that the webhook Ingress still targets only port `8644` and `/webhooks/`.
3. Confirm HTTP requests to the Dashboard host redirect to HTTPS and the HTTPS Ingress targets port `9119`.
4. Open the Dashboard in a private browser session. Confirm sign-in redirects to Authentik, a user outside `homelab-allowlist` is denied, and a member of the group can sign in and load the chat page.
5. Confirm a request without a valid Dashboard session cannot access the Dashboard API or WebSocket.
6. Confirm the existing webhook route remains reachable and can still receive its expected monitoring alert requests.
