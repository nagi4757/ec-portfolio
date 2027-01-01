# Store Web

## Local configuration

Run the following from the repository root for initial setup. Keep an existing local env file rather than overwriting it.

```sh
npm ci
cp apps/store-web/.env.example apps/store-web/.env.local
npm run dev --workspace=store-web
```

The dev UI is at `http://localhost:5174` (Vite binds to `127.0.0.1`, with a strict port).
With an empty `VITE_API_BASE_URL`, requests use relative `/api/...` paths and Vite proxies them to `http://127.0.0.1:8081`.

For a direct API connection, edit this app's ignored `.env.local`:

```dotenv
# Documentation placeholder only; replace locally with the approved HTTPS API origin.
VITE_API_BASE_URL=https://api.example.invalid
```

- Use the API **origin only**, without `/api`, a query string, credentials, or a fragment. Whitespace around the value and trailing slashes are removed by the client.
- This setting belongs to the app; the repository-root Docker Compose `.env` does not configure Vite.
- Vite embeds `VITE_*` values into the browser bundle. They are public, not secret storage. Do not add passwords, JWTs, AWS credentials, or origin-verification tokens.
- Never commit the actual deployment URL or local env files. Only `.env.example` is tracked.
- Restart the dev server after changing env files. For production, set the value before building (for example in this app's ignored `.env.production.local`) and rebuild; changing the server environment cannot update an existing bundle.
- The dev proxy is not included in `dist`. An empty production base requires a separately provided same-origin `/api` reverse proxy. Otherwise configure an explicit API origin.

## Product pictures

`public/assets/products/` holds the pictures of the Demo's products. A product stores the address of its picture (`imageUrl`), such as `<Store origin>/assets/products/<name>-<hash>.webp`; there is no upload. `/assets/*` is cached as immutable for a year, so a changed picture gets a new name. Sources and licenses: [docs/demo-product-images.md](../../docs/demo-product-images.md).

## Cognito sign-in (feature flag, off by default)

`VITE_AUTH_COGNITO_ENABLED=true` turns on Amazon Cognito sign-in (ADR-002, step P2). With the flag off, or with a malformed value, the legacy screens stay as they are.

| Variable | Value |
|---|---|
| `VITE_AUTH_COGNITO_ENABLED` | `true` to turn it on; anything else is off |
| `VITE_COGNITO_MANAGED_LOGIN_URL` | `https://<prefix>.auth.<region>.amazoncognito.com` (Terraform output `cognito_managed_login_url`) |
| `VITE_COGNITO_CLIENT_ID` | the Store app client ID (`cognito_app_client_ids.store`) |
| `VITE_COGNITO_ACCOUNT_SETTINGS_ENABLED` | `true` requests `aws.cognito.signin.user.admin` for the email change. Keep it off: the scope lets a stolen access token replace the TOTP authenticator and the sign-in address, and is not added to the Store app client (ADR-002, #145). |
| `VITE_COGNITO_SIGN_UP_ENABLED` | `true` sends `/signup` to managed login. Keep it off while the user pool's self sign-up is closed: the legacy sign-up form stays, also with Cognito sign-in on (ADR-002). |

The callback URL is `<origin>/auth/callback` and the sign-out URL is `<origin>/`, as registered on the app client. The app client accepts only the custom domain, so the local dev server (`http://127.0.0.1:5174`) cannot complete a real sign-in.

### Pages

| Function | Where |
|---|---|
| Sign-in (`/login`) | Managed login. The page explains that the login ID is the email address. Until existing members are linked (P3), the legacy form stays below it. |
| Sign-up (`/signup`), email code and resend | The legacy form while the pool's self sign-up is closed (`VITE_COGNITO_SIGN_UP_ENABLED` off); then managed login (`/signup`). In both cases, after a Cognito user's first sign-in, `/auth/callback` asks for a name and calls `POST /api/user/auth/registration`. The email address comes from Cognito through the API, never from this page. |
| Forgotten login ID (`/help/login-id`) | Guidance only. It never looks up an account or says whether an address is registered. |
| Forgotten password (`/help/password`) | Managed login (`/forgotPassword`). After the reset, the callback says that the reset is done. |
| Account page (`/mypage`), password change (`/mypage/password`) | The password changes through the managed login reset, not with the current password. The page explains the difference, then ends this sign-in (revokes the refresh token, clears the tokens) and opens `/forgotPassword` with PKCE and `state`. The code and the new password go to Cognito only. After the reset the user signs in again and the callback says that the reset is done. Sign-ins on other devices are not ended here; they last until they expire (at most 8 hours). |
| Email change (`/mypage/email`) | `UpdateUserAttributes`, then `VerifyUserAttribute`, then `POST /api/user/auth/email-sync`. Needs the account settings scope, which is not added (#145): the page says that the function is unavailable. |
| Sign-out | The header and the account page |

### How the session works

The shared package `packages/auth` (`@ec/auth`) does the OIDC work for both apps:

- Sign-in uses the authorization code grant with PKCE (S256), `state` and `nonce`, through `oidc-client-ts`' `OidcClient`. The managed login endpoints come from `VITE_COGNITO_MANAGED_LOGIN_URL`; nothing is discovered at run time.
- `sessionStorage` holds only the PKCE verifier, `state` and `nonce` of the redirect in flight. They are removed when the callback completes or fails, or when a new sign-in starts.
- Tokens are kept in memory only, never in `localStorage`, `sessionStorage` or a cookie. A reload goes back through managed login, which signs in again without a password while its one-hour session lasts.
- The access token is refreshed when less than 60 seconds remain, one request at a time. Cognito rotates the refresh token with no grace period, so a refused or lost refresh is never retried: the session ends and the app shows the sign-in page with a session-expired message.
- A 401 from the API for a Cognito token ends the session in the same way. The exception is `IDENTITY_NOT_LINKED`, which the callback handles.
- `returnTo` accepts only a path on this site, not an absolute URL, `//host`, a backslash or a sign-in path. Both sign-ins on `/login` follow it: the callback after managed login, and the legacy form. Without it, or with a refused value, the sign-in goes to `/`.
- Sign-out works in three steps:
  1. it revokes the refresh token (`/oauth2/revoke`, up to 3 seconds);
  2. it clears the tokens in memory;
  3. it leaves for managed login's `/logout`, which comes back to `/`.

## PAY.JP test mode

By default the checkout offers the demo (mock) payment methods. A local build given
`VITE_PAYJP_LOCAL_TEST_ENABLED=true` and a `pk_test_` key in `VITE_PAYJP_PUBLIC_KEY`
shows PAY.JP instead: `/checkout/payment/:orderId` takes the card in PAY.JP's own widget,
and `/checkout/payment/:orderId/return` receives the browser back from 3-D Secure.

- Only the API's payment status settles an order; the browser's answer never does.
- The client secret stays in memory. Only the open order id and the id of the member who opened
  it are kept in `sessionStorage`. Signing out forgets both and the checkout key, and a tab that
  changed hands without a sign-out (an expired session) never offers one member's payment to
  another (#192). An answer that arrives after the sign-in that asked for it has ended (a
  checkout, resume, status check, confirm or cancel) changes nothing: no secret, open order, key
  or badge. The payment page then drops the payment and says how to go on: sign in as the member
  who ordered and open the order from the order history. The automatic status checks stop before
  the next request once that sign-in ends or the page goes, and a late `401` for an earlier
  sign-in does not end the current one. The header follows a legacy sign-in or sign-out made in
  another tab.
- The build refuses a secret key or a live key in any `VITE_*` value.
- The Demo build takes `VITE_PAYJP_DEMO_TEST_ENABLED` and `VITE_PAYJP_PUBLIC_KEY` only from two
  literals in the "Build Store for production" step of `.github/workflows/ci.yml` (#195). Turning
  them on is a reviewed change of that file, made only after the API is at `payjp_demo_stage=on`
  ([infra/terraform/demo/README.md](../../infra/terraform/demo/README.md)); the push that merges
  it starts the store release. `contract.test.ts` refuses any other source, a value that is not
  `'true'`/`'false'` or a `pk_test_` key, and a key without the switch. The Demo is at that
  stage: the literals are `'true'` and the test public key, and its checkout takes PAY.JP test cards.
- The API refuses a new checkout whose payment method belongs to the other provider (400
  `VALIDATION_FAILED`, nothing reserved): a mock method while the API runs PAY.JP, or `payjp`
  while it runs the mock. While PAY.JP drains, a new checkout gets 503 `NEW_PAYMENTS_SUSPENDED`
  whatever its method.

Starting the API and the store with the out-of-repo test keys, the bundle check, and the
real-API E2E scenarios are in [docs/payjp-local-test-mode.md](../../docs/payjp-local-test-mode.md).

## API and authentication assumptions

The client sends `Authorization: Bearer <token>` when a saved token exists, and `Content-Type: application/json` for JSON request bodies. It does not enable cross-origin cookie credentials.

Store requests use the saved login token. USER and ADMIN access to user APIs is decided by the backend.

A 401 from a protected request clears the session and redirects to `/login` only when its original, non-empty token still matches the current token. A late 401 cannot clear a newer login. Failed login/signup requests stay on the form; 403 does not clear the session.

The client accepts successful JSON responses, including 201, and returns no value for 204. Cart mutations still use their existing 200 JSON response. HTML 200 responses, malformed JSON, and empty non-204 responses are errors, not application data. Typed API errors preserve HTTP status, error code, and correlation ID when available without exposing the raw response body in error messages.

For direct browser-to-API access, verify that the deployed API/gateway:

- Allows the exact frontend Origin, including scheme and port. `localhost` and `127.0.0.1` are different origins.
- Allows OPTIONS preflight, the requested method, `Authorization`, and `Content-Type`.
- Exposes `X-Correlation-ID` if clients need to read it, and preserves CORS headers on error responses.
- Forwards authorization and does not share/cache personalized responses between users.

Do not bypass CORS with `no-cors` or place any gateway verification secret in the frontend.

## Offline verification

With dependencies already installed, these commands need no API server:

```sh
npm run lint --workspace=store-web
npm run build --workspace=store-web
```

Build runs `tsc -b` before Vite. It checks TypeScript and creates `apps/store-web/dist`; it does not verify network connectivity or server behavior.

## Live integration checklist

- Product list/detail: loading, empty, not-found, and inactive product handling.
- Signup/login: success, duplicate email, wrong credentials, connection failure, and expired sessions.
- Cognito, on the Demo once the user pool exists:
  - Managed login in `ja` and `ko`.
  - Sign-up and its code, and the first TOTP registration.
  - The registration on the callback.
  - The `/signup` and `/forgotPassword` pages keeping PKCE and `state` (not verified offline).
  - Refresh and its rotation.
  - Sign-out ending the managed login session.
- Cart: stock limits, inactive items, removal, and no per-product detail requests.
- Checkout: required shipping address, order creation, insufficient stock, and failure feedback.
- Order list/detail: shipping snapshot, legacy null address, permitted cancellation, and 409 feedback.
- Check Network for the configured API origin, CORS preflight, Bearer headers, and JSON/204 responses.
- Check expired-token 401, role-related 403, and network/5xx failure feedback.
- Verify ja/ko switching for the added error messages and unchanged navigation.
- Refresh a nested route directly; the frontend host must support SPA history fallback without rewriting API errors to HTML.

Use dummy test accounts only. Do not include tokens, addresses, passwords, or raw private responses in reports or shared logs.
