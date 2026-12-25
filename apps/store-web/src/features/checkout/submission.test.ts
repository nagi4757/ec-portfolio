import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { SessionEvent } from '@ec/auth'

// A Cognito session stand-in that only signs in and out; the real member (cognitoAuth) runs on it.
const cognito = vi.hoisted(() => ({
    signedIn: false,
    listeners: new Set<(event: SessionEvent) => void>(),
}))

vi.mock('@/lib/cognitoAuth', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/lib/cognitoAuth')>()
    const session = {
        isSignedIn: () => cognito.signedIn,
        subscribe(listener: (event: SessionEvent) => void) {
            cognito.listeners.add(listener)
            return () => void cognito.listeners.delete(listener)
        },
    }
    return { cognitoSession: null, cognitoMember: actual.createCognitoMember(session) }
})

import { peekIdempotencyKey, resolveIdempotencyKey } from '@/features/checkout/idempotency'
import {
    forgetCheckoutState,
    handedOffClientSecret,
    openPaymentOrderId,
    rememberOpenPayment,
} from '@/features/checkout/payjp/openPayment'
import { finishPaid, recordPaymentView } from '@/features/checkout/payjp/paymentAnswer'
import { submitCheckout, type SubmissionDeps } from '@/features/checkout/submission'
import { ApiError } from '@/lib/api'
import { authStore, type AuthUser } from '@/lib/authStore'
import { cartStore } from '@/lib/cartStore'
import { cognitoMember } from '@/lib/cognitoAuth'
import type { CheckoutOutcome, CheckoutRequest, CheckoutResponse } from '@/types/checkout'

const ALICE: AuthUser = { id: 7, email: 'alice@example.test', name: 'Alice', role: 'USER' }
const BOB: AuthUser = { id: 8, email: 'bob@example.test', name: 'Bob', role: 'USER' }
const ALICE_ORDER = 501
const BOB_ORDER = 900
const BOB_BADGE = 2
const ADDRESS = {
    recipientName: 'R', postalCode: '1000001', prefecture: 'Tokyo', city: 'Chiyoda',
    addressLine1: '1-1', addressLine2: null, phoneNumber: '0300000000',
}
const REQUEST: CheckoutRequest = { shippingAddress: ADDRESS, paymentMethodId: 'payjp' }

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

function answer(outcome: CheckoutOutcome, orderId = ALICE_ORDER): CheckoutResponse {
    return {
        outcome,
        order: { id: orderId, status: 'PAYMENT_PENDING', items: [], totalAmount: 1000, shippingAddress: ADDRESS, createdAt: null },
        payment: { provider: 'payjp', paymentFlowId: 'pfw_test', clientSecret: 'secret-of-alice' },
    }
}

function memoryStorage() {
    const entries = new Map<string, string>()
    return {
        getItem: (key: string) => entries.get(key) ?? null,
        setItem: (key: string, value: string) => void entries.set(key, value),
        removeItem: (key: string) => void entries.delete(key),
    }
}

/** How a member signs in and out in this tab: the legacy token, or Cognito in memory. */
type SignIn = { name: string; signIn(user: AuthUser, token: string): void; signOut(): void; refresh(): void }

const LEGACY: SignIn = {
    name: 'the legacy sign-in',
    signIn: (user, token) => authStore.save(token, user),
    signOut: () => authStore.clear(),
    refresh: () => undefined,
}

function emit(event: SessionEvent) {
    cognito.listeners.forEach((listener) => listener(event))
}

const COGNITO: SignIn = {
    name: 'Cognito',
    signIn(user) {
        cognito.signedIn = true
        emit('signedIn')
        cognitoMember.set(user)
    },
    signOut() {
        cognito.signedIn = false
        emit('signedOut')
    },
    refresh: () => emit('refreshed'),
}

/** The sign-out App.handleLogout runs: the checkout state first, then the sign-in. */
function signOut(kind: SignIn) {
    forgetCheckoutState()
    kind.signOut()
}

