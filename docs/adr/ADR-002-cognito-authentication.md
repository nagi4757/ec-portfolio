# ADR-002: Amazon Cognito for Store and Admin Sign-in

<!-- markdownlint-disable MD013 MD060 -->

- Status: Accepted (design). Implemented behind flags that are off by default (`app.auth.cognito.enabled` in the API). The Demo has the user pool; how far the sign-in is turned on is the stage in `infra/terraform/demo/cognito_settings.tf` ([rollout](../cognito-rollout.md)).
- Date: 2026-12-09 (sign-up, email verification, account recovery and account settings added the same day)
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
- A Cognito user without a link gets `401` with `IDENTITY_NOT_LINKED`, except on the registration endpoint. Registration creates a `USER` only, and requires a verified email address. Cognito access tokens carry neither `email` nor `email_verified`, so the API reads both from the Cognito UserInfo endpoint with the caller's access token (the token has the `openid` and `email` scopes) and never from the access token; see "Sign-up, account recovery and account settings".
- The principal's email address and role come from the `users` row on every request, never from the token. What a request may do is decided by the effective role (`ADMIN` only under the three conditions below, `USER` otherwise), and `GET /api/user/auth/me` reports that role: the stored role, lowered to what the sign-in grants. A Store token of an administrator therefore shows `USER`, so the Admin app hides its pages for it. The reported role is for display only; the API checks the role on every request. (For legacy tokens the rule changes nothing unless the stored role changed after sign-in: a promotion then shows the token's role until the next sign-in.)
- A Cognito-only user has no local password. `users.password_hash` is nullable from V15, and the legacy sign-in refuses a user without a hash as it refuses a wrong password (`INVALID_CREDENTIALS`). Existing BCrypt hashes are kept; no dummy value is stored.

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

   While nobody is linked to an existing account, the internal user of step 1 and the link need no hand work: after step 3 the person signs in to the Store once with the same Cognito user, and the registration creates both, as `USER`. The group and the role stay by hand: no endpoint grants either.

5. Removing administrator rights reverses step 4, with `role` first; it takes effect at once because the API reads the role on every request.

### Token validation (API)

Spring Security OAuth2 Resource Server, with the Cognito JWKS:

- Signature: RS256 only, keys from the pool's JWKS.
- `iss`: exact match with the pool's issuer.
- `exp` and `nbf`, with at most 60 seconds of clock skew.
- `token_use = "access"`. ID tokens are rejected.
- `client_id`: the Store or Admin client, and the Admin client only on `/api/admin/**`.
- `scope`: must contain `openid`. Tokens issued through the OAuth authorization code grant carry the requested OAuth scopes (`openid email`). Tokens issued through the SDK path (below), and tokens refreshed from such a session, carry `aws.cognito.signin.user.admin` instead, so the API rejects them. The check tells the two paths apart and nothing more: it does not show that the code was exchanged with PKCE.
- Claim types: `iss`, `sub`, `token_use`, `client_id` and `scope` must be strings and `cognito:groups` a list of strings. A token with other types is rejected rather than converted.
- `aud`: Cognito access tokens carry no `aud` unless resource binding is used. Resource binding needs a resource server, which is not part of this change, so the API checks `client_id` as the audience, and if an `aud` is present it must equal the configured value.

**Signing keys.** The JWKS address is the pool's own `<issuer>/.well-known/jwks.json`. A different address can be configured for tests only: it must be on the loopback address, and the API refuses to start with one under the `demo` or `prod` profile. Keys are fetched through Nimbus' JWK source rather than Spring Security's default, which fetches the JWKS again for every unknown `kid`:
- The key set is cached for 5 minutes.
- A token with a `kid` that is not in the cache fetches the set again, at most twice in 30 seconds. A Cognito key rotation is therefore picked up on its first token, or within 30 seconds if tokens with unknown key IDs used the allowance first. Other such tokens are refused without a request, and the cached keys keep working.
- Each fetch has 3-second connect and read timeouts, a 50 KiB limit and no retry. When the JWKS cannot be read, the tokens that need it are rejected (401). No key set is used after it expires.
- Rejections are logged at debug level with the validator's reason or the exception type only, never the token or its claims.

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

The SDK path gives a token with `aws.cognito.signin.user.admin` to anyone holding the password and a current TOTP code, so the scope's operations stay reachable through Cognito even though the frontends never request it; ADR-003 covers what that allows and how the path is closed.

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

### How the first activation starts (decided 2026-12-22)

