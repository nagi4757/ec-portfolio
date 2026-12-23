import { OidcClient, WebStorageStateStore, type SigninResponse, type UserProfile } from 'oidc-client-ts'
import type { CognitoConfig } from './config'
import { safeReturnTo } from './returnTo'

/** The managed login page a sign-in starts on. */
export type SignInScreen = 'signIn' | 'signUp' | 'forgotPassword'

/** What the callback learns from the round trip, besides the tokens. */
export type SignInState = {
    returnTo: string
    flow: SignInScreen
}

export type SessionEvent = 'signedIn' | 'refreshed' | 'expired' | 'signedOut'

export type CognitoSessionDeps = {
    /** Holds the PKCE verifier, `state` and `nonce` of one redirect: `sessionStorage`. */
    stateStorage: Storage
    /** Leaves the page: `window.location.assign`. */
    navigate: (url: string) => void
    /** Upper bound of the revocation call at sign-out. */
    revokeTimeoutMs?: number
}

export type SignInOptions = {
    returnTo?: string
    screen?: SignInScreen
    /** Managed login language (`ja`, `ko`). */
    lang?: string
}

export interface CognitoSession {
    readonly config: CognitoConfig
    isSignedIn(): boolean
    /** The scopes in the current access token (read for display, not verified here). */
    grantedScopes(): string[]
    /** Starts a sign-in through managed login (PKCE, S256). */
    signIn(options?: SignInOptions): Promise<void>
    /** Finishes the sign-in on the callback URL. A repeated call for the same URL shares one exchange. */
    completeSignIn(url: string): Promise<SignInState>
    /** A valid access token, refreshed first when it is about to expire; null when signed out. */
    accessToken(): Promise<string | null>
    /** Ends the session locally, for example when the API refused its token. */
    expire(): void
    /** Revokes the refresh token, clears the tokens and ends the managed login session. */
    signOut(): Promise<void>
    /**
     * Ends this sign-in (the refresh token is revoked and the tokens are cleared), then opens the
     * managed login password reset, with PKCE and `state` as for `signIn`. The code and the new
     * password go to Cognito only. The user signs in again with the new password.
     */
    resetPassword(options?: Omit<SignInOptions, 'screen'>): Promise<void>
    subscribe(listener: (event: SessionEvent) => void): () => void
}

type Tokens = {
    accessToken: string
    refreshToken: string | null
    idToken?: string
    scope?: string
    profile: UserProfile
    /** Epoch seconds. */
    expiresAt: number
}

export const STATE_PREFIX = 'oidc.'
/** An access token with less time left than this is refreshed before use. */
export const MIN_REMAINING_SECONDS = 60
const TOKEN_REQUEST_TIMEOUT_SECONDS = 10
const DEFAULT_REVOKE_TIMEOUT_MS = 3000
const LANG = /^[a-z]{2}$/

const SCREEN_PATHS: Record<SignInScreen, string> = {
    signIn: '/oauth2/authorize',
    signUp: '/signup',
    forgotPassword: '/forgotPassword',
}

/**
 * A Cognito sign-in session for one browser tab.
 *
 * - Tokens live only in this closure: never in `localStorage`,
 *   `sessionStorage` or a cookie. A reload signs in again through the
 *   managed login session.
 * - Only the PKCE verifier, `state` and `nonce` of the redirect in flight
 *   are stored, in `stateStorage`, and every entry is removed when the
 *   callback completes or fails, or a new sign-in starts.
 * - The refresh token rotates with no grace period, so it is used by one
 *   request at a time and never retried: a failed or lost refresh ends the
 *   session, and the user signs in again.
 */
