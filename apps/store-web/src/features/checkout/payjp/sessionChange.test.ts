import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { accessTokenNumber, FakeCognito, TEST_CONFIG } from '@ec/auth/testing'

// The payment page's status checks and confirm on the real API client, the real Cognito
// session (@ec/auth, with a stand-in token endpoint) and the legacy sign-in; only fetch is
// a stand-in, holding answers until the test lets them through (#192).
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

const { cognitoMember, cognitoSession } = await import('@/lib/cognitoAuth')
const { authStore } = await import('@/lib/authStore')
const { CheckoutAPI } = await import('@/features/checkout/api')
const { signInPath, viewFrom } = await import('@/features/checkout/payjp/flow')
const { openPaymentOrderId, rememberOpenPayment } = await import('@/features/checkout/payjp/openPayment')
const { actFor, checkWhileProcessing, confirmAndCheck, recordPaymentView } = await import('@/features/checkout/payjp/paymentAnswer')
type PaymentView = import('@/features/checkout/payjp/flow').PaymentView
type AuthSession = import('@/lib/authStore').AuthSession
type AuthUser = import('@/lib/authStore').AuthUser
const session = cognitoSession!

const ALICE: AuthUser = { id: 7, email: 'alice@example.test', name: 'Alice', role: 'USER' }
const BOB: AuthUser = { id: 8, email: 'bob@example.test', name: 'Bob', role: 'USER' }
const ALICE_ORDER = 501
const BOB_ORDER = 900
const STATUS = `/api/user/checkout/${ALICE_ORDER}/payment-status`

type Deferred<T> = { promise: Promise<T>; resolve: (value: T) => void; reject: (cause: unknown) => void }

function deferred<T>(): Deferred<T> {
    let resolve!: (value: T) => void
    let reject!: (cause: unknown) => void
    const promise = new Promise<T>((done, fail) => {
        resolve = done
        reject = fail
    })
    return { promise, resolve, reject }
}

function json(status: number, body: unknown): Response {
    return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const PROCESSING = { outcome: 'PENDING_CONFIRMATION', order: { id: ALICE_ORDER } }

/** What the widget's confirm resolves with, when it returns at all. */
type Confirmed = { error?: { type: string } } | undefined

/** Which sign-in a request was sent with: the legacy token, or the number of the Cognito token. */
type ApiCall = { path: string; token: string | null }

let cognito: FakeCognito
let apiCalls: ApiCall[]
let answer: (path: string) => Response | Promise<Response>

async function cognitoSignIn(returnTo?: string) {
    await session.signIn({ returnTo })
    const authorize = new URL(harness.navigations.at(-1) ?? '')
    cognito.nonce = authorize.searchParams.get('nonce') ?? ''
    return session.completeSignIn(`${TEST_CONFIG.redirectUri}?code=c&state=${authorize.searchParams.get('state')}`)
}

/** How a member signs in and out of this tab. */
type SignIn = { name: string; signIn(user: AuthUser): Promise<void>; signOut(): Promise<void>; tokenOf(user: AuthUser): string }

const LEGACY: SignIn = {
    name: 'the legacy sign-in',
    signIn: async (user) => authStore.save(`legacy-${user.id}`, user),
    signOut: async () => authStore.clear(),
    tokenOf: (user) => `legacy-${user.id}`,
}

// Cognito tokens are numbered by the stand-in in the order they are issued: Alice's
// sign-in gets the first, Bob's (after Alice signs out) the second.
const COGNITO: SignIn = {
    name: 'Cognito',
    async signIn(user) {
        await cognitoSignIn()
        cognitoMember.set(user)
    },
    signOut: () => session.signOut(),
    tokenOf: (user) => `cognito-${user === ALICE ? 1 : 2}`,
}

beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-12-20T00:00:00Z'))
    cognito = new FakeCognito()
    apiCalls = []
    answer = () => json(202, PROCESSING)
    vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.startsWith(TEST_CONFIG.managedLoginUrl)) return cognito.fetch(input, init)
        const authorization = (init?.headers as Record<string, string> | undefined)?.Authorization
        const bearer = authorization ? authorization.slice('Bearer '.length) : null
        const token = bearer === null ? null : bearer.startsWith('legacy-') ? bearer : `cognito-${accessTokenNumber(bearer)}`
        const path = new URL(url, 'https://api.test').pathname
        apiCalls.push({ path, token })
        return Promise.resolve(answer(path))
    })
    const local = new Map<string, string>()
    const tab = new Map<string, string>()
    vi.stubGlobal('localStorage', {
        getItem: (key: string) => local.get(key) ?? null,
        setItem: (key: string, value: string) => void local.set(key, value),
        removeItem: (key: string) => void local.delete(key),
    })
    vi.stubGlobal('sessionStorage', {
        getItem: (key: string) => tab.get(key) ?? null,
        setItem: (key: string, value: string) => void tab.set(key, value),
        removeItem: (key: string) => void tab.delete(key),
    })
    harness.navigations.length = 0
})

