# ADR-002: Amazon Cognito for Store and Admin Sign-in

<!-- markdownlint-disable MD013 MD060 -->

- Status: Accepted (design). Implementation in progress: the Demo Terraform resources are code only; nothing is created in AWS.
- Date: 2026-12-09
- Decision owners: Architect / Backend / Infra

## Context

The API issues its own HS256 JWT. `JwtTokenProvider` signs `sub` (the `users.id`), `email` and `role` with a shared secret, and the Store and Admin frontends keep the token in `localStorage`. `SecurityConfig` allows `/api/admin/**` to `ADMIN`, `/api/user/**` to `USER` and `ADMIN`, and everything outside the public and health paths is denied. Controllers take the caller from `principal.userId`, and every order, payment, refund and inventory rule is keyed on `users.id` (`orders.user_id`).

Password storage, sign-up, email verification, password reset and MFA are all ours to build and operate. The project moves authentication to Amazon Cognito, managed by Terraform, while keeping the order and payment logic as it is.

## Decision

### Identity and authorization

- **Cognito authenticates; the database authorizes.** `users.id` (BIGINT) stays the internal ID, so `orders.user_id` and every ownership check are unchanged. `users.role` stays the source of the `USER` / `ADMIN` decision.
- A Cognito identity maps to a user through a new table `user_identities` (`user_id`, `issuer`, `subject`, `created_at`) with `UNIQUE (issuer, subject)` and `UNIQUE (user_id, issuer)`. One Cognito user links to at most one internal user, and a link cannot be created twice concurrently.
- The authenticated principal keeps its current shape (`userId`, `email`, `role`), so controllers and services do not change.
- **No automatic linking by email.** A matching email address never links an existing account. During the transition, an administrator links an existing user to a Cognito user only after both sides prove ownership: a valid legacy sign-in and a valid Cognito sign-in of the same person.
- A Cognito user without a link gets `401` with `IDENTITY_NOT_LINKED`, except on the registration endpoint. Registration creates a `USER` only, and requires `email_verified = true`.
- `users.password_hash` is `NOT NULL` today. A Cognito-only user has no local password, so the column becomes nullable only after legacy sign-in explicitly rejects a missing hash. Until then, registration through Cognito is not opened.

### Administrator access

An `ADMIN` request needs all three:

1. `users.role = 'ADMIN'` in the database.
2. Membership of the Cognito `admin` group (`cognito:groups`).
3. A token issued to the Admin app client (`client_id`).

A user who signs in through the Admin client without the other two gets no administrator rights; signing up never grants any. Group membership is set by hand, with approval, outside Terraform.

**MFA.** The MFA setting is pool wide, so it cannot apply to administrators only. While the first checks run, the single pool requires MFA for every user (`mfa_configuration = "ON"`), with TOTP as the only factor: SMS and email factors need SNS or SES, which are not granted. The API makes no per-request call to Cognito, and there is no separate administrator pool. Whether MFA stays required for customers once Store self sign-up opens is decided then.

- Managed login asks a user without a TOTP device to set one up.
- Exception: Cognito's documentation states that the first time a new user signs in, it issues OAuth 2.0 tokens even when the pool requires MFA. A brand-new user can therefore hold tokens without TOTP once. Such a user is never an administrator, because administrator rights are granted only by the procedure below. How managed login behaves here is checked on the Demo with a test user after the pool is created.
- Choice-based sign-in offers only the password as the first factor (the sign-in policy, and Cognito offers no one-time password while MFA is required), so no first factor skips the TOTP step.

**Enabling an administrator**, each step approved on its own and done by an administrator with their own access:

1. Create the Cognito user (no group) and the internal user with `role = 'USER'`.
2. The person signs in through the Admin client, registers TOTP, signs out, and signs in again with TOTP.
3. The administrator reads the user once with their own access (`admin-get-user`) and confirms that `SOFTWARE_TOKEN_MFA` is set up; the second sign-in with TOTP is done in the administrator's presence.
4. Only then: link the identity, add the user to the `admin` group and set `role = 'ADMIN'`.
5. Removing administrator rights reverses step 4, with `role` first; it takes effect at once because the API reads the role on every request.

### Token validation (API)

Spring Security OAuth2 Resource Server, with the Cognito JWKS:

- Signature: RS256 only, keys from the pool's JWKS.
- `iss`: exact match with the pool's issuer.
- `exp` and `nbf`, with at most 60 seconds of clock skew.
- `token_use = "access"`. ID tokens are rejected.
- `client_id`: the Store or Admin client, and the Admin client only on `/api/admin/**`.
- `scope`: must contain `openid`. Tokens issued through the OAuth authorization code grant carry the requested OAuth scopes (`openid email`). Tokens issued through the SDK path (below) carry `aws.cognito.signin.user.admin` instead, so the API rejects them.
- `aud`: Cognito access tokens carry no `aud` unless resource binding is used. Resource binding needs a resource server, which is not part of this change, so the API checks `client_id` as the audience, and if an `aud` is present it must equal the configured value.

**The legacy HS256 tokens and the Cognito RS256 tokens are separate paths.** A resolver chooses the decoder from the token's issuer before any signature is checked. A Cognito token that fails validation is rejected; it never falls back to the legacy decoder, and a legacy token is never accepted as a Cognito one. The legacy path keeps its current checks.

**Revocation.** The API validates tokens locally, so revoking a refresh token or signing a user out globally does not invalidate an access token already issued: it stays valid until it expires, at most 60 minutes (Store) or 30 minutes (Admin). Authorization is read from the database on each request, so removing `ADMIN` from a user, or the link, takes effect at once.

### Clients and tokens

- One user pool, Essentials tier, managed login on a prefix domain.
- Two public app clients, Store and Admin: no client secret, scopes `openid` and `email`, callback and sign-out URLs that are exact HTTPS URLs on the client's own domain, no `localhost` in this pool.

| Client | Access token | ID token | Refresh token |
|---|---|---|---|
| Store | 60 minutes | 60 minutes | 480 minutes |
| Admin | 30 minutes | 30 minutes | 60 minutes |

- Refresh tokens are rotated on every use with no grace period (0 seconds), and revocable.
- **Refresh token rotation and the SDK flows.** Cognito requires `ALLOW_REFRESH_TOKEN_AUTH` to be off for rotation, and rejects `REFRESH_TOKEN_AUTH` on a rotating client. The clients list their SDK flows explicitly, because a client without the list gets `ALLOW_REFRESH_TOKEN_AUTH`, `ALLOW_USER_SRP_AUTH` and `ALLOW_CUSTOM_AUTH` by default (and the Terraform provider keeps them). The frontends refresh through the token endpoint (`grant_type=refresh_token`), which returns a new refresh token on each use. A static test rejects any client that lists `ALLOW_REFRESH_TOKEN_AUTH` with rotation on, or leaves the list out.

### OAuth with PKCE, and the SDK path

There are two ways to get tokens from these clients, and they are not equally protected:

- **OAuth (the frontends).** The authorization code grant through managed login. The frontends will send a PKCE challenge with every request; that is their choice, not something this configuration makes Cognito require. The implicit grant is off.
- **The SDK path.** `ALLOW_USER_AUTH` lets any caller who knows the public client ID sign in directly with `InitiateAuth` (`USER_AUTH`), outside OAuth: no managed login, no redirect and no PKCE. The sign-in policy limits it to the password, and MFA still applies, so it needs the same password and TOTP as managed login. Its access tokens carry the scope `aws.cognito.signin.user.admin`, not the OAuth scopes.

`ALLOW_USER_AUTH` is the only SDK flow: the clients need at least one, rotation excludes `ALLOW_REFRESH_TOKEN_AUTH`, and choice-based sign-in follows the pool's sign-in policy (password only), unlike the separate SRP and password flows. The API does not accept SDK-path tokens (the `scope` check above together with `client_id`), so the SDK path cannot reach the application API. That rejection is part of the API change and is tested there. It is not verified offline that managed login signs in with only `ALLOW_USER_AUTH` listed; it is the first check after the pool is created.

### Sessions and sign-in lifetime

- **Tokens are kept in memory only, never in `localStorage` or `sessionStorage`.** A reload signs in again through the managed login session.
- The managed login session is a browser cookie valid for one hour. A refresh does not renew it, so a reload more than an hour after the last managed login sign-in shows the sign-in page again. (The same Cognito page also says these cookies do not expire on a global sign-out, so sign-out goes through the logout endpoint; see below.)
- With rotation, each new refresh token keeps the expiry of the first one. A sign-in therefore lasts at most the refresh lifetime (8 hours for Store, 1 hour for Admin), however often the tokens are refreshed.
- Rotation has no grace period: a refresh token is invalid as soon as it is used. Concurrent refreshes (two tabs or two requests), a lost response and a retried request can each leave a client without a valid refresh token. The frontends refresh one request at a time and fall back to a new sign-in. Offline tests against a stand-in token endpoint cover concurrent requests (one refresh), a refused refresh and a lost answer (no retry, the session ends); the real token endpoint is checked on the Demo before the grace period is reconsidered.
- The PKCE verifier, `state` and `nonce` live only for one redirect: they are kept in `sessionStorage`, bound to that `state`, and removed when the callback completes or fails.
- The frontends use `oidc-client-ts` 3.5.0 (Apache-2.0; its one dependency, `jwt-decode`, is MIT) through its low-level `OidcClient`, shared by both apps in `packages/auth` (`@ec/auth`): no user store, no silent renew timer and no iframe. The managed login endpoints are fixed by configuration, not discovered.
- Sign-out revokes the refresh token, clears the tokens in memory and ends the managed login session through the logout endpoint. That this ends the session as expected is verified on the Demo before release.

