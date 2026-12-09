# ADR-003: Account Management with Amazon Cognito (Email Change and Credentials)

<!-- markdownlint-disable MD013 MD060 -->

- Status: Proposed. The recommendation below waits for approval in #145. Nothing in it is implemented: the email change stays off, and no IAM, SES, WAF or Terraform change is made.
- Date: 2026-12-09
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

The browser keeps the OAuth tokens without the admin scope. The API changes the address itself, in two steps:

1. `POST /api/user/account/email-change`: starts a change.
   - Requires a recent sign-in: the access token's `auth_time` at most 5 minutes old. The Store gets one through managed login with `prompt=login`, which asks for the password and TOTP again.
   - Refuses an address another member uses.
   - Sends a code to the new address and one to the current address. Each is a short random value, stored hashed with a 10-minute expiry and a small attempt limit.
   - One change per member can be open at a time.
2. `POST /api/user/account/email-change/confirm`: takes both codes, then:
   1. locks the member;
   2. calls `AdminUpdateUserAttributes` (`email`, `email_verified = true`);
   3. updates `users.email` in the same database transaction;
   4. calls `AdminUserGlobalSignOut`;
   5. notifies the old address.
   - If the database step fails after Cognito changed, the existing `email-sync` repairs it from UserInfo, as it does today.
   - Another Cognito user with the address answers `AliasExistsException`, which the API returns as a conflict.

How it fares on each point:

- Ownership: a code from both addresses. A member who lost the old mailbox goes to option 4.
- A stolen access token cannot change the address: the token is not a recent sign-in, and it gives no mailbox code. It has no Cognito user API either.
- Sessions: the refresh tokens on every device are revoked. Access tokens the API already accepted stay valid until they expire (60 minutes). Cutting them off needs a per-member "not before" time in the API (an extra lookup per request). That is a separate decision.
- Orders: `users.id`, `issuer` and `sub` do not change. The `email-sync` tests already show that orders and the identity stay.
- New grant: the API's role gets `cognito-idp:AdminUpdateUserAttributes` and `cognito-idp:AdminUserGlobalSignOut`, on the one pool ARN. This changes ADR-002's consequence that the API needs no Cognito grant at runtime. CloudTrail records both calls.
- Cost: medium.
  - Amazon SES: a domain identity with DKIM, and leaving the SES sandbox (an AWS request, not instant).
  - The IAM grant and the code store (Redis, which the API already uses).
  - Rate limits on both endpoints (with #121).
  - Two Store pages and the `prompt=login` re-authentication.
  - Integration tests with stand-ins for Cognito and SES.

### 4. A support procedure (fallback, already in ADR-002)

An administrator checks ownership through a separate channel: an order number together with its details. The administrator then makes the change with approval, records it and notifies the old address.

- No automation, so no new attack surface in code.
- Slow, and open to social engineering. It depends on the operator.
- Kept as the fallback for a member who lost the old mailbox, and as the only path until option 3 exists.

## Closing the SDK path (needed whichever option is chosen)

As long as `ALLOW_USER_AUTH` and a writable `email` remain, anyone with the password and one TOTP code can take over the account through Cognito directly, whatever the Store offers. These are Terraform changes, each verified on the Demo first and approved separately:

1. **Remove `email` from the write attributes** of both app clients (read stays). Then no client token, OAuth or SDK, can move the address; only the IAM operation in option 3 can.
   - Check on the Demo that managed login sign-up still works. The address is the user name there, and it is not documented whether sign-up needs it writable.
2. **Find out whether managed login works without `ALLOW_USER_AUTH`.** For example, with only a server-side flow that needs IAM credentials (`ALLOW_ADMIN_USER_PASSWORD_AUTH`), which no one holds.
   - If it does, public `InitiateAuth` sign-in closes, and with it the admin-scope tokens.
   - The documentation does not state this, so it is the first Demo check.
3. **Otherwise, a WAF web ACL on the user pool.** It blocks the public user API operations the frontends never call, matched on `x-amzn-cognito-operation-name`:
   - `InitiateAuth` and `RespondToAuthChallenge`;
   - `AssociateSoftwareToken` and `VerifySoftwareToken`;
   - `UpdateUserAttributes`, `DeleteUserAttributes` and `DeleteUser`;
   - `ChangePassword`, `SetUserMFAPreference` and `SetUserSettings`.

   Managed login and the OAuth endpoints stay allowed. Cost: a monthly charge for the web ACL and its rules, plus a charge per request. Check on the Demo that managed login sign-in, sign-up, TOTP registration and the password reset still work.
4. **Detection.** A CloudTrail-based alert on the following operations, by `sub`, so an administrator can act:
   - `AssociateSoftwareToken` and `VerifySoftwareToken`;
   - `UpdateUserAttributes`;
   - `DeleteUser`.

   After a `DeleteUser`, the member and its orders remain. Relinking is an administrator action (ADR-002, P3).

## Decision (recommended, pending approval in #145)

- The `aws.cognito.signin.user.admin` scope stays off the Store and Admin clients.
- **Password change:** through the managed login reset, started from the account page (#144). This sign-in ends first, the code and the new password go to Cognito only, and the user signs in again. `ChangePassword` is not used. Other devices keep their sign-in until it expires (8 hours at most), unless option 3's global sign-out is later reused here.
- **Email change: option 3.** That means:
  - a recent sign-in (`prompt=login`, `auth_time` at most 5 minutes old);
  - codes to both the old and the new address;
  - IAM limited to the two operations on the one pool;
  - a global sign-out and a notice to the old address after the change;
  - the database updated with the change, with `email-sync` repairing any drift.

  Option 4 stays as the fallback, and is the only path until option 3 is built.
- **The SDK path is closed before option 3 goes live.** First, `email` is removed from the write attributes and managed login is checked without `ALLOW_USER_AUTH`. A WAF rule is the alternative if managed login needs it.
- Options 1 and 2 are not adopted. Option 1 leaves the full scope in the browser. Option 2 costs a new server tier and still needs everything in option 3.

## Costs and risks

| Item | Cost | Risk if skipped |
|---|---|---|
| Write attributes without `email` | Terraform change, Demo check of sign-up | The SDK path can move the sign-in address |
| Managed login without `ALLOW_USER_AUTH`, or the WAF rule | Demo check. WAF: monthly and per-request charges | Password and one TOTP code give a lasting takeover |
| Option 3 endpoints | API code, Redis code store, rate limits, tests | No self-service email change (option 4 only) |
| SES | Domain identity, DKIM, leaving the sandbox | Codes cannot be sent by the API |
| IAM grant to the API (two actions, one pool) | Separate IAM approval | Option 3 cannot run |
| Per-member "not before" time in the API | One lookup per request, cacheable | Old access tokens work up to 60 minutes after a change |
| CloudTrail alert | Low | A takeover through Cognito goes unnoticed |

## To verify on the Demo before implementation

- Managed login sign-in, sign-up, TOTP registration and the password reset, with `email` not writable.
- Managed login without `ALLOW_USER_AUTH`, with only an IAM-only flow or with an empty list, if the API accepts one.
- `prompt=login` on the Demo domain, and the `auth_time` of the access token that follows.
- `AdminUpdateUserAttributes` with `email_verified = true` while `attributes_require_verification_before_update` is set: no code is sent, and the new address signs in.
- What a refresh token on another device does after `AdminUserGlobalSignOut`, and after a managed login password reset.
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
