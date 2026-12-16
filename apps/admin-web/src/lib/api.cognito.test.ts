import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// A Cognito session stand-in: the session itself is tested in @ec/auth.
const session = vi.hoisted(() => ({
    signedIn: true,
    token: 'cognito-access-token' as string | null,
    isSignedIn: () => session.signedIn,
    accessToken: vi.fn(async () => session.token),
    expire: vi.fn(),
}))

vi.mock('@/lib/cognitoAuth', () => ({
    cognitoSession: session,
    cognitoMember: { get: () => null, set: () => undefined },
}))

const { api, ApiError } = await import('@/lib/api')

type Call = { url: string; init: RequestInit }

function stubApi(status: number, body: unknown): Call[] {
    const calls: Call[] = []
    vi.stubGlobal('fetch', (url: string, init: RequestInit) => {
        calls.push({ url, init })
        return Promise.resolve(new Response(JSON.stringify(body), {
            status,
            headers: { 'Content-Type': 'application/json' },
        }))
    })
    return calls
}

function stubStorage() {
    const entries = new Map<string, string>([['admin_access_token', 'legacy-token']])
    const storage = {
        getItem: (key: string) => entries.get(key) ?? null,
        setItem: vi.fn((key: string, value: string) => void entries.set(key, value)),
        removeItem: (key: string) => void entries.delete(key),
        clear: () => entries.clear(),
    }
    vi.stubGlobal('localStorage', storage)
    vi.stubGlobal('sessionStorage', storage)
    return storage
}

describe('API requests with a Cognito session', () => {
    let storage: ReturnType<typeof stubStorage>

    beforeEach(() => {
        session.signedIn = true
        session.token = 'cognito-access-token'
        session.accessToken.mockClear()
        session.expire.mockClear()
        storage = stubStorage()
    })

    afterEach(() => {
        vi.unstubAllGlobals()
    })

    it('sends the Cognito access token, not the legacy one, and stores nothing', async () => {
        const calls = stubApi(200, { id: 1 })

        await api.get('/api/admin/orders')

        expect((calls[0].init.headers as Record<string, string>).Authorization).toBe('Bearer cognito-access-token')
        expect(storage.setItem).not.toHaveBeenCalled()
    })

    it('ends the session when the API refuses the token, and does not retry', async () => {
        const calls = stubApi(401, { code: 'UNAUTHORIZED' })

        await expect(api.get('/api/admin/orders')).rejects.toBeInstanceOf(ApiError)

        expect(session.expire).toHaveBeenCalledOnce()
        expect(calls).toHaveLength(1)
    })

    it('leaves an unlinked identity to the sign-in callback, which refuses it', async () => {
        stubApi(401, { code: 'IDENTITY_NOT_LINKED' })

        await expect(api.get('/api/user/auth/me')).rejects.toMatchObject({ code: 'IDENTITY_NOT_LINKED' })

        expect(session.expire).not.toHaveBeenCalled()
    })

    it('does not call the API once the refresh has failed', async () => {
        session.token = null
        const calls = stubApi(200, {})

        await expect(api.get('/api/admin/orders')).rejects.toMatchObject({ status: 401, code: 'SESSION_EXPIRED' })

        expect(calls).toHaveLength(0)
    })

    it('never sends a legacy token left in the browser while Cognito sign-in is on', async () => {
        session.signedIn = false
        const calls = stubApi(200, {})

        await api.get('/api/admin/orders')

        expect((calls[0].init.headers as Record<string, string>).Authorization).toBeUndefined()
        expect(session.accessToken).not.toHaveBeenCalled()
    })
})
