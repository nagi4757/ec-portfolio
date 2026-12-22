import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { MIN_REMAINING_SECONDS } from '@ec/auth'
import { accessTokenNumber, FakeCognito, TEST_CONFIG } from '@ec/auth/testing'

// The Store's API client and member on a real Cognito session (@ec/auth), with stand-ins for the
// managed login token endpoint and the API. Managed login itself, email and TOTP are checked on the
// Demo; these tests do not show that they work.
const harness = vi.hoisted(() => ({ navigations: [] as string[] }))

vi.mock('@/lib/cognitoAuth', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/lib/cognitoAuth')>()
    const { createCognitoSession } = await import('@ec/auth')
    const { MemoryStorage, TEST_CONFIG: config } = await import('@ec/auth/testing')
    const cognitoSession = createCognitoSession(config, {
        stateStorage: new MemoryStorage(),
        navigate: (url) => void harness.navigations.push(url),
        revokeTimeoutMs: 50,
    })
    return { cognitoSession, cognitoMember: actual.createCognitoMember(cognitoSession) }
})

const { cognitoSession, cognitoMember } = await import('@/lib/cognitoAuth')
const { api } = await import('@/lib/api')
const { authApi } = await import('@/features/auth/api')
const session = cognitoSession!

const START = new Date('2026-12-09T00:00:00Z')
const MEMBER = { id: 42, email: 'member@example.test', name: 'Member', role: 'USER' }

type ApiCall = { path: string; token: number | null }

