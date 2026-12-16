import { afterAll, afterEach, describe, expect, it, vi } from 'vitest'

// With VITE_AUTH_COGNITO_ENABLED off, the Admin app keeps the legacy sign-in exactly as before:
// the real cognitoAuth module is loaded, not a stand-in.
const entries = new Map<string, string>()
const storage = {
    getItem: (key: string) => entries.get(key) ?? null,
    setItem: (key: string, value: string) => void entries.set(key, value),
    removeItem: (key: string) => void entries.delete(key),
    clear: () => entries.clear(),
}
const location = { origin: 'https://admin.test', href: '/' }
vi.stubEnv('VITE_AUTH_COGNITO_ENABLED', 'false')
vi.stubGlobal('window', { location, sessionStorage: storage })
vi.stubGlobal('localStorage', storage)

const { cognitoSession } = await import('@/lib/cognitoAuth')
const { authStore } = await import('@/lib/authStore')
const { api } = await import('@/lib/api')

const LEGACY_USER = { id: 7, email: 'legacy@example.test', name: 'Legacy', role: 'ADMIN' }

function stubApi(status: number): string[] {
    const authorizations: string[] = []
    vi.stubGlobal('fetch', (_url: string, init: RequestInit) => {
        authorizations.push((init.headers as Record<string, string>).Authorization ?? '')
        return Promise.resolve(new Response(JSON.stringify(status === 200 ? [] : { code: 'UNAUTHORIZED' }), {
            status,
            headers: { 'Content-Type': 'application/json' },
        }))
    })
    return authorizations
}

describe('Admin with Cognito sign-in off', () => {
    afterEach(() => {
        entries.clear()
        location.href = '/'
    })

    afterAll(() => {
        vi.unstubAllGlobals()
        vi.unstubAllEnvs()
    })

    it('has no Cognito session', () => {
        expect(cognitoSession).toBeNull()
    })

    it('signs in with the legacy token and member kept in localStorage', async () => {
        authStore.save('legacy-token', LEGACY_USER)
        const authorizations = stubApi(200)

        await api.get('/api/admin/orders')

        expect(authorizations).toEqual(['Bearer legacy-token'])
        expect(authStore.getUser()).toEqual(LEGACY_USER)
        expect(authStore.isLoggedIn()).toBe(true)
        expect(entries.get('admin_access_token')).toBe('legacy-token')
        expect(entries.has('admin_user')).toBe(true)
    })

    it('clears the legacy sign-in and goes to the sign-in page when the API refuses the token', async () => {
        authStore.save('legacy-token', LEGACY_USER)
        stubApi(401)

        await expect(api.get('/api/admin/orders')).rejects.toMatchObject({ status: 401 })

        expect(authStore.getToken()).toBeNull()
        expect(authStore.getUser()).toBeNull()
        expect(location.href).toBe('/login')
    })
})