/** Bob's tab as he finds it: his own checkout key, his open payment and his badge. */
function bobTakesOver(kind: SignIn): string {
    kind.signIn(BOB, 'token-of-bob')
    const key = resolveIdempotencyKey({ paymentMethodId: 'payjp', shippingAddress: ADDRESS, cartSignature: '1x2' })
    rememberOpenPayment(BOB_ORDER, BOB.id)
    cartStore.setTotalQuantity(BOB_BADGE)
    return key
}

type Page = SubmissionDeps & {
    navigations: Array<{ to: string; replace: boolean }>
    errors: string[]
    pendings: boolean[]
    cart: Deferred<number>
}

function checkoutPage(answerOf: Promise<CheckoutResponse>): Page {
    const cart = deferred<number>()
    const page: Page = {
        submit: vi.fn(() => answerOf),
        cartQuantity: vi.fn(() => cart.promise),
        navigate: (to, options) => void page.navigations.push({ to, replace: options?.replace ?? false }),
        showError: (key) => void page.errors.push(key),
        showPendingConfirmation: (pending) => void page.pendings.push(pending),
        payjp: true,
        navigations: [],
        errors: [],
        pendings: [],
        cart,
    }
    return page
}

/** Nothing of Alice's late answer reached Bob's tab. */
function expectBobUntouched(page: Page, bobKey: string) {
    expect(page.navigations).toEqual([])
    expect(page.errors).toEqual([])
    expect(page.pendings).toEqual([])
    expect(handedOffClientSecret(ALICE_ORDER, BOB.id)).toBeNull()
    expect(handedOffClientSecret(ALICE_ORDER, ALICE.id)).toBeNull()
    expect(openPaymentOrderId(BOB.id)).toBe(BOB_ORDER)
    expect(peekIdempotencyKey()).toBe(bobKey)
    expect(cartStore.getTotalQuantity()).toBe(BOB_BADGE)
}

beforeEach(() => {
    vi.stubGlobal('localStorage', memoryStorage())
    vi.stubGlobal('sessionStorage', memoryStorage())
    cognito.signedIn = false
    emit('signedOut')
    forgetCheckoutState()
    cartStore.setTotalQuantity(0)
    return () => vi.unstubAllGlobals()
})

describe.each([LEGACY, COGNITO])('a checkout answer that arrives after the member changed, with $name', (kind) => {
    async function lateAnswer(settle: (answer: Deferred<CheckoutResponse>) => void) {
        kind.signIn(ALICE, 'token-of-alice')
        const reply = deferred<CheckoutResponse>()
        const page = checkoutPage(reply.promise)
        const sent = submitCheckout(REQUEST, 'key-of-alice', page)
        signOut(kind)
        const bobKey = bobTakesOver(kind)
        settle(reply)
        await sent
        return { page, bobKey }
    }

    it.each<CheckoutOutcome>(['AWAITING_PAYMENT', 'PAID', 'PENDING_CONFIRMATION', 'CANCELLED'])(
        'changes nothing in the next member\'s tab when it is %s',
        async (outcome) => {
            const { page, bobKey } = await lateAnswer((reply) => reply.resolve(answer(outcome)))

            expectBobUntouched(page, bobKey)
            expect(page.cartQuantity).not.toHaveBeenCalled()
        },
    )

    it.each([
        ['PAYMENT_DECLINED', 402],
        ['PAYMENT_FAILED', 402],
        ['PAYMENT_ATTEMPT_IN_PROGRESS', 409],
        ['PAYMENT_IDEMPOTENCY_CONFLICT', 409],
        ['NEW_PAYMENTS_SUSPENDED', 503],
        ['CART_UNAVAILABLE', 503],
        [null, 500],
    ] as const)('changes nothing in the next member\'s tab when it fails with %s', async (code, status) => {
        const { page, bobKey } = await lateAnswer((reply) => reply.reject(new ApiError(status, code, 'late')))

        expectBobUntouched(page, bobKey)
    })

    it('changes nothing when the session ends while the paid order waits for the cart badge', async () => {
        kind.signIn(ALICE, 'token-of-alice')
        const page = checkoutPage(Promise.resolve(answer('PAID')))
        cartStore.setTotalQuantity(3)
        const sent = submitCheckout(REQUEST, 'key-of-alice', page)
        await vi.waitFor(() => expect(page.cartQuantity).toHaveBeenCalledOnce())
        signOut(kind)
        const bobKey = bobTakesOver(kind)
        page.cart.resolve(0)
        await sent

        expectBobUntouched(page, bobKey)
    })

    it('changes nothing when the same member signs out and back in before it arrives', async () => {
        kind.signIn(ALICE, 'token-of-alice')
        const reply = deferred<CheckoutResponse>()
        const page = checkoutPage(reply.promise)
        const sent = submitCheckout(REQUEST, 'key-of-alice', page)
        signOut(kind)
        kind.signIn(ALICE, 'second-token-of-alice')
        reply.resolve(answer('AWAITING_PAYMENT'))
        await sent

        expect(page.navigations).toEqual([])
        expect(handedOffClientSecret(ALICE_ORDER, ALICE.id)).toBeNull()
        expect(openPaymentOrderId(ALICE.id)).toBeNull()
    })

    it('changes nothing when nobody is signed in when it arrives', async () => {
        kind.signIn(ALICE, 'token-of-alice')
        const reply = deferred<CheckoutResponse>()
        const page = checkoutPage(reply.promise)
        const sent = submitCheckout(REQUEST, 'key-of-alice', page)
        signOut(kind)
        reply.reject(new ApiError(402, 'PAYMENT_DECLINED', 'late'))
        await sent

        expect(page.errors).toEqual([])
        expect(page.pendings).toEqual([])
    })
})