afterEach(async () => {
    await session.signOut()
    vi.unstubAllGlobals()
    vi.useRealTimers()
})

/** The page's status check: the real API path. */
const checkStatus = () => viewFrom(() => CheckoutAPI.paymentStatus(ALICE_ORDER))

/** The page's show(): records for the session that asked, then displays. */
function page() {
    const shown: PaymentView[] = []
    const notices: string[] = []
    return {
        shown,
        notices,
        show(view: PaymentView, asked: AuthSession | null) {
            if (recordPaymentView(ALICE_ORDER, view, asked)) shown.push(view)
        },
        notice: (key: string) => void notices.push(key),
    }
}

/** A sleep the test wakes: the checks wait in it between requests. */
function sleeper() {
    let wake: () => void = () => undefined
    const sleep = vi.fn(() => new Promise<void>((resolve) => {
        wake = resolve
    }))
    return { sleep, wake: () => wake() }
}

describe.each([LEGACY, COGNITO])('status checks while the payment is processing, with $name', (kind) => {
    it('stop before the next request when the member signs out', async () => {
        await kind.signIn(ALICE)
        const asked = authStore.session()
        const { sleep, wake } = sleeper()
        const view = page()

        const checks = checkWhileProcessing(checkStatus, asked, () => true, { attempts: 5, intervalMs: 1, sleep })
        await vi.waitFor(() => expect(sleep).toHaveBeenCalledTimes(1))
        await kind.signOut()
        wake()
        view.show(await checks, asked)

        expect(apiCalls).toEqual([{ path: STATUS, token: kind.tokenOf(ALICE) }])
        expect(view.shown).toEqual([])
    })

    it('send nothing with the next member\'s sign-in and leave their open payment as it is', async () => {
        await kind.signIn(ALICE)
        const asked = authStore.session()
        const { sleep, wake } = sleeper()
        const view = page()

        const checks = checkWhileProcessing(checkStatus, asked, () => true, { attempts: 5, intervalMs: 1, sleep })
        await vi.waitFor(() => expect(sleep).toHaveBeenCalledTimes(1))
        await kind.signOut()
        await kind.signIn(BOB)
        rememberOpenPayment(BOB_ORDER, BOB.id)
        wake()
        view.show(await checks, asked)

        expect(apiCalls).toEqual([{ path: STATUS, token: kind.tokenOf(ALICE) }])
        expect(view.shown).toEqual([])
        expect(openPaymentOrderId(BOB.id)).toBe(BOB_ORDER)
    })

    it('send nothing when the member changed while the first answer was out', async () => {
        await kind.signIn(ALICE)
        const asked = authStore.session()
        await kind.signOut()
        await kind.signIn(BOB)

        const checked = await checkWhileProcessing(checkStatus, asked, () => true, { attempts: 5, intervalMs: 1, sleep: async () => {} })

        expect(checked).toEqual({ kind: 'processing' })
        expect(apiCalls).toEqual([])
    })

    it('stop when the page goes away', async () => {
        await kind.signIn(ALICE)
        const asked = authStore.session()
        const { sleep, wake } = sleeper()
        let active = true

        const checks = checkWhileProcessing(checkStatus, asked, () => active, { attempts: 5, intervalMs: 1, sleep })
        await vi.waitFor(() => expect(sleep).toHaveBeenCalledTimes(1))
        active = false
        wake()
        await checks

        expect(apiCalls).toHaveLength(1)
    })

    it('go on to the limit for the member who stays signed in, and show the answer', async () => {
        await kind.signIn(ALICE)
        const asked = authStore.session()
        const view = page()

        view.show(await checkWhileProcessing(checkStatus, asked, () => true, { attempts: 3, intervalMs: 1, sleep: async () => {} }), asked)

        expect(apiCalls).toEqual(Array(3).fill({ path: STATUS, token: kind.tokenOf(ALICE) }))
        expect(view.shown).toEqual([{ kind: 'processing' }])
    })
})

