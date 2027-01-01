import { afterAll, beforeEach, describe, expect, it, vi } from 'vitest'

// Where /signup goes: managed login only with Cognito sign-in on and its sign-up open. The user
// pool keeps self sign-up closed (ADR-002), so the legacy form stays until the flag says otherwise.
const location = { origin: 'https://store.test', href: '/', assign: () => undefined }

async function signUpOpen(cognitoEnabled: string, signUpEnabled: string | undefined) {
    vi.resetModules()
    vi.stubEnv('VITE_AUTH_COGNITO_ENABLED', cognitoEnabled)
    vi.stubEnv('VITE_COGNITO_SIGN_UP_ENABLED', signUpEnabled)
    const { cognitoSession, cognitoSignUpOpen } = await import('@/lib/cognitoAuth')
    return { signedInThroughCognito: cognitoSession !== null, open: cognitoSignUpOpen }
}

describe('Store sign-up with the user pool closed to self sign-up', () => {
    beforeEach(() => {
        vi.stubGlobal('window', { location, sessionStorage: { getItem: () => null, setItem: () => undefined, removeItem: () => undefined } })
        vi.stubEnv('VITE_COGNITO_MANAGED_LOGIN_URL', 'https://ec-portfolio-demo.auth.ap-northeast-1.amazoncognito.com')
        vi.stubEnv('VITE_COGNITO_CLIENT_ID', 'mockstoreclient0000000000a')
    })

    afterAll(() => {
        vi.unstubAllGlobals()
        vi.unstubAllEnvs()
        vi.resetModules()
    })

    it.each([undefined, '', 'false', 'TRUE', '1'])('keeps the legacy form with Cognito sign-in on and the flag %j', async (flag) => {
        expect(await signUpOpen('true', flag)).toEqual({ signedInThroughCognito: true, open: false })
    })

    it('opens managed login sign-up only with the flag exactly true', async () => {
        expect(await signUpOpen('true', 'true')).toEqual({ signedInThroughCognito: true, open: true })
    })

    it('keeps the legacy form with Cognito sign-in off, whatever the flag', async () => {
        expect(await signUpOpen('false', 'true')).toEqual({ signedInThroughCognito: false, open: false })
    })
})
