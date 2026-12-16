// Test doubles for the Cognito session: an in-memory Storage and a fake
// managed login domain (token and revocation endpoints) behind a stubbed
// fetch. Used by this package's tests and by the frontends' tests.
import type { CognitoConfig } from './config'

export const TEST_CONFIG: CognitoConfig = {
    managedLoginUrl: 'https://ec-portfolio-demo.auth.ap-northeast-1.amazoncognito.com',
    region: 'ap-northeast-1',
    clientId: 'storeclient0000000000000000',
    redirectUri: 'https://store.example.test/auth/callback',
    logoutUri: 'https://store.example.test/',
    scopes: ['openid', 'email'],
}

export class MemoryStorage implements Storage {
    private readonly items = new Map<string, string>()

    get length() {
        return this.items.size
    }

    clear() {
        this.items.clear()
    }

    getItem(key: string) {
        return this.items.get(key) ?? null
    }

    key(index: number) {
        return [...this.items.keys()][index] ?? null
    }

    removeItem(key: string) {
        this.items.delete(key)
    }

    setItem(key: string, value: string) {
        this.items.set(key, value)
    }

    keys() {
        return [...this.items.keys()]
    }

    values() {
        return [...this.items.values()]
    }
}

/** How the fake token endpoint answers a refresh. */
export type RefreshAnswer = 'rotate' | 'invalid_grant' | 'lost'

export type TokenRequest = { path: string; params: URLSearchParams }

export class FakeCognito {
    readonly requests: TokenRequest[] = []
    refreshAnswer: RefreshAnswer = 'rotate'
    /** The nonce of the sign-in in flight; the ID token carries it back. */
    nonce = ''
    revokeAnswer: 'ok' | 'error' | 'hang' = 'ok'
    scope = 'openid email'
    private issued = 0
    private gate: Promise<void> | null = null
    private release: (() => void) | null = null

    private readonly config: CognitoConfig

    constructor(config: CognitoConfig = TEST_CONFIG) {
        this.config = config
    }

    /** Holds every token answer until `open()`. */
    hold() {
        this.gate = new Promise((resolve) => {
            this.release = resolve
        })
    }

    open() {
        this.release?.()
        this.gate = null
    }

    tokenRequests(grantType: string) {
        return this.requests.filter((request) => request.path === '/oauth2/token'
            && request.params.get('grant_type') === grantType)
    }

    readonly fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
        const url = new URL(String(input))
        if (url.origin !== this.config.managedLoginUrl) throw new TypeError(`unexpected host ${url.origin}`)
        const params = new URLSearchParams(String(init?.body ?? ''))
        this.requests.push({ path: url.pathname, params })

        if (url.pathname === '/oauth2/revoke') {
            if (this.revokeAnswer === 'hang') return new Promise<Response>(() => undefined)
            return this.revokeAnswer === 'ok' ? json(200, null) : json(400, { error: 'unsupported_token_type' })
        }
        if (url.pathname !== '/oauth2/token') return json(404, { error: 'not_found' })

        if (this.gate) await this.gate
        const grantType = params.get('grant_type')
        if (grantType === 'authorization_code') return json(200, this.tokenSet(this.nonce))
        if (grantType !== 'refresh_token') return json(400, { error: 'unsupported_grant_type' })
        if (this.refreshAnswer === 'lost') throw new TypeError('Failed to fetch')
        if (this.refreshAnswer === 'invalid_grant') return json(400, { error: 'invalid_grant' })
        return json(200, this.tokenSet())
    }

    private tokenSet(nonce?: string) {
        this.issued += 1
        const now = Math.floor(Date.now() / 1000)
        const common = { sub: 'subject-1', iss: 'https://cognito-idp.ap-northeast-1.amazonaws.com/ap-northeast-1_Test', iat: now, exp: now + 3600 }
        return {
            access_token: unsignedJwt({ ...common, token_use: 'access', client_id: this.config.clientId, scope: this.scope, n: this.issued }),
            id_token: unsignedJwt({ ...common, token_use: 'id', aud: this.config.clientId, auth_time: 1, ...(nonce ? { nonce } : {}) }),
            refresh_token: `refresh-${this.issued}`,
            expires_in: 3600,
            token_type: 'Bearer',
        }
    }
}

export function accessTokenNumber(token: string | null): number | null {
    if (!token) return null
    const payload: unknown = JSON.parse(atob(token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')))
    return typeof payload === 'object' && payload !== null && 'n' in payload ? Number(payload.n) : null
}

function unsignedJwt(payload: Record<string, unknown>): string {
    const encode = (value: unknown) => btoa(JSON.stringify(value)).replace(/=+$/, '').replace(/\+/g, '-').replace(/\//g, '_')
    return `${encode({ alg: 'RS256', kid: 'test' })}.${encode(payload)}.signature`
}

function json(status: number, body: unknown): Response {
    return new Response(body === null ? '' : JSON.stringify(body), {
        status,
        headers: { 'Content-Type': 'application/json' },
    })
}