describe('status checks with Cognito', () => {
    it('go on through a token refresh: it is the same sign-in', async () => {
        await COGNITO.signIn(ALICE)
        const asked = authStore.session()
        const { sleep, wake } = sleeper()

        const checks = checkWhileProcessing(checkStatus, asked, () => true, { attempts: 2, intervalMs: 1, sleep })
        await vi.waitFor(() => expect(sleep).toHaveBeenCalledTimes(1))
        // The access token is about to expire: the next request refreshes it first.
        vi.setSystemTime(new Date('2026-12-20T00:59:30Z'))
        wake()
        await checks

        expect(apiCalls).toEqual([{ path: STATUS, token: 'cognito-1' }, { path: STATUS, token: 'cognito-2' }])
        expect(cognito.tokenRequests('refresh_token')).toHaveLength(1)
    })
})

describe.each([LEGACY, COGNITO])('a confirm that returns after the member changed, with $name', (kind) => {
    async function confirmOutlived(settle: (confirm: Deferred<Confirmed>) => void, next?: AuthUser) {
        await kind.signIn(ALICE)
        const asked = authStore.session()
        const confirm = deferred<Confirmed>()
        const view = page()
        const paying = confirmAndCheck(asked, { confirm: () => confirm.promise, checkStatus, show: view.show, notice: view.notice })
        await kind.signOut()
        if (next) await kind.signIn(next)
        settle(confirm)
        await paying
        return view
    }

    it.each<[string, (confirm: Deferred<Confirmed>) => void, AuthUser | undefined]>([
        ['fails in transit, the next member signed in', (confirm) => confirm.reject(new TypeError('offline')), BOB],
        ['fails in transit, nobody signed in', (confirm) => confirm.reject(new TypeError('offline')), undefined],
        ['returns an error of PAY.JP\'s', (confirm) => confirm.resolve({ error: { type: 'api_error' } }), BOB],
        ['returns a refused card', (confirm) => confirm.resolve({ error: { type: 'payment_error' } }), BOB],
        ['returns without an error', (confirm) => confirm.resolve(undefined), BOB],
    ])('asks the server nothing and shows nothing when it %s', async (_, settle, next) => {
        const view = await confirmOutlived(settle, next)

        expect(apiCalls).toEqual([])
        expect(view.shown).toEqual([])
        expect(view.notices).toEqual([])
    })
})