The first activation on the Demo takes the narrowest choice on three open points. Each can be widened later by its own reviewed change.

| Point | First activation | What keeps it so | Later |
|---|---|---|---|
| Email change (#145) | Off. An administrator handles a change by the support procedure ([ADR-003](ADR-003-cognito-account-management.md), option 4) | The Store app client has no `aws.cognito.signin.user.admin` scope, and the build check refuses `VITE_COGNITO_ACCOUNT_SETTINGS_ENABLED=true` | Option 3, server side |
| Existing members | Not linked to a Cognito identity. They keep the legacy sign-in, which runs beside Cognito | No endpoint or job links an existing account; registration answers `409 EMAIL_ALREADY_EXISTS` for their address | Linking by an administrator after both sides prove ownership (P3). Legacy sign-up is closed first, and the member's legacy password is disabled when the account is linked |
| Sign-up through Cognito | Closed. The checks use test accounts an administrator creates | `allow_admin_create_user_only = true` in the pool, and the build check refuses `VITE_COGNITO_SIGN_UP_ENABLED=true`, so `/signup` keeps the legacy form | Opened once Amazon SES and bot protection are in place |

Legacy sign-up stays as it is during the first activation: nobody is linked yet, so it adds no path into a Cognito account.

### Sign-up, account recovery and account settings

Cognito does this work wherever it can: the API and the database never hold a Cognito password, a verification code or a reset code, and the API adds no endpoint that signs a user in or skips a Cognito check. The pool settings already in Terraform are reused: the email address is the sign-in name (`username_attributes = ["email"]`), the address is verified by code (`auto_verified_attributes = ["email"]`), a new address takes effect only once verified (`attributes_require_verification_before_update = ["email"]`), recovery is by verified email only (`account_recovery_setting`), messages go out through `COGNITO_DEFAULT`, and the clients hide whether an account exists at sign-in and password reset (`prevent_user_existence_errors = "ENABLED"`; it does not cover sign-up, see "What self sign-up tells" below).

| Function | Where | Notes |
|---|---|---|
| Sign-up (新規会員登録), email code (メールアドレス認証), resend (認証コード再送信), wrong or expired code | Managed login (`/signup`) | Self sign-up stays off until the Demo checks pass, and opening it is approved on its own. An unconfirmed user cannot sign in, so they get no token. |
| First sign-in after sign-up | Managed login, then the Store's callback | TOTP is registered at the first sign-in (`mfa_configuration = "ON"`). The Store then calls the registration endpoint once (below). |
| Forgotten password (パスワードをお忘れの方), new password and its confirmation, sign-in again | Managed login (forgot password) | A code goes to the verified address. No password is ever sent by email. The answer is the same whether or not the account exists. TOTP is expected to stay registered through a reset (checked on the Demo). |
| Forgotten login ID (ログインIDをお忘れの方) | A Store guidance page | The login ID is the email address, so there is no separate ID to send. The page tells the user to try the addresses they use and to look for the registration or order emails. It never looks up an account or reveals whether an address is registered. |
| Registered address no longer known or reachable | Support procedure, by an administrator | Order details are not proof of identity: the order emails and the account page show them, so a stolen session or a read mailbox reveals them. The requester proves control of the account with a fresh sign-in (password and TOTP), and each address with a code sent to it. If the old mailbox is lost, the change waits a cooling-off period with a notice to the old address. If the requester can neither sign in nor reach the mailbox, the account is not recovered (ADR-003, option 4). The administrator never tells a requester the registered address. A change of the address is an administrator action with approval, recorded and notified to the old address when it still works. No automation. |
| Email change (メールアドレス変更) | Off. Until then, the support procedure above. The proposed design is in [ADR-003](ADR-003-cognito-account-management.md) (#145): the API changes the address with an IAM-authorized call after a fresh sign-in and a code from both the old and the new address. | The Store page built on the Cognito user API (`UpdateUserAttributes`, then `VerifyUserAttribute`, then the refresh of `users.email` below) needs the scope below and stays off. `issuer`, `sub` and `users.id` never change, so orders and ownership are untouched. |
| Password change (パスワード変更) | Store account page, then the managed login reset | The page explains that the password is reset with a code sent to the registered address, not changed with the current one. It ends this sign-in (refresh token revoked, tokens cleared) and opens the reset with PKCE and `state`; the user signs in again afterwards. `ChangePassword` is not used. Sign-ins on other devices last until they expire. |
| Sign-out (ログアウト) | Store | As in "Sessions and sign-in lifetime": revoke, clear memory, logout endpoint. |

- **Account page scope (not added).** `UpdateUserAttributes`, `VerifyUserAttribute` and `ChangePassword` accept only an access token with the `aws.cognito.signin.user.admin` scope. The scope cannot be narrowed to them.
  - *What it opens.* It opens every operation Cognito authorizes with the user's own access token:
    - `GetUser`, `UpdateUserAttributes`, `DeleteUserAttributes`;
    - `GetUserAttributeVerificationCode`, `VerifyUserAttribute`;
    - `ChangePassword`, `DeleteUser`;
    - `SetUserMFAPreference`, `SetUserSettings`;
    - `AssociateSoftwareToken`, `VerifySoftwareToken`;
    - the device and WebAuthn credential operations;
    - `GlobalSignOut`.

    The app client's write attributes (`email`) limit only which attributes can change.
  - *Account takeover.* With the scope, a stolen Store access token alone could take over the account:
    1. Replace the TOTP authenticator: `AssociateSoftwareToken`, then `VerifySoftwareToken`, which removes the old one.
    2. Move the sign-in address to one the attacker reads: `UpdateUserAttributes`, then `VerifyUserAttribute` with the code sent there.
    3. Reset the password through managed login and sign in.

    An earlier version of this section assumed that the TOTP device still guarded the account after a stolen-token email change. That is not the case.
  - *Deleting the user.* `DeleteUser` would remove the Cognito user. The member and its link would remain without a sign-in (orders stay keyed on `users.id`). A new sign-up with the same address then answers `409` until an administrator links it.
  - *Decision.* The scope is not added, and the Store's email change stays off (`VITE_COGNITO_ACCOUNT_SETTINGS_ENABLED`). This holds until an approved design closes these paths; the options are compared in [ADR-003](ADR-003-cognito-account-management.md) (#145). Meanwhile:
    - a forgotten or changed password goes through the managed login reset;
    - an address change goes through the administrator support procedure above.
  - The Admin client never gets the scope. The API still requires `openid`, so a token from the SDK path (`aws.cognito.signin.user.admin` only) stays rejected.
- **Registration and email refresh (API).** Two endpoints, open only to a verified Store-client Cognito token: `POST /api/user/auth/registration` (also for an unlinked identity, the only endpoint it reaches) and `POST /api/user/auth/email-sync` (linked users only). Both call the pool's UserInfo endpoint (`<managed login>/oauth2/userInfo`, fixed by configuration) with the caller's token, before any transaction. They require the answer's `sub` to equal the token's and `email_verified` to be true, and take the address from that answer only; the request body carries a name and nothing else.
  - Registration creates a `USER` without a password and links `(issuer, sub)` in one transaction (201). A repeated or concurrent request for the same identity returns the member already registered (200), so a retry after a lost response is safe.
  - If the address already belongs to a `users` row, registration answers `409 EMAIL_ALREADY_EXISTS` and points to the administrator-controlled linking. It never links. The answer tells only the verified owner of that address that an account exists.
  - Refresh locks the user and updates `users.email` of the caller's own linked user. `issuer`, `sub`, `users.id` and the orders stay. An address of another user answers `409` and changes nothing.
  - UserInfo errors: a token Cognito no longer accepts is `401`; an error, a timeout (3 seconds) or an unexpected answer is `503 IDENTITY_PROVIDER_UNAVAILABLE`. Nothing is retried.
- **Rate limits and existence.** Cognito limits the code and reset requests per user and answers `LimitExceededException`. The pool-wide budget is tighter: `COGNITO_DEFAULT` sends at most 50 messages a day per AWS account, a quota that cannot be raised and resets at 09:00 UTC. Sign-up, resend, reset and email change all draw on it, so anyone can exhaust it. Before self sign-up opens, decide on Amazon SES (`DEVELOPER`, a verified sender on the project's domain) and on bot protection for the managed login domain (AWS WAF). Both need new resources and IAM permissions, approved separately; this change adds none.
- **What self sign-up tells an unauthenticated caller (#146).** `prevent_user_existence_errors` applies to sign-in and recovery, not to sign-up. With the email address as the username attribute, `SignUp` always answers `UsernameExistsException` for a registered address ([AWS: managing user existence error responses](https://docs.aws.amazon.com/cognito/latest/developerguide/cognito-user-pool-managing-errors.html)). So opening self sign-up would disclose registered addresses the way the open legacy sign-up does.
  - With the email address as an *alias* attribute, `SignUp` does not tell, and only someone who enters the code sent to the address learns it, at `ConfirmSignUp` (`AliasExistsException`). The user then has a user name of its own besides the address.
  - The choice is fixed when the pool is created; changing it replaces the pool. It has to be made before self sign-up opens. While sign-up is closed the pool holds only accounts an administrator created, so replacing it then costs little.
  - Not verified: how managed login words the error for a registered address, and how it asks for the separate user name.
- **Languages.** Managed login shows Japanese or Korean when the Store passes `lang=ja` or `lang=ko` (it keeps the choice in a cookie). Its texts cannot be edited. The pool has one verification message template, so the email subject and body are written in both Japanese and Korean. A custom message trigger (Lambda) could choose one language, but it would not receive the user's language choice and would need its own approval. The Store's own pages (guidance, account page, completion and error messages) use the Store's i18n in Japanese and Korean.
- **The Admin client and sign-up.** Self sign-up is a pool setting, so once it is open the Admin client's managed login offers sign-up too. Two things are kept apart:
  - *What is shown.* The Admin app links only to sign-in. Hiding the sign-up page per client is not verified offline. A pre sign-up trigger that refuses sign-ups through the Admin client (`callerContext.clientId`) is the option if it must be blocked; it needs Lambda and IAM, approved separately.
  - *What is allowed.* A user who signs up through the Admin client is an ordinary customer account. The three conditions for `ADMIN` are not relaxed, and no sign-up path sets the role, the group or the link.

### Verification

| Check | Offline (tests, no AWS) | Demo, after the pool exists |
|---|---|---|
| Access token rules: issuer, RS256 only, `exp` / `nbf`, `token_use`, `client_id`, `scope`, `aud`, claim types, no fallback to HS256 | Mock JWKS, test-signed tokens | Real Store / Admin tokens; SDK-path tokens and their refreshed tokens refused |
| JWKS: cache, unknown `kid` rate limit, key rotation, timeout and error answers, no token in logs | Local JWKS endpoint that counts requests | The API reaches the pool's JWKS from the Demo host |
| `GET /api/user/auth/me` reports the effective role | Unit tests | Admin app with real Store / Admin tokens |
| Identity mapping: unlinked user, duplicate link, concurrent link, case-sensitive `sub`, no link by email | Unit tests, MariaDB (Testcontainers) | Linking procedure (P3) |
| `ADMIN` only with the DB role, the group and the Admin client; Store token on the admin API; another user's order | Unit tests, MariaDB | Real tokens, group membership set by hand |
| Legacy HS256 and the flag off | Unit tests | Flag off on the Demo first |
| Legacy answers (#146): one `401` and one BCrypt verification for an unknown address, a member without a password and a wrong password; closed sign-up answers `403` for every address | Unit tests, MariaDB (Testcontainers) | Sign-up closed on the Demo with P2 |
| Legacy `ADMIN` off: sign-in refused, issued `ADMIN` tokens refused, `USER` unchanged, start-up refused without Cognito or with a value that is not a boolean; Cognito `ADMIN` needs the role, the group and the Admin client | Unit tests, MariaDB (Testcontainers) | Turned off on the Demo after the Admin Cognito sign-in is checked |
| Sign-up, verification code, resend, wrong and expired code, duplicate address | — (Cognito) | Managed login, sign-up opened for the check only |
| Unconfirmed account blocked | — | Sign-in refused before confirmation |
| Password reset for an unknown address, reset, old password refused, new one accepted, TOTP kept | — | Managed login |
| Registration: verified address from UserInfo, one member per identity under concurrency, no link to an existing address, rollback, no password | Mock UserInfo, MariaDB (Testcontainers) | Store callback after sign-up |
| Email change with verification, `users.email` refreshed, orders and `users.id` unchanged | Mock UserInfo, MariaDB | Store account page |
| No privilege from sign-up, also through the Admin client | Unit tests (effective role) | Sign-up through both clients |
| Japanese and Korean pages and messages | Store i18n tests (follow-up) | `lang=ja` / `lang=ko`, the bilingual template |

Mock checks do not show that Cognito integration works: real tokens, the SDK and refresh paths, and the managed login flows are verified on the Demo.

### Transition and rollback

Both sign-in paths run side by side behind feature flags that are off by default, and each step is enabled on its own:

| Step | Change | Rollback |
|---|---|---|
| P0 | Cognito resources (Terraform), API readiness (missing-hash rejection, identity table) | revert; the unused pool costs nothing and is kept |
| P1 | API accepts Cognito tokens (flag on); frontends unchanged | flag off |
| P2 | frontends add Cognito sign-in for accounts an administrator creates; new users register through Cognito once its sign-up opens | frontend flag off: the legacy screens return |
| P3 | existing users are linked, under administrator control | links are kept; nothing is deleted |
| P4 | legacy sign-in and sign-up are disabled; the code and the HS256 secret stay | flag on again |
| P5 | after an observation period, the legacy code is removed (separate change) | revert of that change |

- **Legacy `ADMIN` during the transition.** A legacy administrator token does not meet the new MFA requirement. Once the Admin frontend signs in through Cognito (P2), legacy `ADMIN` access is disabled first, ahead of the rest of P4, so the old path cannot bypass the new policy.
  - The switch is `app.auth.legacy.admin-enabled` (`APP_AUTH_LEGACY_ADMIN_ENABLED`), on by default.
  - Off, the legacy sign-in refuses a user whose role is `ADMIN` after the password check, with the same `401 INVALID_CREDENTIALS` as a wrong password. A legacy token whose `role` claim is `ADMIN` authenticates nothing, whenever it was issued: every protected endpoint answers `401`. Legacy `USER` sign-in and tokens do not change.
  - Off needs `app.auth.cognito.enabled=true`; with both off no administrator could sign in, so the API refuses to start. A value Spring cannot read as a boolean also stops the start-up.
  - The order on the Demo is: the Admin frontend flag is turned on, its Cognito sign-in is checked, then legacy `ADMIN` is turned off. The Admin client accepts the callback of the Demo's own address only, so its sign-in cannot be checked before the flag is on. In between, the API accepts a legacy administrator as it did before; the Admin app already offers Cognito only.
- **What the legacy endpoints tell an unauthenticated caller (#146).**
  - Sign-in: an unknown address, a member without a password (Cognito only), a wrong password and a refused administrator (legacy `ADMIN` off) get the same `401 INVALID_CREDENTIALS`. Each runs exactly one BCrypt verification at the encoder's cost: an address without a usable hash is checked against a random hash made by the same encoder at start-up. The time is equalized by doing the same work, not by waiting. Only the database lookup still differs, which is small next to BCrypt; it is not measured.
  - Sign-up: open, it answers `409 EMAIL_ALREADY_EXISTS` for a registered address, because it signs the new member in at once and cannot answer the same without a confirmation step. `app.auth.legacy.signup-enabled` (`APP_AUTH_LEGACY_SIGNUP_ENABLED`, on by default) closes it once new members sign up through Cognito (P2): every address then gets the same `403 SIGN_UP_CLOSED`, before any lookup.
  - The origin's Nginx limits a viewer address to 10 requests a minute over both endpoints together, with a burst of 5 (#121). That slows a search for addresses and does not stop it. Both hosts have the limit (#187).
- **Rollback limits.** Existing users keep their password and can always return to legacy sign-in until P5. A user who registered through Cognito has no local password: if Cognito sign-in is turned off, that user cannot sign in until it is turned on again. Their orders and data stay keyed on `users.id` either way.
- **`password_hash` stays nullable.** Flyway `V15__allow_users_without_password.sql` makes `users.password_hash` nullable, and Flyway migrations are not rolled back. Once a Cognito-only member exists, the column cannot return to `NOT NULL` without first deciding what happens to those rows; reverting the application does not undo V15, and the legacy sign-in keeps refusing a user without a hash.

## Consequences

- Password storage, verification email, password reset, email change and MFA move to Cognito. Each code has a single home, Cognito.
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

- Demo Terraform: [`infra/terraform/demo/README.md`](../../infra/terraform/demo/README.md#cognito-user-pool)
- Terraform grants and the create window: [`infra/terraform/access/README.md`](../../infra/terraform/access/README.md#cognito-user-pool-permissions)
- Amazon Cognito: [Refresh tokens and rotation](https://docs.aws.amazon.com/cognito/latest/developerguide/amazon-cognito-user-pools-using-the-refresh-token.html), [Authentication flows](https://docs.aws.amazon.com/cognito/latest/developerguide/amazon-cognito-user-pools-authentication-flow-methods.html), [MFA](https://docs.aws.amazon.com/cognito/latest/developerguide/user-pool-settings-mfa.html), [`CreateUserPoolClient`](https://docs.aws.amazon.com/cognito-user-identity-pools/latest/APIReference/API_CreateUserPoolClient.html)
