# Admin Web

## Local configuration

Run the following from the repository root for initial setup. Keep an existing local env file rather than overwriting it.

```sh
npm ci
cp apps/admin-web/.env.example apps/admin-web/.env.local
npm run dev --workspace=admin-web
```

The dev UI is at `http://localhost:5173` (Vite binds to `127.0.0.1`, with a strict port).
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

## Cognito sign-in (feature flag, off by default)

`VITE_AUTH_COGNITO_ENABLED=true` turns on Amazon Cognito sign-in for administrators (ADR-002, step P2). With the flag off, or with a malformed value, the legacy login form stays as it is. With the flag on, the Admin app offers Cognito sign-in only, through the Admin app client (MFA required by the user pool).

| Variable | Value |
|---|---|
| `VITE_AUTH_COGNITO_ENABLED` | `true` to turn it on; anything else is off |
| `VITE_COGNITO_MANAGED_LOGIN_URL` | `https://<prefix>.auth.<region>.amazoncognito.com` (Terraform output `cognito_managed_login_url`) |
| `VITE_COGNITO_CLIENT_ID` | the Admin app client ID (`cognito_app_client_ids.admin`), never the Store one |

How an administrator is let in:

- After the callback, the app asks `GET /api/user/auth/me` for the member. It lets the user in only when the returned role is `ADMIN`. That is the effective role, so all three conditions hold: the DB role, the Cognito group and the Admin client.
- A customer, an unlinked Cognito user, or a member missing a condition sees the administrator-account message and can sign out.
- The role is used for navigation only. The API checks every request.
- The Admin app links only to sign-in and offers no sign-up. The user pool is shared, so once self sign-up opens, the Admin client's managed login can still show a sign-up link. A user who signs up there is an ordinary customer and cannot enter (ADR-002).

### How the session works

The shared package `packages/auth` (`@ec/auth`) does the OIDC work for both apps:

- Sign-in uses the authorization code grant with PKCE (S256), `state` and `nonce`, through `oidc-client-ts`' `OidcClient`. The managed login endpoints come from `VITE_COGNITO_MANAGED_LOGIN_URL`; nothing is discovered at run time.
- `sessionStorage` holds only the PKCE verifier, `state` and `nonce` of the redirect in flight. They are removed when the callback completes or fails, or when a new sign-in starts.
- Tokens are kept in memory only, never in `localStorage`, `sessionStorage` or a cookie. A reload goes back through managed login, which signs in again without a password while its one-hour session lasts.
- The access token is refreshed when less than 60 seconds remain, one request at a time. Cognito rotates the refresh token with no grace period, so a refused or lost refresh is never retried: the session ends and the app shows the sign-in page with a session-expired message.
- A 401 from the API for a Cognito token ends the session in the same way. The exception is `IDENTITY_NOT_LINKED`, which the callback handles.
- `returnTo` accepts only a path on this site, not an absolute URL, `//host`, a backslash or a sign-in path.
- Sign-out works in three steps:
  1. it revokes the refresh token (`/oauth2/revoke`, up to 3 seconds);
  2. it clears the tokens in memory;
  3. it leaves for managed login's `/logout`, which comes back to `/`.

## API and authentication assumptions

The client sends `Authorization: Bearer <token>` when a saved token exists, and `Content-Type: application/json` for JSON request bodies. It does not enable cross-origin cookie credentials.

The login response's `user.role` is used only for the ADMIN navigation guard. No JWT payload is decoded. Browser storage is not trusted for authorization: the backend remains the source of truth and enforces every Admin API request.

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
npm run lint --workspace=admin-web
npm run build --workspace=admin-web
```

Build runs `tsc -b` before Vite. It checks TypeScript and creates `apps/admin-web/dist`; it does not verify network connectivity or server behavior.

## Live integration checklist

- Admin login: ADMIN enters; USER receives an administrator-account message without saving that login.
- Product/category lists: loading, empty, load failure/retry, and forbidden responses.
- Product/category forms: create/update, missing record, invalid route ID, and failed saves retaining input.
- Product deactivation/reactivation and category deletion: 204 responses, failures, and refresh.
- Order list/detail/status transitions: permitted transitions, 404/409 feedback, and shipping details.
- Check Network for the configured API origin, CORS preflight, Bearer headers, and JSON/204 responses.
- Check expired-token 401, role-related 403, and network/5xx failure feedback.
- Verify ja/ko switching for the added error messages and unchanged navigation.
- Refresh a nested route directly; the frontend host must support SPA history fallback without rewriting API errors to HTML.

Use dummy test accounts only. Do not include tokens, addresses, passwords, or raw private responses in reports or shared logs.