describe.each([LEGACY, COGNITO])('a confirm for the member who is still signed in, with $name', (kind) => {
    async function confirmed(outcome: () => Promise<Confirmed>) {
        await kind.signIn(ALICE)
        const asked = authStore.session()
        const view = page()
        await confirmAndCheck(asked, { confirm: outcome, checkStatus, show: view.show, notice: view.notice })
        return view
    }

    it('that failed in transit asks the server once, with their sign-in, and shows the answer', async () => {
        const view = await confirmed(() => Promise.reject(new TypeError('offline')))

        expect(apiCalls).toEqual([{ path: STATUS, token: kind.tokenOf(ALICE) }])
        expect(view.shown).toEqual([{ kind: 'processing' }])
    })

    it('that returns a refused card offers another card and asks the server nothing', async () => {
        const view = await confirmed(async () => ({ error: { type: 'payment_error' } }))

        expect(view.notices).toEqual(['store.payjp.cardDeclined'])
        expect(apiCalls).toEqual([])
    })

    it('that returns a form error leaves it to the form', async () => {
        const view = await confirmed(async () => ({ error: { type: 'validation_error' } }))

        expect(view.notices).toEqual([])
        expect(apiCalls).toEqual([])
        expect(view.shown).toEqual([])
    })
})

describe.each([LEGACY, COGNITO])('a click on a payment opened for a member who has since signed out, with $name', (kind) => {
    const RESUME = `/api/user/checkout/${ALICE_ORDER}/resume`
    const CANCEL = `/api/user/checkout/${ALICE_ORDER}/cancel`

    /** The page's four clicks, wired as the page wires them: each acts for the session the payment was opened for. */
    function page4(opened: AuthSession | null) {
        const view = page()
        const confirm = vi.fn(async (): Promise<Confirmed> => undefined)
        const ended = vi.fn()
        const clicks = {
            pay: () => actFor(opened, (session) => confirmAndCheck(session, { confirm, checkStatus, show: view.show, notice: view.notice }), ended),
            payAgain: () => actFor(opened, async (session) => view.show(await viewFrom(() => CheckoutAPI.resume(ALICE_ORDER)), session), ended),
            recheck: () => actFor(opened, async (session) => view.show(await checkStatus(), session), ended),
            cancel: () => actFor(opened, async (session) => {
                const next = await viewFrom(() => CheckoutAPI.cancel(ALICE_ORDER))
                if (authStore.isCurrent(session)) view.show(next, session)
            }, ended),
        }
        return { view, confirm, ended, clicks }
    }

    type Click = keyof ReturnType<typeof page4>['clicks']
    const CLICKS: Click[] = ['pay', 'payAgain', 'recheck', 'cancel']

    it.each(CLICKS)('%s after a sign-out in another tab confirms nothing, sends nothing and ends the page', async (click) => {
        await kind.signIn(ALICE)
        const opened = authStore.session()
        const tab = page4(opened)
        await kind.signOut()

        await tab.clicks[click]()

        expect(tab.confirm).not.toHaveBeenCalled()
        expect(apiCalls).toEqual([])
        expect(tab.ended).toHaveBeenCalledTimes(1)
        expect(tab.view.shown).toEqual([])
    })

    it.each(CLICKS)('%s after the next member signed in confirms nothing, sends nothing for either member and leaves their checkout', async (click) => {
        await kind.signIn(ALICE)
        const opened = authStore.session()
        const tab = page4(opened)
        await kind.signOut()
        await kind.signIn(BOB)
        rememberOpenPayment(BOB_ORDER, BOB.id)

        await tab.clicks[click]()

        expect(tab.confirm).not.toHaveBeenCalled()
        expect(apiCalls).toEqual([])
        expect(tab.ended).toHaveBeenCalledTimes(1)
        expect(tab.view.shown).toEqual([])
        expect(openPaymentOrderId(BOB.id)).toBe(BOB_ORDER)
    })

    it.each<[Click, string[], number]>([
        ['pay', [STATUS], 1],
        ['payAgain', [RESUME], 0],
        ['recheck', [STATUS], 0],
        ['cancel', [CANCEL], 0],
    ])('%s for the member who opened it goes to the server with their sign-in', async (click, paths, confirms) => {
        await kind.signIn(ALICE)
        const tab = page4(authStore.session())

        await tab.clicks[click]()

        expect(tab.confirm).toHaveBeenCalledTimes(confirms)
        expect(apiCalls).toEqual(paths.map((path) => ({ path, token: kind.tokenOf(ALICE) })))
        expect(tab.ended).not.toHaveBeenCalled()
    })

    it.each<[Click, string]>([
        ['pay', STATUS],
        ['payAgain', RESUME],
        ['recheck', STATUS],
        ['cancel', CANCEL],
    ])('%s answered after the next member signed in shows nothing and ends the page', async (click, path) => {
        await kind.signIn(ALICE)
        const tab = page4(authStore.session())
        const held = deferred<Response>()
        answer = () => held.promise

        const clicked = tab.clicks[click]()
        await vi.waitFor(() => expect(apiCalls).toHaveLength(1))
        await kind.signOut()
        await kind.signIn(BOB)
        rememberOpenPayment(BOB_ORDER, BOB.id)
        expect(tab.ended).not.toHaveBeenCalled()
        held.resolve(json(202, PROCESSING))
        await clicked

        expect(apiCalls).toEqual([{ path, token: kind.tokenOf(ALICE) }])
        expect(tab.view.shown).toEqual([])
        expect(tab.view.notices).toEqual([])
        expect(tab.ended).toHaveBeenCalledTimes(1)
        expect(openPaymentOrderId(BOB.id)).toBe(BOB_ORDER)
    })

    it('a confirm that returns after the next member signed in ends the page', async () => {
        await kind.signIn(ALICE)
        const opened = authStore.session()
        const view = page()
        const confirm = deferred<Confirmed>()
        const ended = vi.fn()

        const paying = actFor(opened, (session) => confirmAndCheck(session, {
            confirm: () => confirm.promise, checkStatus, show: view.show, notice: view.notice,
        }), ended)
        await kind.signOut()
        await kind.signIn(BOB)
        confirm.resolve({ error: { type: 'payment_error' } })
        await paying

        expect(apiCalls).toEqual([])
        expect(view.notices).toEqual([])
        expect(ended).toHaveBeenCalledTimes(1)
    })

    it('a confirm handed a session that ended before the click is never made', async () => {
        await kind.signIn(ALICE)
        const opened = authStore.session()
        await kind.signOut()
        await kind.signIn(BOB)
        const view = page()
        const confirm = vi.fn(async (): Promise<Confirmed> => undefined)

        await confirmAndCheck(opened, { confirm, checkStatus, show: view.show, notice: view.notice })

        expect(confirm).not.toHaveBeenCalled()
        expect(apiCalls).toEqual([])
    })
})

