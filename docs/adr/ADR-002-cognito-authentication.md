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

**MFA.** The user pool's MFA setting is pool wide, so the pool cannot require MFA for administrators only. The pool allows TOTP (SMS and email factors need SNS or SES, which are not granted), and administrators are required to use it by the API: before admitting an `ADMIN` request, the API confirms that the user has TOTP enabled. That check needs a read of the user in Cognito, which is a new runtime grant with its own review. A separate administrator pool with MFA required is the alternative (see below).

### Token validation (API)

Spring Security OAuth2 Resource Server, with the Cognito JWKS:

- Signature: RS256 only, keys from the pool's JWKS.
- `iss`: exact match with the pool's issuer.
- `exp` and `nbf`, with at most 60 seconds of clock skew.
- `token_use = "access"`. ID tokens are rejected.
- `client_id`: the Store or Admin client, and the Admin client only on `/api/admin/**`.
- `aud`: Cognito access tokens carry no `aud` unless resource binding is used. Resource binding needs a resource server, which is not part of this change, so the API checks `client_id` as the audience, and if an `aud` is present it must equal the configured value.

**The legacy HS256 tokens and the Cognito RS256 tokens are separate paths.** A resolver chooses the decoder from the token's issuer before any signature is checked. A Cognito token that fails validation is rejected; it never falls back to the legacy decoder, and a legacy token is never accepted as a Cognito one. The legacy path keeps its current checks.

**Revocation.** The API validates tokens locally, so revoking a refresh token or signing a user out globally does not invalidate an access token already issued: it stays valid until it expires, at most 60 minutes. Authorization is read from the database on each request, so removing `ADMIN` from a user, or the link, takes effect at once.

### Clients and tokens

- One user pool, Essentials tier, managed login on a prefix domain.
- Two public app clients, Store and Admin: no client secret, authorization code with PKCE only, scopes `openid` and `email`, callback and sign-out URLs that are exact HTTPS URLs on the client's own domain, no `localhost` in this pool.
- Access and ID tokens: 60 minutes. Refresh tokens: 8 hours (Store) and 1 hour (Admin), rotated on every use with no grace period, revocable.
- **Tokens are kept in memory only, never in `localStorage` or `sessionStorage`.** A reload signs in again through the managed login session. The PKCE verifier, `state` and `nonce` live only for one redirect: they are kept in `sessionStorage`, bound to that `state`, and removed when the callback completes or fails.
- The frontends use a standard OIDC library (`oidc-client-ts` is the first candidate), after a dependency and license review.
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
- The API needs the issuer and the client IDs as configuration (Terraform outputs), and later a Cognito read grant for the administrator MFA check.

## Alternatives considered

- **Link existing accounts by matching email.** Rejected: anyone who registers a Cognito user with someone else's address and verifies it would take over that account and its orders.
- **Roles from Cognito groups only.** Rejected: a group change in Cognito alone would grant `ADMIN`; the database stays authoritative and the group is one condition of three.
- **A separate administrator user pool with MFA required.** Stronger and simpler to reason about for MFA, but it needs a second pool and a new review of the Terraform grants, which allow one pool. Kept as the fallback if the API-side MFA check proves impractical.
- **BFF with HttpOnly cookies.** Keeps tokens out of JavaScript entirely, but adds a server component to a frontend that is static S3 and CloudFront. Out of scope for this change.
- **Auth0.** The earlier plan; replaced by Cognito to keep identity in the same AWS account and Terraform workflow.

## References

- Demo Terraform: [`infra/terraform/demo/README.md`](../../infra/terraform/demo/README.md#cognito-user-pool-code-only)
- Terraform grants and the create window: [`infra/terraform/access/README.md`](../../infra/terraform/access/README.md#cognito-user-pool-permissions)
