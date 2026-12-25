# Cognito rollout: merge order, settings delivery and the Demo E2E check

<!-- markdownlint-disable MD013 MD060 -->

Status: updated 2026-12-25. The code of stages 4 to 6 is merged to `main` with every flag off (section 2). The API and the Store / Admin frontends are deployed to the Demo since 2026-12-25 with every flag off, and the Demo database has run V14 / V15. Of the AWS changes only the IAM permissions (stage 2, 2026-12-10) are applied: the user pool does not exist, and the Demo E2E (section 5) has not been carried out. Each remaining step needs its own approval, and the conditions in section 4 come before any flag is turned on. This document was first written as a plan on 2026-12-12; where the plan and what was done differ, both are stated. Design: [ADR-002](adr/ADR-002-cognito-authentication.md); tracking: #131.

## 1. Where things stand

| Stage (#131) | State |
|---|---|
| 1. Design and the Demo Terraform definitions (#132) | Merged. The definitions sit outside the Demo root (`infra/terraform/demo/deferred/`, #139); #156 (Draft) moves them back |
| 2. IAM (#116 "Order after merge" 1 to 3) | Applied to the Access root on 2026-12-10 (0 added, 1 changed, 0 destroyed; convergence `No changes`). The local evidence of Units A to D is reused, not repeated |
| 3. User Pool and App Clients (create window, #120) | Not started |
| 4 to 6. Backend, Store / Admin sign-in, legacy cut-off | Merged on 2026-12-16 (#142, #143, #147, #148, #144, #149; section 2); deployed to the Demo on 2026-12-25 with every flag off |

## 2. Merge order and contract

Order: **#142 → #143 → #147 → #148 → #144 → #149**. Each is a squash merge with `--match-head-commit`. All six were merged on 2026-12-16 (below, "What was done"); the rest of this section is the plan of 2026-12-12.

The branches are stacked: #143 contains #142; #147 contains #143; #148 contains #147; **#149 contains #143 but not #147 / #148**; #144 stands alone on `7b1db8b`. After a squash merge the next branch still carries its parent's original commits. The PR then shows the parent's change again, lines the branch changed further can conflict, and resolving them by hand, or applying one branch's diff over another (which is how a first local simulation of #149 over #148 silently undid #147 / #148), can revert the parent's change.

Before each merge (plan of 2026-12-12; the merges used merge commits instead, see below):

1. Rebase the branch onto the current `main` (the parent's squash commit is there), keeping only its own commits, and push. This is a history rewrite of that Draft branch and needs approval.
2. Check that the PR's diff against `main` is exactly its own change:

   | PR | Expected change (verified 2026-12-12 on a local simulation) |
   |---|---|
   | #142 | 34 files, +2027 / −23 (V14, the access token path, `user_identities`) |
   | #143 | 36 files, +1621 / −35 over #142 (registration, V15) |
   | #147 | 8 files, +320 / −6 over #143 (`LegacyAdminAccess`) |
   | #148 | 8 files, +233 / −13 over #147 (legacy enumeration) |
   | #144 | 61 files, +3237 / −16 (frontends, `packages/auth`, CI test steps) |
   | #149 | 5 files, +263 / −4 over #143: `README.md`, `docs/README.en.md`, `docs/README.ko.md`, ADR-002, ADR-003 only |

3. For #149 in particular: its diff against `main` touches documents only. Any change under `apps/` (for example to `AuthService.kt`, `JwtAuthenticationFilter.kt` or `LegacyAdminAccess.kt`) means #147 / #148 are being reverted: stop.
4. The README lines that #143 and #144 both edit are combined, not replaced (a local resolution exists).

### What was done (2026-12-16)

No branch was rebased or force-pushed. Each stacked branch was updated with merge commits:

1. Merge the parent's final head (it already contained the `main` the parent was squashed onto).
2. Check that the parent's squash commit has the same tree as that final head, and that its parent is the previous `main`. Only then record it with `git merge -s ours <squash>`, which keeps the branch's tree. Nothing else is merged with `ours`.
3. Merge any later `main` commits normally (only #149 needed this: #147, #148 and #144 came after #143).
4. Check the PR's diff against `main` file by file against the local simulation on `95ce286`, and wait for the PR's CI.

PR #144 branches from `main`, so it only merged `main` normally. Its one conflict, the README Cognito line in three languages, was resolved with the simulation's combined text, keeping `main`'s Spot line beside it.

| PR | Squash on `main` | Diff against `main` at merge | PR CI |
|---|---|---|---|
| #142 | `5a34a58` | 34 files, the same as the simulation | [run 49697062359](https://github.com/nagi4757/ec-portfolio/actions/runs/49697062359) |
| #143 | `940cdcd` | 36 files, the same as the simulation (plus the V15 rollback note in ADR-002) | [run 49697858389](https://github.com/nagi4757/ec-portfolio/actions/runs/49697858389) |
| #147 | `57de22e` | 8 files, the same as the simulation | [run 49698471783](https://github.com/nagi4757/ec-portfolio/actions/runs/49698471783) |
| #148 | `6eac905` | 8 files, the same as the simulation | [run 49699200620](https://github.com/nagi4757/ec-portfolio/actions/runs/49699200620) |
| #144 | `757a4dc` | 61 files, the same as the simulation except `ci.yml`: the Store and Admin test steps were already on `main` (#171), so only `Test auth package` is added | [run 49700225477](https://github.com/nagi4757/ec-portfolio/actions/runs/49700225477) |
| #149 | `dcb5510` | 5 documents, the same as the simulation; no change under `apps/` or `packages/` | [run 49701511847](https://github.com/nagi4757/ec-portfolio/actions/runs/49701511847) |

Each squash's tree is the same as its PR's final head. Flyway on `main` now ends at V15 (V14 from #142, V15 from #143).

Local evidence (2026-12-12): the simulation of this exact order on `main` `95ce286` gives the same tree as the one tested (backend unit 311 / 0, integration 145 / 0; `@ec/auth` 57; store-web 124 with lint and build; admin-web 124 with lint and build). Flyway: `main` ends at V13; V14 and V15 are taken only by #142 / #143.

## 3. Settings delivery

None of these values is a secret: the pool ID and the issuer are in every token, and the app clients are public clients with PKCE and no client secret. They come from the Demo Terraform outputs once the pool exists (`cognito_issuer`, `cognito_managed_login_url`, `cognito_app_client_ids`).

### Backend (ECS task definition)

Add to `local.ecs_api_environment` in `infra/terraform/demo/ecs_application.tf`, from the Cognito resources in the same root:

| Variable | Value | When |
|---|---|---|
| `APP_AUTH_COGNITO_ISSUER` | `cognito_issuer` | with the pool |
| `APP_AUTH_COGNITO_MANAGED_LOGIN_URL` | `cognito_managed_login_url` | with the pool |
| `APP_AUTH_COGNITO_STORE_CLIENT_ID` / `_ADMIN_CLIENT_ID` | `cognito_app_client_ids.store` / `.admin` | with the pool |
| `APP_AUTH_COGNITO_ENABLED` | `"false"`, then `"true"` | a separate change, after the values are deployed and checked |
| `APP_AUTH_LEGACY_ADMIN_ENABLED` | `"true"`, then `"false"` before the Admin Cognito flag | a separate change |
| `APP_AUTH_LEGACY_SIGNUP_ENABLED` | `"true"`, then `"false"` (#146) | a separate change |

Not through `ecs_api_secrets`: they are not secrets, and plain environment values keep the task definition reviewable in the plan. A change creates a new task definition revision, so it goes through the existing Demo plan gate and deploy path.

### Frontends (CI build)

The Store and Admin are built in one job of `.github/workflows/ci.yml`, and both read `VITE_COGNITO_CLIENT_ID`. The two client IDs therefore go on the two build steps (step-level `env`), not on the job:

| Variable | Store build step | Admin build step |
|---|---|---|
| `VITE_AUTH_COGNITO_ENABLED` | `false`, then `true` | `false`, then `true` |
| `VITE_COGNITO_MANAGED_LOGIN_URL` | the managed login URL | the same |
| `VITE_COGNITO_CLIENT_ID` | the Store client ID | the Admin client ID |
| `VITE_COGNITO_ACCOUNT_SETTINGS_ENABLED` | stays `false` (ADR-003: no browser email change) | not used |

The values are written in the workflow as reviewed literals and checked by the existing "Validate deployment environment" step, the way `VITE_API_BASE_URL` is today, not taken from repository variables that could change without a review.

## 4. Deployment order

1. Merge the backend PRs (#142 → #143 → #147 → #148) with the flags off (done 2026-12-16); deploy the API (done 2026-12-25, which ran V14 / V15 on the Demo database).
2. Merge #144 (flags off) and #149 (done 2026-12-16); deploy the frontends (done 2026-12-25).
3. Restore the definitions (#156) and create the pool in the create window (#120); confirm the window is closed again.
4. Deliver the backend values (section 3) with the Cognito flag still off; deploy; check that legacy sign-in and `GET /api/user/auth/me` behave as before.
5. Turn the backend Cognito flag on; deploy.
6. Turn legacy ADMIN off; then turn the Admin frontend flag on.
7. Turn the Store frontend flag on; later, legacy sign-up off.

Each step is reversed by turning its flag back. The migrations stay: V14 adds a table and V15 makes `users.password_hash` nullable, and the current code works with both. V15 cannot be undone once a Cognito-only member exists (ADR-002, "Rollback limits").

### Conditions before any flag is turned on

These are not merge conditions; they block turning the flags on, and they stay open:

- **I3, legacy accounts and linking.** Legacy sign-up does not prove that the member owns the address, and a linked legacy member keeps its `password_hash`. Before the first existing member is linked to a Cognito identity, decide what happens to that hash (disable it on linking, or close legacy sign-up first with `APP_AUTH_LEGACY_SIGNUP_ENABLED=false`, #146) and record the decision in ADR-002.
- **I4, self sign-up and the E2E.** The pool keeps self sign-up closed (`allow_admin_create_user_only = true`), while the Store flag sends sign-up to the managed login `/signup`, and E2E scenarios 1 to 6 assume self sign-up. Before the E2E and before the Store frontend flag (step 7), either a separately approved step opens self sign-up (an in-place `UpdateUserPool`, with the sending limits and bot protection decided first), or the E2E uses administrator-created test accounts and the sign-up scenarios are split out.

## 5. Demo E2E after the pool exists

Evidence rules: no password, verification code, TOTP secret, token or authorization code in any record or screenshot; mask email addresses; use only Demo test accounts.

| # | Scenario | Expected |
|---|---|---|
| 1 | Store sign-up from `/signup` (ja and ko) | managed login in that language; PKCE and `state` survive to `/auth/callback` |
| 2 | Verification code: correct, wrong, expired, resend | only the correct, unexpired code confirms |
| 3 | Sign in before confirming | refused |
| 4 | First sign-in | TOTP registration required (MFA for every user) |
| 5 | Member registration API after the first sign-in | `201`; the email and `email_verified` come from UserInfo. Repeating the call returns `200` with the same member and creates no second one |
| 6 | Order after registration | the order belongs to the new `users.id` |
| 7 | Sign out (`/logout`) | the managed login session ends; tokens gone from memory |
| 8 | Refresh near expiry, two tabs | one refresh at a time; a lost refresh ends the session, never a loop |
| 9 | Password reset from `/forgotPassword` | code by mail; an unregistered address gets the same answer; TOTP still registered afterwards |
| 10 | Login ID help page | no account or address disclosed |
| 11 | Admin sign-in with role ADMIN, `admin` group, Admin client | allowed |
| 12 | Admin API with a Store token, with a non-group user, with a non-ADMIN role | 403 each |
| 13 | A legacy ADMIN token after legacy ADMIN is off | refused |
| 14 | Tokens from the SDK path (`ALLOW_USER_AUTH`) | no unintended API access (`client_id` and scope checks) |
| 15 | CORS between the frontends and the managed login / API | no console errors |
| 16 | Existing member data | orders and addresses unchanged; no automatic linking by email |

Not in this round: linking existing accounts (needs an ownership-proof design first), the email change (ADR-003 option 3, server side, pending #145), self sign-up opening (sending limits and bot protection decided first).