describe.each([LEGACY, COGNITO])('the first look of the payment page, with $name', (kind) => {
    const RESUME = `/api/user/checkout/${ALICE_ORDER}/resume`

    /** Wired as the page wires it: the first answer, then the checks while it is processing. */
    function firstLook() {
        const view = page()
        const ended = vi.fn()
        const { sleep, wake } = sleeper()
        const looked = actFor(authStore.session(), async (asked) => {
            const first = await viewFrom(() => CheckoutAPI.resume(ALICE_ORDER))
            view.show(first.kind === 'processing'
                ? await checkWhileProcessing(checkStatus, asked, () => true, { attempts: 2, intervalMs: 1, sleep })
                : first, asked)
        }, ended)
        return { view, ended, sleep, wake, looked }
    }

    it.each<[string, AuthUser | undefined]>([
        ['the next member signed in', BOB],
        ['nobody signed in', undefined],
    ])('ends the page instead of loading for ever when the member changed between two checks, %s', async (_, next) => {
        await kind.signIn(ALICE)
        const look = firstLook()
        await vi.waitFor(() => expect(look.sleep).toHaveBeenCalledTimes(1))
        await kind.signOut()
        if (next) await kind.signIn(next)
        look.wake()
        await look.looked

        expect(apiCalls).toEqual([RESUME, STATUS].map((path) => ({ path, token: kind.tokenOf(ALICE) })))
        expect(look.view.shown).toEqual([])
        expect(look.ended).toHaveBeenCalledTimes(1)
    })

    it('ends the page when the member changed while the first answer was out', async () => {
        await kind.signIn(ALICE)
        const held = deferred<Response>()
        answer = () => held.promise
        const look = firstLook()
        await vi.waitFor(() => expect(apiCalls).toHaveLength(1))
        await kind.signOut()
        await kind.signIn(BOB)
        held.resolve(json(200, { outcome: 'PAID', order: { id: ALICE_ORDER } }))
        await look.looked

        expect(look.view.shown).toEqual([])
        expect(look.ended).toHaveBeenCalledTimes(1)
    })

    it('shows the answer and goes on for the member who stays signed in', async () => {
        await kind.signIn(ALICE)
        const look = firstLook()
        await vi.waitFor(() => expect(look.sleep).toHaveBeenCalledTimes(1))
        look.wake()
        await look.looked

        expect(apiCalls).toEqual([RESUME, STATUS, STATUS].map((path) => ({ path, token: kind.tokenOf(ALICE) })))
        expect(look.view.shown).toEqual([{ kind: 'processing' }])
        expect(look.ended).not.toHaveBeenCalled()
    })
})