function json(status: number, body: unknown): Response {
    return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

describe('Store sign-in flows against stand-ins', () => {
    let cognito: FakeCognito
    let apiCalls: ApiCall[]
    let answer: (path: string) => Response | Promise<Response>

    beforeEach(() => {
        vi.useFakeTimers({ toFake: ['Date'] })
        vi.setSystemTime(START)
        cognito = new FakeCognito()
        apiCalls = []
        answer = () => json(200, MEMBER)
        vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
            const url = String(input)
            if (url.startsWith(TEST_CONFIG.managedLoginUrl)) return cognito.fetch(input, init)
            const authorization = (init?.headers as Record<string, string> | undefined)?.Authorization
            const path = new URL(url, 'https://api.test').pathname
            apiCalls.push({ path, token: authorization ? accessTokenNumber(authorization.slice('Bearer '.length)) : null })
            return Promise.resolve(answer(path))
        })
        const entries = new Map<string, string>()
        vi.stubGlobal('localStorage', {
            getItem: (key: string) => entries.get(key) ?? null,
            setItem: (key: string, value: string) => void entries.set(key, value),
            removeItem: (key: string) => void entries.delete(key),
        })
        harness.navigations.length = 0
    })

    afterEach(async () => {
        await session.signOut()
        vi.unstubAllGlobals()
        vi.useRealTimers()
    })

    function lastNavigation(): URL {
        const url = harness.navigations.at(-1)
        if (!url) throw new Error('no navigation')
        return new URL(url)
    }

    async function completeFrom(authorize: URL) {
        cognito.nonce = authorize.searchParams.get('nonce') ?? ''
        return session.completeSignIn(`${TEST_CONFIG.redirectUri}?code=c&state=${authorize.searchParams.get('state')}`)
    }

    async function signIn() {
        await session.signIn()
        return completeFrom(lastNavigation())
    }

    function expireSoon() {
        vi.setSystemTime(START.getTime() + (3600 - MIN_REMAINING_SECONDS + 1) * 1000)
    }

    it('completes a new member: the first API call finds no member, registration creates it', async () => {
        await signIn()
        answer = (path) => path.endsWith('/me')
            ? json(401, { code: 'IDENTITY_NOT_LINKED' })
            : json(201, MEMBER)

        await expect(authApi.me()).rejects.toMatchObject({ code: 'IDENTITY_NOT_LINKED' })
        expect(session.isSignedIn()).toBe(true)
        cognitoMember.set(await authApi.register({ name: 'Member' }))

        expect(cognitoMember.get()).toEqual(MEMBER)
        expect(apiCalls.map((call) => call.path)).toEqual(['/api/user/auth/me', '/api/user/auth/registration'])
        expect(apiCalls.every((call) => call.token === 1)).toBe(true)
    })

    it('refreshes once for concurrent requests about to expire, then calls the API with the new token', async () => {
        await signIn()
        await api.get('/api/user/orders')
        expireSoon()
        cognito.hold()

        const requests = [api.get('/api/user/orders'), api.get('/api/user/cart')]
        cognito.open()
        await Promise.all(requests)

        expect(cognito.tokenRequests('refresh_token')).toHaveLength(1)
        expect(apiCalls.map((call) => call.token)).toEqual([1, 2, 2])
    })

    it('ends the session when the refresh answer is lost: no API call with the old token, no second refresh', async () => {
        await signIn()
        expireSoon()
        cognito.refreshAnswer = 'lost'

        await expect(api.get('/api/user/orders')).rejects.toMatchObject({ code: 'SESSION_EXPIRED' })
        await api.get('/api/public/products')

        expect(session.isSignedIn()).toBe(false)
        expect(cognito.tokenRequests('refresh_token')).toHaveLength(1)
        expect(apiCalls).toEqual([{ path: '/api/public/products', token: null }])
    })

    it('brings back neither the session nor the member when an API answer arrives after sign-out', async () => {
        await signIn()
        let release: () => void = () => undefined
        answer = () => new Promise<Response>((resolve) => {
            release = () => resolve(json(200, MEMBER))
        })
        const late = authApi.me()
        await vi.waitFor(() => expect(apiCalls).toHaveLength(1))

        await session.signOut()
        release()
        cognitoMember.set(await late)

        expect(session.isSignedIn()).toBe(false)
        expect(cognitoMember.get()).toBeNull()
        expect(await session.accessToken()).toBeNull()
        // A later sign-in in the same page starts without the old member.
        await signIn()
        expect(cognitoMember.get()).toBeNull()
    })

    it('resets the password from the account page and comes back signed in with new tokens', async () => {
        await signIn()
        await api.get('/api/user/orders')

        await session.resetPassword({ returnTo: '/mypage' })
        const reset = lastNavigation()
        expect(reset.pathname).toBe('/forgotPassword')
        expect(session.isSignedIn()).toBe(false)
        expect(cognito.requests.filter((request) => request.path === '/oauth2/revoke').map((request) => request.params.get('token')))
            .toEqual(['refresh-1'])

        expect(await completeFrom(reset)).toEqual({ returnTo: '/mypage', flow: 'forgotPassword' })
        await api.get('/api/user/orders')

        expect(apiCalls.map((call) => call.token)).toEqual([1, 2])
    })

    it('keeps a later sign-in in the same page when a 401 for the earlier one arrives late (#192)', async () => {
        await signIn()
        let release: () => void = () => undefined
        answer = () => new Promise<Response>((resolve) => {
            release = () => resolve(json(401, { code: 'UNAUTHORIZED' }))
        })
        const late = api.get('/api/user/orders').catch((error: unknown) => error)
        await vi.waitFor(() => expect(apiCalls).toHaveLength(1))
        await session.signOut()
        answer = () => json(200, [])
        await signIn()

        release()
        expect(await late).toMatchObject({ status: 401 })

        expect(session.isSignedIn()).toBe(true)
        await api.get('/api/user/orders')
        expect(apiCalls.map((call) => call.token)).toEqual([1, 2])
    })

    it('still ends the sign-in when the API refuses a token of it that a refresh has replaced', async () => {
        await signIn()
        let release: () => void = () => undefined
        answer = () => new Promise<Response>((resolve) => {
            release = () => resolve(json(401, { code: 'UNAUTHORIZED' }))
        })
        const refused = api.get('/api/user/orders').catch((error: unknown) => error)
        await vi.waitFor(() => expect(apiCalls).toHaveLength(1))
        answer = () => json(200, [])
        expireSoon()
        await api.get('/api/user/cart')

        release()
        expect(await refused).toMatchObject({ status: 401 })

        expect(session.isSignedIn()).toBe(false)
        expect(apiCalls.map((call) => call.token)).toEqual([1, 2])
    })
})