describe.each([LEGACY, COGNITO])('a checkout answer for the member who is still signed in, with $name', (kind) => {
    function send(reply: Promise<CheckoutResponse>) {
        kind.signIn(ALICE, 'token-of-alice')
        resolveIdempotencyKey({ paymentMethodId: 'payjp', shippingAddress: ADDRESS, cartSignature: '1x1' })
        const page = checkoutPage(reply)
        return { page, sent: submitCheckout(REQUEST, 'key-of-alice', page) }
    }

    it('hands the client secret to the payment page and keeps the open order', async () => {
        const { page, sent } = send(Promise.resolve(answer('AWAITING_PAYMENT')))
        kind.refresh()
        await sent

        expect(handedOffClientSecret(ALICE_ORDER, ALICE.id)).toBe('secret-of-alice')
        expect(openPaymentOrderId(ALICE.id)).toBe(ALICE_ORDER)
        expect(page.navigations).toEqual([{ to: `/checkout/payment/${ALICE_ORDER}`, replace: false }])
    })

    it('clears the key, refreshes the badge and opens the order once paid', async () => {
        const { page, sent } = send(Promise.resolve(answer('PAID')))
        await vi.waitFor(() => expect(page.cartQuantity).toHaveBeenCalledOnce())
        page.cart.resolve(1)
        await sent

        expect(peekIdempotencyKey()).toBeNull()
        expect(cartStore.getTotalQuantity()).toBe(1)
        expect(page.navigations).toEqual([{ to: `/orders/${ALICE_ORDER}`, replace: true }])
    })

    it('clears the key and shows a declined card', async () => {
        const { page, sent } = send(Promise.reject(new ApiError(402, 'PAYMENT_DECLINED', 'declined')))
        await sent

        expect(peekIdempotencyKey()).toBeNull()
        expect(page.errors).toEqual(['store.checkout.declined'])
        expect(page.pendings).toEqual([false])
    })

    it('continues the open payment the member already has', async () => {
        const { page, sent } = send(Promise.reject(new ApiError(409, 'PAYMENT_ATTEMPT_IN_PROGRESS', 'open')))
        rememberOpenPayment(ALICE_ORDER, ALICE.id)
        await sent

        expect(page.navigations).toEqual([{ to: `/checkout/payment/${ALICE_ORDER}`, replace: false }])
    })
})