describe('signing in again after the full-page return from 3-D Secure (#169)', () => {
    /** The page's sign-in button, the managed login and the callback, for the member who signs in. */
    async function signInAgain(user: AuthUser) {
        const asked = new URL(signInPath(ALICE_ORDER, true), 'https://store.test').searchParams.get('returnTo')
        const { returnTo } = await cognitoSignIn(asked ?? undefined)
        cognitoMember.set(user)
        return returnTo
    }

    /** The return page's first look, wired as the page wires it. */
    async function firstLook() {
        const view = page()
        await actFor(authStore.session(), async (asked) => view.show(await checkStatus(), asked), () => undefined)
        return view.shown
    }

    beforeEach(() => {
        // The payment was opened before the browser left. The page loaded anew: this tab's
        // storage is still there, the Cognito tokens in memory are not.
        rememberOpenPayment(ALICE_ORDER, ALICE.id)
        expect(authStore.isLoggedIn()).toBe(false)
    })

    it('comes back to the same order and asks for its status, without another checkout', async () => {
        expect(await signInAgain(ALICE)).toBe(`/checkout/payment/${ALICE_ORDER}/return`)
        // The managed login is told nothing about the order. Its random values can hold 501 by chance.
        const login = new URL(harness.navigations.at(-1) ?? '')
        for (const [name, shape] of [['nonce', /^[0-9a-f]{64}$/], ['state', /^[0-9a-f]{32}$/], ['code_challenge', /^[\w-]{43}$/]] as const) {
            expect(login.searchParams.get(name)).toMatch(shape)
            login.searchParams.delete(name)
        }
        expect(login.href).not.toMatch(/checkout|501/)

        expect(await firstLook()).toEqual([{ kind: 'processing' }])
        expect(apiCalls).toEqual([{ path: STATUS, token: 'cognito-1' }])
        expect(openPaymentOrderId(ALICE.id)).toBe(ALICE_ORDER)
    })

    it('shows another member who signs in there nothing of the order', async () => {
        answer = () => json(404, { code: 'ORDER_NOT_FOUND' })
        await signInAgain(BOB)

        expect(await firstLook()).toEqual([{ kind: 'notFound' }])
        expect(apiCalls).toEqual([{ path: STATUS, token: 'cognito-1' }])
        expect(openPaymentOrderId(BOB.id)).toBeNull()
    })
})