export function createCognitoSession(config: CognitoConfig, deps: CognitoSessionDeps): CognitoSession {
    const base = config.managedLoginUrl
    const stateStore = new WebStorageStateStore({ store: deps.stateStorage, prefix: STATE_PREFIX })
    const client = new OidcClient({
        authority: base,
        client_id: config.clientId,
        redirect_uri: config.redirectUri,
        post_logout_redirect_uri: config.logoutUri,
        response_type: 'code',
        scope: config.scopes.join(' '),
        // Fixed endpoints of the managed login domain: no discovery request.
        metadata: {
            issuer: base,
            authorization_endpoint: `${base}/oauth2/authorize`,
            token_endpoint: `${base}/oauth2/token`,
            revocation_endpoint: `${base}/oauth2/revoke`,
            userinfo_endpoint: `${base}/oauth2/userInfo`,
            end_session_endpoint: `${base}/logout`,
        },
        stateStore,
        loadUserInfo: false,
        requestTimeoutInSeconds: TOKEN_REQUEST_TIMEOUT_SECONDS,
    })
    const logoutUrl = `${base}/logout?${new URLSearchParams({ client_id: config.clientId, logout_uri: config.logoutUri })}`
    const listeners = new Set<(event: SessionEvent) => void>()
    const completions = new Map<string, Promise<SignInState>>()
    let tokens: Tokens | null = null
    let refreshing: Promise<string | null> | null = null

    function emit(event: SessionEvent) {
        listeners.forEach((listener) => listener(event))
    }

    function end(event: 'expired' | 'signedOut') {
        tokens = null
        emit(event)
    }

    async function revokeQuietly(refreshToken: string) {
        await withTimeout(
            client.revokeToken(refreshToken, 'refresh_token'),
            deps.revokeTimeoutMs ?? DEFAULT_REVOKE_TIMEOUT_MS,
        ).catch(() => undefined)
    }

    /** Ends the local sign-in after any refresh in flight, so a late answer cannot bring it back. */
    async function endHere(): Promise<Tokens | null> {
        if (refreshing) await refreshing
        const current = tokens
        end('signedOut')
        return current
    }

    async function signInUrl({ returnTo, screen = 'signIn', lang }: SignInOptions): Promise<string> {
        await purgeState()
        const state: SignInState = { returnTo: safeReturnTo(returnTo), flow: screen }
        const request = await client.createSigninRequest({
            state,
            nonce: randomValue(),
            extraQueryParams: lang && LANG.test(lang) ? { lang } : undefined,
        })
        const url = new URL(request.url)
        url.pathname = SCREEN_PATHS[screen]
        return url.toString()
    }

    async function purgeState() {
        const keys = await stateStore.getAllKeys()
        await Promise.all(keys.map((key) => stateStore.remove(key)))
    }

    async function finishSignIn(url: string): Promise<SignInState> {
        try {
            const response = await client.processSigninResponse(url)
            tokens = toTokens(response)
            emit('signedIn')
            return readState(response.userState)
        } finally {
            await purgeState()
        }
    }

    async function refresh(): Promise<string | null> {
        const current = tokens
        if (!current) return null
        if (!current.refreshToken) {
            end('expired')
            return null
        }
        let next: Tokens
        try {
            const response = await client.useRefreshToken({
                state: {
                    refresh_token: current.refreshToken,
                    id_token: current.idToken,
                    session_state: null,
                    scope: current.scope,
                    profile: current.profile,
                },
                timeoutInSeconds: TOKEN_REQUEST_TIMEOUT_SECONDS,
            })
            next = toTokens(response, current)
        } catch {
            // Cognito spent the refresh token when it received it, whether it
            // then answered with an error or the answer was lost: a retry
            // cannot succeed.
            if (tokens === current) end('expired')
            return null
        }
        // Signed out or expired while the request was out: drop the answer.
        if (tokens !== current) return null
        tokens = next
        emit('refreshed')
        return next.accessToken
    }

    return {
        config,
        isSignedIn: () => tokens !== null,
        grantedScopes: () => (tokens ? readScopeClaim(tokens.accessToken) : []),

        async signIn(options = {}) {
            deps.navigate(await signInUrl(options))
        },

        completeSignIn(url) {
            let completion = completions.get(url)
            if (!completion) {
                completion = finishSignIn(url)
                completions.set(url, completion)
            }
            return completion
        },

        async accessToken() {
            const current = tokens
            if (!current) return null
            if (current.expiresAt - nowSeconds() > MIN_REMAINING_SECONDS) return current.accessToken
            refreshing ??= refresh().finally(() => {
                refreshing = null
            })
            return refreshing
        },

        expire() {
            if (tokens) end('expired')
        },

        async signOut() {
            const current = await endHere()
            await purgeState()
            if (current?.refreshToken) await revokeQuietly(current.refreshToken)
            deps.navigate(logoutUrl)
        },

        async resetPassword(options = {}) {
            // The request is built first: if that fails, the user stays signed in.
            const url = await signInUrl({ ...options, screen: 'forgotPassword' })
            const current = await endHere()
            if (current?.refreshToken) await revokeQuietly(current.refreshToken)
            deps.navigate(url)
        },

        subscribe(listener) {
            listeners.add(listener)
            return () => {
                listeners.delete(listener)
            }
        },
    }
}

function toTokens(response: SigninResponse, previous?: Tokens): Tokens {
    if (!response.access_token) throw new Error('The token response has no access token')
    return {
        accessToken: response.access_token,
        refreshToken: response.refresh_token ?? null,
        idToken: response.id_token ?? previous?.idToken,
        scope: response.scope ?? previous?.scope,
        profile: response.profile ?? previous?.profile,
        expiresAt: response.expires_at ?? 0,
    }
}

function readState(value: unknown): SignInState {
    const data: Record<string, unknown> = value && typeof value === 'object' ? { ...value } : {}
    const flow = data.flow === 'signUp' || data.flow === 'forgotPassword' ? data.flow : 'signIn'
    return { returnTo: safeReturnTo(data.returnTo), flow }
}

function readScopeClaim(accessToken: string): string[] {
    try {
        const payload = accessToken.split('.')[1] ?? ''
        const json = atob(payload.replace(/-/g, '+').replace(/_/g, '/'))
        const scope: unknown = JSON.parse(json).scope
        return typeof scope === 'string' ? scope.split(' ').filter(Boolean) : []
    } catch {
        return []
    }
}

function randomValue(): string {
    const bytes = crypto.getRandomValues(new Uint8Array(32))
    return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
}

function nowSeconds(): number {
    return Math.floor(Date.now() / 1000)
}

function withTimeout<T>(promise: Promise<T>, ms: number): Promise<T> {
    let timer: ReturnType<typeof setTimeout> | undefined
    const timeout = new Promise<never>((_, reject) => {
        timer = setTimeout(() => reject(new Error('timeout')), ms)
    })
    return Promise.race([promise, timeout]).finally(() => clearTimeout(timer))
}