describe('a Cognito sign-in that changes without a sign-out', () => {
    it('makes an earlier answer stale when the same member signs in again', async () => {
        COGNITO.signIn(ALICE, '')
        const reply = deferred<CheckoutResponse>()
        const page = checkoutPage(reply.promise)
        const sent = submitCheckout(REQUEST, 'key-of-alice', page)
        COGNITO.signIn(ALICE, '')
        reply.resolve(answer('AWAITING_PAYMENT'))
        await sent

        expect(page.navigations).toEqual([])
        expect(openPaymentOrderId(ALICE.id)).toBeNull()
    })

    it('makes an earlier answer stale when the session now holds another member', async () => {
        COGNITO.signIn(ALICE, '')
        const reply = deferred<CheckoutResponse>()
        const page = checkoutPage(reply.promise)
        const sent = submitCheckout(REQUEST, 'key-of-alice', page)
        cognitoMember.set(BOB)
        reply.resolve(answer('AWAITING_PAYMENT'))
        await sent

        expect(page.navigations).toEqual([])
        expect(openPaymentOrderId(BOB.id)).toBeNull()
        expect(handedOffClientSecret(ALICE_ORDER, BOB.id)).toBeNull()
    })
})

describe('a checkout without a signed-in member', () => {
    it('is not sent', async () => {
        const page = checkoutPage(Promise.resolve(answer('PAID')))
        await submitCheckout(REQUEST, 'key', page)

        expect(page.submit).not.toHaveBeenCalled()
    })
})

describe.each([LEGACY, COGNITO])('a payment page answer, with $name', (kind) => {
    it('is not recorded for the next member when it arrives after the member changed', () => {
        kind.signIn(ALICE, 'token-of-alice')
        const asked = authStore.session()
        signOut(kind)
        const bobKey = bobTakesOver(kind)

        expect(recordPaymentView(BOB_ORDER, { kind: 'paid' }, asked)).toBe(false)
        expect(recordPaymentView(ALICE_ORDER, { kind: 'awaiting' }, asked)).toBe(false)
        expect(openPaymentOrderId(BOB.id)).toBe(BOB_ORDER)
        expect(peekIdempotencyKey()).toBe(bobKey)
    })

    it('is recorded for the member who asked while they are signed in', () => {
        kind.signIn(ALICE, 'token-of-alice')
        resolveIdempotencyKey({ paymentMethodId: 'payjp', shippingAddress: ADDRESS, cartSignature: '1x1' })
        const asked = authStore.session()
        kind.refresh()

        expect(recordPaymentView(ALICE_ORDER, { kind: 'awaiting' }, asked)).toBe(true)
        expect(openPaymentOrderId(ALICE.id)).toBe(ALICE_ORDER)
        expect(recordPaymentView(ALICE_ORDER, { kind: 'paid' }, asked)).toBe(true)
        expect(openPaymentOrderId(ALICE.id)).toBeNull()
        expect(peekIdempotencyKey()).toBeNull()
    })

    it('neither updates the badge nor leaves the page when the session ends during the cart fetch', async () => {
        kind.signIn(ALICE, 'token-of-alice')
        const asked = authStore.session()
        if (!asked) throw new Error('no session')
        const cart = deferred<number>()
        const navigations: string[] = []
        const finished = finishPaid(ALICE_ORDER, asked, { cartQuantity: () => cart.promise, navigate: (to) => void navigations.push(to) })
        signOut(kind)
        bobTakesOver(kind)
        cart.resolve(0)
        await finished

        expect(navigations).toEqual([])
        expect(cartStore.getTotalQuantity()).toBe(BOB_BADGE)
    })

    it('updates the badge and opens the order for the member who is still signed in', async () => {
        kind.signIn(ALICE, 'token-of-alice')
        const asked = authStore.session()
        if (!asked) throw new Error('no session')
        const navigations: string[] = []
        await finishPaid(ALICE_ORDER, asked, { cartQuantity: async () => 4, navigate: (to) => void navigations.push(to) })

        expect(navigations).toEqual([`/orders/${ALICE_ORDER}`])
        expect(cartStore.getTotalQuantity()).toBe(4)
    })
})