### Sign-up

Self sign-up is the final state, with email verification required and `USER` as the only role it can produce. It stays closed while the first checks on the Demo run; opening it is an in-place setting change. Because sign-up is pool wide, the Admin client's managed login offers it as well once it is open; the three conditions above keep such a user out of the Admin API.

### Transition and rollback

Both sign-in paths run side by side behind feature flags that are off by default, and each step is enabled on its own:

| Step | Change | Rollback |
|---|---|---|
| P0 | Cognito resources (Terraform), API readiness (missing-hash rejection, identity table) | revert; the unused pool costs nothing and is kept |
| P1 | API accepts Cognito tokens (flag on); frontends unchanged | flag off |
| P2 | frontends add Cognito sign-in; new users register through Cognito | frontend flag off: the legacy screens return |
| P3 | existing users are linked, under administrator control | links are kept; nothing is deleted |
| P4 | legacy sign-in and sign-up are disabled; the code and the HS256 secret stay | flag on again |
| P5 | after an observation period, the legacy code is removed (separate change) | revert of that change |

- **Legacy `ADMIN` during the transition.** A legacy administrator token does not meet the new MFA requirement. Once the Admin frontend signs in through Cognito (P2), legacy `ADMIN` access is disabled first, ahead of the rest of P4, so the old path cannot bypass the new policy.
- **Rollback limits.** Existing users keep their password and can always return to legacy sign-in until P5. A user who registered through Cognito has no local password: if Cognito sign-in is turned off, that user cannot sign in until it is turned on again. Their orders and data stay keyed on `users.id` either way.

## Consequences

- Password storage, verification email, password reset and MFA move to Cognito.
- Two decoders run side by side until P5, kept apart by issuer and tested for each rejection path.
- The frontends gain a redirect-based sign-in and lose tokens in `localStorage`.
- The API needs the issuer and the client IDs as configuration (Terraform outputs). It needs no Cognito grant at runtime: MFA is required by the pool, and the administrator check is a one-off read with an administrator's own access.
- Every user, customers included, sets up TOTP while MFA is required for the pool. This is revisited before Store self sign-up opens.

## Alternatives considered

- **Link existing accounts by matching email.** Rejected: anyone who registers a Cognito user with someone else's address and verifies it would take over that account and its orders.
- **Roles from Cognito groups only.** Rejected: a group change in Cognito alone would grant `ADMIN`; the database stays authoritative and the group is one condition of three.
- **MFA optional, with the API checking each administrator's TOTP in Cognito.** Rejected for now: it needs a per-request (or cached) Cognito read grant at runtime. Requiring MFA for the whole pool needs no new grant.
- **A separate administrator user pool with MFA required.** It needs a second pool and a new review of the Terraform grants, which allow one pool. Not adopted.
- **BFF with HttpOnly cookies.** Keeps tokens out of JavaScript entirely, but adds a server component to a frontend that is static S3 and CloudFront. Out of scope for this change.
- **Auth0.** The earlier plan; replaced by Cognito to keep identity in the same AWS account and Terraform workflow.

## References

- Demo Terraform: [`infra/terraform/demo/README.md`](../../infra/terraform/demo/README.md#cognito-user-pool-code-only)
- Terraform grants and the create window: [`infra/terraform/access/README.md`](../../infra/terraform/access/README.md#cognito-user-pool-permissions)
- Amazon Cognito: [Refresh tokens and rotation](https://docs.aws.amazon.com/cognito/latest/developerguide/amazon-cognito-user-pools-using-the-refresh-token.html), [Authentication flows](https://docs.aws.amazon.com/cognito/latest/developerguide/amazon-cognito-user-pools-authentication-flow-methods.html), [MFA](https://docs.aws.amazon.com/cognito/latest/developerguide/user-pool-settings-mfa.html), [`CreateUserPoolClient`](https://docs.aws.amazon.com/cognito-user-identity-pools/latest/APIReference/API_CreateUserPoolClient.html)
