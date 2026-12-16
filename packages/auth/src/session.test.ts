import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createCognitoSession, MIN_REMAINING_SECONDS, type SessionEvent } from './session'
import { accessTokenNumber, FakeCognito, MemoryStorage, TEST_CONFIG } from './testing'

const START = new Date('2026-12-09T00:00:00Z')

describe('Cognito session', () => {
    let cognito: FakeCognito
    let stateStorage: MemoryStorage
    let navigate: ReturnType<typeof vi.fn<(url: string) => void>>
    let events: SessionEvent[]

    beforeEach(() => {
        vi.useFakeTimers({ toFake: ['Date'] })
        vi.setSystemTime(START)
        cognito = new FakeCognito()
        vi.stubGlobal('fetch', cognito.fetch)
        stateStorage = new MemoryStorage()
        navigate = vi.fn<(url: string) => void>()
        events = []
    })

    afterEach(() => {
        vi.unstubAllGlobals()
        vi.useRealTimers()
    })

    function newSession(revokeTimeoutMs?: number) {
        const session = createCognitoSession(TEST_CONFIG, { stateStorage, navigate, revokeTimeoutMs })
        session.subscribe((event) => events.push(event))
        return session
    }

    function lastNavigation(): URL {
        const url = navigate.mock.lastCall?.[0]
        if (!url) throw new Error('no navigation')
        return new URL(url)
    }

    async function startSignIn(session = newSession(), options = {}) {
        await session.signIn(options)
        const authorize = lastNavigation()
        cognito.nonce = authorize.searchParams.get('nonce') ?? ''
        return { session, authorize, callback: `${TEST_CONFIG.redirectUri}?code=code-1&state=${authorize.searchParams.get('state')}` }
    }

    async function signedIn(revokeTimeoutMs?: number) {
        const { session, callback } = await startSignIn(newSession(revokeTimeoutMs))
        await session.completeSignIn(callback)
        return session
    }

    function expireSoon() {
        vi.setSystemTime(START.getTime() + (3600 - MIN_REMAINING_SECONDS + 1) * 1000)
    }

    describe('sign-in', () => {
        it('sends the authorization code request with PKCE (S256), state, nonce and the language', async () => {
            const { authorize } = await startSignIn(undefined, { lang: 'ko' })

            expect(authorize.origin).toBe(TEST_CONFIG.managedLoginUrl)
            expect(authorize.pathname).toBe('/oauth2/authorize')
            const params = authorize.searchParams
            expect(params.get('response_type')).toBe('code')
            expect(params.get('client_id')).toBe(TEST_CONFIG.clientId)
            expect(params.get('redirect_uri')).toBe(TEST_CONFIG.redirectUri)
            expect(params.get('scope')).toBe('openid email')
            expect(params.get('code_challenge_method')).toBe('S256')
            expect(params.get('code_challenge')).toMatch(/^[A-Za-z0-9_-]{43}$/)
            expect(params.get('state')).toMatch(/^[0-9a-f]{32}$/)
            expect(params.get('nonce')).toMatch(/^[0-9a-f]{64}$/)
            expect(params.get('lang')).toBe('ko')
        })

        it('keeps only the redirect state, in session storage, and no token', async () => {
            const { authorize } = await startSignIn()

            expect(stateStorage.keys()).toEqual([`oidc.${authorize.searchParams.get('state')}`])
            const stored = JSON.parse(stateStorage.values()[0])
            expect(stored.code_verifier).toMatch(/^[A-Za-z0-9_-]{43,128}$/)
            expect(stored.nonce).toBe(authorize.searchParams.get('nonce'))
            expect(JSON.stringify(stored)).not.toMatch(/access_token|refresh_token|id_token/)
        })

        it('starts sign-up and password reset on their managed login pages with the same parameters', async () => {
            const session = newSession()
            const signIn = (await startSignIn(session)).authorize
            await session.signIn({ screen: 'signUp' })
            const signUp = lastNavigation()
            await session.signIn({ screen: 'forgotPassword' })
            const reset = lastNavigation()

            expect(signUp.pathname).toBe('/signup')
            expect(reset.pathname).toBe('/forgotPassword')
            for (const url of [signUp, reset]) {
                expect([...url.searchParams.keys()].sort()).toEqual([...signIn.searchParams.keys()].sort())
                expect(url.searchParams.get('client_id')).toBe(TEST_CONFIG.clientId)
                expect(url.searchParams.get('code_challenge_method')).toBe('S256')
            }
            expect(stateStorage.length).toBe(1)
        })

        it('ignores a language that is not a plain language code', async () => {
            const { authorize } = await startSignIn(undefined, { lang: 'ja&prompt=none' })
            expect(authorize.searchParams.has('lang')).toBe(false)
            expect(authorize.searchParams.has('prompt')).toBe(false)
        })
    })

    describe('callback', () => {
        it('exchanges the code with the verifier, keeps the tokens in memory and removes the state', async () => {
            const { session, callback } = await startSignIn(undefined, { returnTo: '/orders/7?tab=items' })
            const verifier = JSON.parse(stateStorage.values()[0]).code_verifier

            const state = await session.completeSignIn(callback)

            const [exchange] = cognito.tokenRequests('authorization_code')
            expect(exchange.params.get('code')).toBe('code-1')
            expect(exchange.params.get('code_verifier')).toBe(verifier)
            expect(exchange.params.get('client_id')).toBe(TEST_CONFIG.clientId)
            expect(exchange.params.get('redirect_uri')).toBe(TEST_CONFIG.redirectUri)
            expect(exchange.params.has('client_secret')).toBe(false)
            expect(state).toEqual({ returnTo: '/orders/7?tab=items', flow: 'signIn' })
            expect(stateStorage.length).toBe(0)
            expect(session.isSignedIn()).toBe(true)
            expect(accessTokenNumber(await session.accessToken())).toBe(1)
            expect(events).toEqual(['signedIn'])
        })

        it('returns to this site only', async () => {
            for (const returnTo of ['//evil.example/x', 'https://evil.example/', '/\\evil.example', '/auth/callback']) {
                const { session, callback } = await startSignIn(undefined, { returnTo })
                expect((await session.completeSignIn(callback)).returnTo).toBe('/')
            }
        })

        it('reports the flow it started with', async () => {
            const session = newSession()
            await session.signIn({ screen: 'forgotPassword' })
            const authorize = lastNavigation()
            cognito.nonce = authorize.searchParams.get('nonce') ?? ''

            const state = await session.completeSignIn(`${TEST_CONFIG.redirectUri}?code=c&state=${authorize.searchParams.get('state')}`)

            expect(state.flow).toBe('forgotPassword')
        })

        it('exchanges the code once when the callback runs twice (React StrictMode)', async () => {
            const { session, callback } = await startSignIn()

            const [first, second] = await Promise.all([session.completeSignIn(callback), session.completeSignIn(callback)])

            expect(second).toEqual(first)
            expect(cognito.tokenRequests('authorization_code')).toHaveLength(1)
        })

        it('removes the state when the managed login answers with an error', async () => {
            const { session, authorize } = await startSignIn()

            await expect(session.completeSignIn(
                `${TEST_CONFIG.redirectUri}?error=access_denied&state=${authorize.searchParams.get('state')}`,
            )).rejects.toThrow()

            expect(stateStorage.length).toBe(0)
            expect(session.isSignedIn()).toBe(false)
            expect(cognito.requests).toHaveLength(0)
        })

        it('refuses a callback whose state it did not start, and removes what it kept', async () => {
            const { session } = await startSignIn()

            await expect(session.completeSignIn(`${TEST_CONFIG.redirectUri}?code=code-1&state=forged`)).rejects.toThrow()

            expect(stateStorage.length).toBe(0)
            expect(session.isSignedIn()).toBe(false)
            expect(cognito.requests).toHaveLength(0)
        })

        it('refuses an ID token for another sign-in (nonce)', async () => {
            const { session, callback } = await startSignIn()
            cognito.nonce = 'another-nonce'

            await expect(session.completeSignIn(callback)).rejects.toThrow()

            expect(session.isSignedIn()).toBe(false)
            expect(stateStorage.length).toBe(0)
        })
    })

    describe('refresh', () => {
        it('uses the access token as it is while it has time left', async () => {
            const session = await signedIn()

            expect(accessTokenNumber(await session.accessToken())).toBe(1)
            expect(cognito.tokenRequests('refresh_token')).toHaveLength(0)
        })

        it('refreshes once for concurrent requests and keeps the rotated refresh token', async () => {
            const session = await signedIn()
            expireSoon()
            cognito.hold()

            const pending = [session.accessToken(), session.accessToken(), session.accessToken()]
            cognito.open()
            const results = await Promise.all(pending)

            expect(results.map(accessTokenNumber)).toEqual([2, 2, 2])
            const refreshes = cognito.tokenRequests('refresh_token')
            expect(refreshes).toHaveLength(1)
            expect(refreshes[0].params.get('refresh_token')).toBe('refresh-1')
            expect(refreshes[0].params.get('client_id')).toBe(TEST_CONFIG.clientId)

            vi.setSystemTime(START.getTime() + (2 * 3600 - MIN_REMAINING_SECONDS) * 1000)
            expect(accessTokenNumber(await session.accessToken())).toBe(3)
            expect(cognito.tokenRequests('refresh_token')[1].params.get('refresh_token')).toBe('refresh-2')
            expect(events).toEqual(['signedIn', 'refreshed', 'refreshed'])
        })

        it.each(['invalid_grant', 'lost'] as const)(
            'ends the session without a retry when the refresh is %s',
            async (answer) => {
                const session = await signedIn()
                expireSoon()
                cognito.refreshAnswer = answer

                const results = await Promise.all([session.accessToken(), session.accessToken()])

                expect(results).toEqual([null, null])
                expect(session.isSignedIn()).toBe(false)
                expect(events).toEqual(['signedIn', 'expired'])
                expect(await session.accessToken()).toBeNull()
                expect(cognito.tokenRequests('refresh_token')).toHaveLength(1)
            },
        )

        it('drops a refresh answer that arrives after the session ended', async () => {
            const session = await signedIn()
            expireSoon()
            cognito.hold()

            const pending = session.accessToken()
            session.expire()
            cognito.open()

            expect(await pending).toBeNull()
            expect(session.isSignedIn()).toBe(false)
            expect(events).toEqual(['signedIn', 'expired'])
        })
    })

    describe('sign-out', () => {
        it('revokes the refresh token, clears the tokens and ends the managed login session', async () => {
            const session = await signedIn()

            await session.signOut()

            const [revoke] = cognito.requests.filter((request) => request.path === '/oauth2/revoke')
            expect(revoke.params.get('token')).toBe('refresh-1')
            expect(revoke.params.get('client_id')).toBe(TEST_CONFIG.clientId)
            expect(session.isSignedIn()).toBe(false)
            expect(await session.accessToken()).toBeNull()
            const logout = lastNavigation()
            expect(`${logout.origin}${logout.pathname}`).toBe(`${TEST_CONFIG.managedLoginUrl}/logout`)
            expect(logout.searchParams.get('client_id')).toBe(TEST_CONFIG.clientId)
            expect(logout.searchParams.get('logout_uri')).toBe(TEST_CONFIG.logoutUri)
            expect(events).toEqual(['signedIn', 'signedOut'])
        })

        it.each(['error', 'hang'] as const)('still signs out when the revocation fails (%s)', async (answer) => {
            const session = await signedIn(50)
            cognito.revokeAnswer = answer

            await session.signOut()

            expect(session.isSignedIn()).toBe(false)
            expect(lastNavigation().pathname).toBe('/logout')
        })

        it('waits for a refresh in flight and revokes the newest refresh token', async () => {
            const session = await signedIn()
            expireSoon()
            cognito.hold()

            const pending = session.accessToken()
            const signOut = session.signOut()
            cognito.open()
            await Promise.all([pending, signOut])

            const revoke = cognito.requests.find((request) => request.path === '/oauth2/revoke')
            expect(revoke?.params.get('token')).toBe('refresh-2')
            expect(session.isSignedIn()).toBe(false)
        })

        it('removes a sign-in left half done', async () => {
            const session = newSession()
            await session.signIn()

            await session.signOut()

            expect(stateStorage.length).toBe(0)
        })
    })

    describe('password reset (account page)', () => {
        function revokedTokens() {
            return cognito.requests.filter((request) => request.path === '/oauth2/revoke').map((request) => request.params.get('token'))
        }

        it('ends this sign-in, revokes the refresh token and opens the reset page with PKCE and state', async () => {
            const session = await signedIn()

            await session.resetPassword({ returnTo: '/mypage', lang: 'ja' })

            expect(revokedTokens()).toEqual(['refresh-1'])
            expect(session.isSignedIn()).toBe(false)
            expect(await session.accessToken()).toBeNull()
            expect(events).toEqual(['signedIn', 'signedOut'])
            const reset = lastNavigation()
            expect(`${reset.origin}${reset.pathname}`).toBe(`${TEST_CONFIG.managedLoginUrl}/forgotPassword`)
            expect(reset.searchParams.get('client_id')).toBe(TEST_CONFIG.clientId)
            expect(reset.searchParams.get('redirect_uri')).toBe(TEST_CONFIG.redirectUri)
            expect(reset.searchParams.get('code_challenge_method')).toBe('S256')
            expect(reset.searchParams.get('code_challenge')).toBeTruthy()
            expect(reset.searchParams.get('state')).toBeTruthy()
            expect(reset.searchParams.get('lang')).toBe('ja')
            // Only the new redirect state is kept: no token, no earlier state.
            expect(stateStorage.length).toBe(1)
        })

        it('comes back as a new sign-in that reports the reset and the page to return to', async () => {
            const session = await signedIn()
            await session.resetPassword({ returnTo: '/mypage' })
            const reset = lastNavigation()
            cognito.nonce = reset.searchParams.get('nonce') ?? ''

            const state = await session.completeSignIn(`${TEST_CONFIG.redirectUri}?code=code-2&state=${reset.searchParams.get('state')}`)

            expect(state).toEqual({ returnTo: '/mypage', flow: 'forgotPassword' })
            expect(session.isSignedIn()).toBe(true)
            expect(events).toEqual(['signedIn', 'signedOut', 'signedIn'])
        })

        it('waits for a refresh in flight, revokes the newest refresh token and does not come back signed in', async () => {
            const session = await signedIn()
            expireSoon()
            cognito.hold()

            const pending = session.accessToken()
            const reset = session.resetPassword()
            cognito.open()
            await Promise.all([pending, reset])

            expect(revokedTokens()).toEqual(['refresh-2'])
            expect(session.isSignedIn()).toBe(false)
            expect(lastNavigation().pathname).toBe('/forgotPassword')
        })

        it.each(['error', 'hang'] as const)('still opens the reset page when the revocation fails (%s)', async (answer) => {
            const session = await signedIn(50)
            cognito.revokeAnswer = answer

            await session.resetPassword()

            expect(session.isSignedIn()).toBe(false)
            expect(lastNavigation().pathname).toBe('/forgotPassword')
        })

        it('stays signed in when the reset request cannot be prepared', async () => {
            const session = await signedIn()
            const navigations = navigate.mock.calls.length
            vi.spyOn(stateStorage, 'setItem').mockImplementation(() => {
                throw new Error('storage full')
            })

            await expect(session.resetPassword()).rejects.toThrow()

            expect(session.isSignedIn()).toBe(true)
            expect(revokedTokens()).toEqual([])
            expect(navigate.mock.calls.length).toBe(navigations)
        })
    })

    it('reads the scopes of the access token', async () => {
        cognito.scope = 'openid email aws.cognito.signin.user.admin'
        const session = await signedIn()

        expect(session.grantedScopes()).toEqual(['openid', 'email', 'aws.cognito.signin.user.admin'])
    })
})
