# ADR-003: Account Management with Amazon Cognito (Email Change and Credentials)

<!-- markdownlint-disable MD013 MD060 -->

- Status: Proposed. Decided 2026-12-22 for the first activation of Cognito on the Demo: the email change stays off and option 4 (the administrator's support procedure) is the only path. Option 3, the recommendation below, still waits for approval in #145. Nothing in it is implemented: no IAM, SES, WAF or Terraform change is made.
- Date: 2026-12-09 (revised 2026-12-10: the request states and recovery, the codes, old access tokens, the support proof and the WAF decision)
- Decision owners: Architect / Backend / Infra
- Related: [ADR-002](ADR-002-cognito-authentication.md) ("Account page scope" and "The SDK path")

## Context

Store members must be able to change their email address. The address is also the Cognito sign-in name (`username_attributes = ["email"]`). Members must also be able to change their password. MFA (TOTP) is required for the whole pool. ADR-002 keeps the Cognito user API out of the browser: the `aws.cognito.signin.user.admin` scope opens every operation Cognito authorizes with the user's own access token, and it cannot be narrowed. With that scope, a stolen Store access token alone could replace the TOTP authenticator, move the sign-in address and then reset the password. It could also delete the Cognito user (`DeleteUser`). So the scope is not added and the email change is off.

Leaving the scope out of the OAuth clients does not keep the Cognito user API closed by itself.

- **The SDK path issues that scope.** Both app clients list `ALLOW_USER_AUTH` (ADR-002). Its tokens come from `InitiateAuth`, outside OAuth, and AWS documents that "access tokens from user pools API authentication only contain the `aws.cognito.signin.user.admin` scope". The flow needs the password and a current TOTP code (MFA is required). The frontends never use it. It is listed only because an app client needs at least one SDK flow and rotation excludes `ALLOW_REFRESH_TOKEN_AUTH`. Whether managed login works without it is not documented and is not verified.
- **The write attributes include `email`** on both clients (Terraform). An SDK-path token can therefore change the sign-in address with `UpdateUserAttributes`.
- **No pool or client setting blocks the token operations for TOTP and deletion.** No such setting was found for `AssociateSoftwareToken`, `VerifySoftwareToken` or `DeleteUser`. With MFA required, a user cannot turn MFA off, but can replace the authenticator.

What an attacker can do depends on what they hold:

| The attacker holds | Today (SDK path open, `email` writable) | SDK path closed, `email` not writable |
|---|---|---|
| A stolen Store access or refresh token (XSS, a shared device) | The application API as that user until the token expires (refresh: 8 hours at most). No Cognito user API: OAuth tokens have no admin scope. | Same |
| The password and one TOTP code (real-time phishing) | An SDK-path token: replace TOTP, move the address, delete the user. A lasting takeover. | One OAuth session (8 hours at most), with no way to change TOTP or the address, or to delete the user |
| The password only | Nothing (MFA is required) | Nothing |
| The member themself | Can move the address in Cognito outside the Store (the database follows only through `email-sync`), and can delete the Cognito user (the member is left without a sign-in) | Neither |

Facts this ADR relies on, from the AWS documentation (see References):

- The access token carries `auth_time`, the time the user completed authentication. A refresh does not reset it. The API can therefore require a recent sign-in.
- The authorization endpoint accepts `prompt=login`, which forces a new sign-in. It works with the managed login branding version, which the Demo domain uses (`managed_login_version = 2`). `max_age` is being rolled out gradually and is not relied on.
- If an app client's write attributes leave out `email`, `UpdateUserAttributes` of `email` with that client's token fails (`NotAuthorizedException`). The documentation does not say whether this also limits `AdminUpdateUserAttributes` (IAM).
- `AdminUpdateUserAttributes` (IAM) can set `email` and `email_verified = true` in one call.
- `GlobalSignOut` and `AdminUserGlobalSignOut` revoke the refresh tokens, and Cognito then refuses the old access tokens for its own operations. They do not clear the managed login cookie. The application API validates tokens locally, so it keeps accepting an old access token until it expires (Store: 60 minutes).
- A web ACL associated with a user pool evaluates requests to the user pool API, including operations authorized with an access token. Requests can be identified by the `x-amzn-cognito-operation-name` header.
- CloudTrail records user pool API operations as management events, with the user's `sub`.
- Threat protection needs the Plus plan. Its full-function adaptive authentication needs MFA to be optional, so it does not fit this pool.

## Options

Each option is judged on the same points: re-authentication, ownership of the old and the new address, the damage a stolen access token can do, TOTP replacement and deletion, the other sessions, Cognito and database consistency, concurrent changes, orders, and cost.

### 1. A restricted account-management sign-in (a third app client with the scope)

An "account" app client is the only one with `aws.cognito.signin.user.admin`. The account page signs in to it with `prompt=login` and short token lifetimes, then calls `UpdateUserAttributes` and `VerifyUserAttribute` from the browser.

- Re-authentication: yes, with `prompt=login`.
- Ownership: Cognito sends a code to the new address only. The old address is not checked.
- A stolen token from that client opens the full user API for its lifetime: the same takeover chain, only in a shorter window. That token lives in the browser.
- The SDK path, TOTP replacement and `DeleteUser` stay open.
- The database still follows through `email-sync`.
- Cost: low (one app client, one page).
- **Not adopted.** It narrows the time window, not what the token can do. A separate app client alone does not solve the problem.

### 2. A server-side BFF, with re-authentication for sensitive operations

A backend for frontend holds the tokens on the server, behind an HttpOnly, SameSite cookie with CSRF protection. Sensitive operations need a recent `auth_time`. The BFF exposes only the operations the Store needs.

- No token can be stolen from the browser. Script injection can still act through the open session until a sensitive operation asks for a new sign-in.
- If the BFF itself calls the user API, it holds the admin-scope token, so the TOTP and deletion operations are one bug away. The SDK path stays open.
- Cost: high. A new server component for frontends that are static S3 and CloudFront sites, a server-side session store, CSRF handling, and a change of the API's authentication model. ADR-002 already set this aside.
- **Not adopted now.** It moves where the tokens live, but it still needs re-authentication, ownership checks and the SDK-path fix below.

### 3. An IAM-authorized backend operation (recommended)

The browser keeps the OAuth tokens without the admin scope. The API changes the address itself. The Cognito call and the database transaction cannot be made atomic: Cognito takes no part in a database transaction, and either side can fail, or time out with an unknown result, after the other succeeded. So a change is a request with its own record and states. It moves only forward, and every step can be repeated safely.

#### Start: `POST /api/user/account/email-change`

- Requires a recent sign-in: the access token's `auth_time` at most 5 minutes old. The Store gets one through managed login with `prompt=login`, which asks for the password and TOTP again.
- The caller is the member linked to the token's `issuer` and `sub`.
- Refuses an address another member uses, or that another open request holds.
- Records the request in the database:
  - a random, unguessable id;
  - the member, the current address and the new address;
  - state `PENDING`, an expiry 10 minutes ahead and an attempt counter;
  - the `auth_time` of the sign-in that started it.
- Sends a code to the new address and one to the current address.
- One open request per member. A new start cancels the previous request and its codes.

#### Confirm: `POST /api/user/account/email-change/{id}/confirm`, with both codes

- Requires a recent sign-in again. The `auth_time` must be the start's sign-in or a later one, and at most 15 minutes old (5 minutes for the start plus the 10-minute code lifetime).
- The request must belong to the caller. It is looked up by its id and the caller's member id together, so another member's id answers `404`.
- The state must be `PENDING`, and the request must not have expired.
- If both codes match, one database transaction moves the request to `CONFIRMED` and clears the stored code values. The transition is a compare-and-set on the state, so the codes are consumed exactly once.
- A repeated confirm by the owner does not start a second change. It answers with the state the request has reached.

#### Apply

After `CONFIRMED`, in this order. Each step is recorded before the next one starts.

1. `AdminUpdateUserAttributes` with `email` set to the new address and `email_verified = true`. The state becomes `COGNITO_UPDATED`.
   - Setting the same values again is harmless, so a timeout or an unknown result is retried with the same values.
   - `AliasExistsException` means another Cognito user took the address after the start. The request becomes `FAILED`, the member is told, and nothing else changes.
2. One database transaction does the following. The state becomes `DB_UPDATED`.
   - It runs `UPDATE users SET email = <new> WHERE id = <member> AND email = <old>`, a compare-and-set.
   - If no row changed and the address already is the new one, the update had already been made (a retry).
   - If no row changed and the address is neither the old nor the new one, someone else changed it at the same time (`email-sync` or an administrator). The request becomes `FAILED` and goes to an administrator.
   - The same transaction writes an outbox row for the notice to the old address.
3. `AdminUserGlobalSignOut`, and the member's "tokens not before" time (see Sessions). The state becomes `SIGNED_OUT`.
4. The notice to the old address is sent from the outbox at least once, keyed by the request id. The state becomes `COMPLETED`.

#### Recovery

- A request resumes from its recorded state. It is never started again from the beginning.
  - The owner's next confirm call resumes it.
  - A job in the API resumes requests left in `CONFIRMED`, `COGNITO_UPDATED`, `DB_UPDATED` or `SIGNED_OUT` for longer than a few minutes. The Demo API runs only during service hours, so the job also runs at startup.
  - A row lock on the request (`SELECT … FOR UPDATE`) keeps the confirm call and the job from running the same step at once.
- Cognito is not rolled back. Once both codes are confirmed, the change goes forward. Moving the address back would be a second change, with its own risks.
- After a retry limit, the request becomes `FAILED` and raises an alert. An administrator finishes it with option 4.
- `email-sync` is not the recovery mechanism. It reads UserInfo with the member's own token, when the member calls it. So it repairs none of these cases:
  - the member does not sign in again (after the global sign-out, the old token is also expected to lose UserInfo; checked on the Demo);
  - the Cognito call failed, or its result is unknown (UserInfo still shows the old address);
  - the global sign-out or the notice is missing;
  - the address now belongs to another member (`409`).

  `email-sync` stays a repair for changes made outside the API, such as a change through the SDK path before it is closed.

#### Codes

- 8 digits from a cryptographically secure random generator.
- Stored only as an HMAC-SHA-256, with a server key kept outside the database (a Parameter Store SecureString, like the other secrets). The input covers the request id, the purpose (current or new address), the address and the code. A plain hash of a short code can be reversed by trying every value. The key stops that if the database leaks.
- Valid for 10 minutes after sending. A resend replaces the code, so the earlier code stops working.
- At most 5 wrong confirmations per request, counting both codes. After that, the request is cancelled. A new start needs a new recent sign-in.
- Compared in constant time. Consumed exactly once, by the confirm transaction. Never logged.
- Rate limits per member and per address on the start and the resend (with #121).

#### Sessions and old access tokens

- `AdminUserGlobalSignOut` revokes the refresh tokens on every device. Cognito then refuses the old access tokens for its own operations. The API validates tokens locally, though, so it accepts an old access token until it expires (Store: 60 minutes).
- Ways to close that window:
  - **A per-member "tokens not before" time** (recommended).
    - The Cognito filter refuses a token whose `iat` is earlier than this time.
    - The filter already reads `users` in the same query that resolves the identity (`user_identities` joined to `users`). A column on `users` therefore adds no lookup per request.
    - A sign-in after the change has a later `iat` and passes. A small clock tolerance is needed. The same mechanism can serve a password reset or an administrator action later.
  - Shorter access tokens (for example 15 minutes). The window shrinks but stays, and refreshes become more frequent.
  - Accepting the 60 minutes.
- Recommended: the "tokens not before" time, built with option 3 and set in step 3.

#### Other points

- Ownership: a code from both addresses. A member who lost the old mailbox goes to option 4.
- A stolen access token cannot change the address. The token is not a recent sign-in, and it gives no mailbox code. It cannot call the Cognito user API either.
- Orders: `users.id`, `issuer` and `sub` do not change. The `email-sync` tests already show that orders and the identity stay.
- New grant: the API's role gets `cognito-idp:AdminUpdateUserAttributes` and `cognito-idp:AdminUserGlobalSignOut`, on the one pool ARN. This changes ADR-002's consequence that the API needs no Cognito grant at runtime. CloudTrail records both calls.
- Cost: medium.
  - Amazon SES: a domain identity with DKIM, and leaving the SES sandbox (an AWS request, not instant).
  - The IAM grant, and the HMAC key in Parameter Store.
  - A request table and a "tokens not before" column (Flyway migrations, each applied with approval).
  - The resume job, and rate limits on both endpoints (with #121).
  - Two Store pages and the `prompt=login` re-authentication.
  - Integration tests with stand-ins for Cognito and SES. These cover each failure between the steps, and two confirm calls at once.

### 4. A support procedure (fallback, already in ADR-002)

An administrator handles a member who cannot use option 3, such as one who lost the old mailbox. Until option 3 exists, the administrator handles every change.

- **Order details are not proof of identity.**
  - An order number and its contents appear in the order emails and on the account page. A stolen session or a read mailbox reveals them.
  - They can support a request. They never decide it on their own.
- What the requester must prove:
  - **Control of the account:** a fresh sign-in with the password and TOTP. For example, the administrator asks the requester to start the request from the signed-in Store.
  - **The new address:** a code sent to it.
  - **The old address,** if it still works: a code sent to it.
- If the old mailbox is lost but the member can still sign in, the change waits a cooling-off period. A notice to the old address lets its owner cancel the change during that time.
- If the member can neither sign in nor reach the mailbox, this Demo cannot recover the account: it holds no other proof of identity. The member registers again, and the old member and its orders stay as they are. Relinking is ADR-002's P3, which needs proof that this Demo does not hold.
- The administrator never tells a requester the registered address. Every action needs approval, is recorded and is notified to the old address when it still works.
- No automation, so no new attack surface in code. Slow, and it depends on the operator.

## Closing the SDK path (needed whichever option is chosen)

As long as `ALLOW_USER_AUTH` and a writable `email` remain, anyone with the password and one TOTP code can take over the account through Cognito directly, whatever the Store offers. These are Terraform changes, each verified on the Demo first and approved separately:

1. **Remove `email` from the write attributes** of both app clients (read stays). Then no client token, OAuth or SDK, can move the address; only the IAM operation in option 3 can.
   - Check on the Demo that managed login sign-up still works. The address is the user name there, and it is not documented whether sign-up needs it writable.
2. **Find out whether managed login works without `ALLOW_USER_AUTH`.** For example, with only a server-side flow that needs IAM credentials (`ALLOW_ADMIN_USER_PASSWORD_AUTH`), which no one holds.
   - If it does, public `InitiateAuth` sign-in closes, and with it the admin-scope tokens.
   - The documentation does not state this, so it is the first Demo check.
3. **Only if managed login needs `ALLOW_USER_AUTH`, decide on a WAF web ACL on the user pool.** It is not adopted in advance. The decision rests on:
   - the result of step 2 on the Demo;
   - the cost for the Demo's traffic: a monthly charge for the web ACL and its rules, and a charge per request;
   - the alternative: detection only (step 4), with the remaining risk accepted in writing.

   If adopted, it blocks the public user API operations the frontends never call, matched on `x-amzn-cognito-operation-name`:
   - `InitiateAuth` and `RespondToAuthChallenge`;
   - `AssociateSoftwareToken` and `VerifySoftwareToken`;
   - `UpdateUserAttributes`, `DeleteUserAttributes` and `DeleteUser`;
   - `ChangePassword`, `SetUserMFAPreference` and `SetUserSettings`.

   Managed login and the OAuth endpoints stay allowed. Check on the Demo that managed login sign-in, sign-up, TOTP registration and the password reset still work.
4. **Detection.** A CloudTrail-based alert on the following operations, by `sub`, so an administrator can act:
   - `AssociateSoftwareToken` and `VerifySoftwareToken`;
   - `UpdateUserAttributes`;
   - `DeleteUser`.

   After a `DeleteUser`, the member and its orders remain. Relinking is an administrator action (ADR-002, P3).

## Decision (recommended, pending approval in #145)

- The `aws.cognito.signin.user.admin` scope stays off the Store and Admin clients.
- **Password change:** through the managed login reset, started from the account page (#144). This sign-in ends first, the code and the new password go to Cognito only, and the user signs in again. `ChangePassword` is not used. Other devices keep their sign-in until it expires (8 hours at most), unless option 3's global sign-out is later reused here.
- **Email change: option 3.** That means:
  - a recent sign-in, checked at both the start and the confirm (`prompt=login`; `auth_time` at most 5 minutes old at the start and 15 minutes at the confirm), and a request that belongs to the caller;
  - codes to both the old and the new address, stored as HMACs, valid for 10 minutes, at most 5 wrong attempts, and consumed once;
  - a request record whose steps go only forward and can be repeated: Cognito, then the database with a compare-and-set, then the global sign-out, then the notice. The owner's next call or a job resumes it, and an administrator finishes it after a retry limit. `email-sync` is not the recovery mechanism;
  - IAM limited to the two operations on the one pool;
  - a per-member "tokens not before" time, so the API also refuses the access tokens issued before the change.

  Option 4 stays as the fallback, and is the only path until option 3 is built.
- **Option 4** needs a fresh sign-in and codes. Order details alone never prove identity.
- **The SDK path is closed before option 3 goes live.** First, `email` is removed from the write attributes and managed login is checked without `ALLOW_USER_AUTH`. A WAF web ACL is considered only if managed login needs that flow, and is decided on that result and its cost.
- Options 1 and 2 are not adopted. Option 1 leaves the full scope in the browser. Option 2 costs a new server tier and still needs everything in option 3.

## Costs and risks

| Item | Cost | Risk if skipped |
|---|---|---|
| Write attributes without `email` | Terraform change, Demo check of sign-up | The SDK path can move the sign-in address |
| Managed login without `ALLOW_USER_AUTH` | Demo check | Password and one TOTP code give a lasting takeover |
| WAF web ACL (only if the check above fails) | Monthly and per-request charges, decided on the Demo result | Password and one TOTP code still give a lasting takeover; only the CloudTrail alert remains |
| Option 3 endpoints | API code, a request table, the HMAC key, the resume job, rate limits, failure tests | No self-service email change (option 4 only) |
| SES | Domain identity, DKIM, leaving the sandbox | Codes cannot be sent by the API |
| IAM grant to the API (two actions, one pool) | Separate IAM approval | Option 3 cannot run |
| Per-member "tokens not before" time in the API | A column on `users`, read by the existing identity query | Old access tokens work up to 60 minutes after a change |
| CloudTrail alert | Low | A takeover through Cognito goes unnoticed |

## To verify on the Demo before implementation

- Managed login sign-in, sign-up, TOTP registration and the password reset, with `email` not writable.
- Managed login without `ALLOW_USER_AUTH`, with only an IAM-only flow or with an empty list, if the API accepts one.
- `prompt=login` on the Demo domain, and the `auth_time` of the access token that follows.
- `AdminUpdateUserAttributes` with `email_verified = true` while `attributes_require_verification_before_update` is set: no code is sent, and the new address signs in.
- What a refresh token on another device does after `AdminUserGlobalSignOut`, and after a managed login password reset. Whether UserInfo refuses the old access token after the global sign-out.
- `AdminUpdateUserAttributes` called twice with the same values: the second call succeeds and sends nothing.
- The `iat` and `auth_time` of the tokens, against the API's clock, for the "tokens not before" tolerance.
- The WAF header match, if the WAF route is taken.

## References

- Amazon Cognito:
  - [Access token](https://docs.aws.amazon.com/cognito/latest/developerguide/amazon-cognito-user-pools-using-the-access-token.html)
  - [Authorization endpoint (`prompt`)](https://docs.aws.amazon.com/cognito/latest/developerguide/authorization-endpoint.html)
  - [Step-up authentication (`auth_time`)](https://docs.aws.amazon.com/cognito/latest/developerguide/cognito-user-pools-step-up-authentication.html)
  - [Public and server-side authorization (scope of SDK tokens)](https://docs.aws.amazon.com/cognito/latest/developerguide/authentication-flows-public-server-side.html)
  - [Attribute permissions](https://docs.aws.amazon.com/cognito/latest/developerguide/user-pool-settings-attributes.html)
  - [`AdminUpdateUserAttributes`](https://docs.aws.amazon.com/cognito-user-identity-pools/latest/APIReference/API_AdminUpdateUserAttributes.html)
  - [`AdminUserGlobalSignOut`](https://docs.aws.amazon.com/cognito-user-identity-pools/latest/APIReference/API_AdminUserGlobalSignOut.html)
  - [AWS WAF with user pools](https://docs.aws.amazon.com/cognito/latest/developerguide/user-pool-waf.html)
  - [CloudTrail](https://docs.aws.amazon.com/cognito/latest/developerguide/logging-using-cloudtrail.html)
  - [MFA](https://docs.aws.amazon.com/cognito/latest/developerguide/user-pool-settings-mfa.html)
  - [Threat protection](https://docs.aws.amazon.com/cognito/latest/developerguide/cognito-user-pool-settings-threat-protection.html)
  - [`CreateUserPoolClient`](https://docs.aws.amazon.com/cognito-user-identity-pools/latest/APIReference/API_CreateUserPoolClient.html)
