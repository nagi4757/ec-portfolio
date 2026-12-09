import { afterEach, describe, expect, it, vi } from 'vitest'
import { CognitoUserApiError, cognitoUserApi } from '@/features/account/cognitoUserApi'
import { accountErrorMessage } from '@/features/account/accountErrors'

type Call = { url: string; init: RequestInit }

function stubCognito(status: number, body: unknown): Call[] {
    const calls: Call[] = []
    vi.stubGlobal('fetch', (url: string, init: RequestInit) => {
        calls.push({ url, init })
        return Promise.resolve(new Response(JSON.stringify(body), {
            status,
            headers: { 'Content-Type': 'application/x-amz-json-1.1' },
        }))
    })
    return calls
}

const api = cognitoUserApi('ap-northeast-1', async () => 'access-token')

describe('cognitoUserApi', () => {
    afterEach(() => {
        vi.unstubAllGlobals()
    })

    it('asks Cognito for an email change with the access token and returns where the code went', async () => {
        const calls = stubCognito(200, { CodeDeliveryDetailsList: [{ Destination: 'n***@e***' }] })

        expect(await api.requestEmailChange('new@example.test')).toBe('n***@e***')

        expect(calls).toHaveLength(1)
        expect(calls[0].url).toBe('https://cognito-idp.ap-northeast-1.amazonaws.com/')
        const headers = calls[0].init.headers as Record<string, string>
        expect(headers['X-Amz-Target']).toBe('AWSCognitoIdentityProviderService.UpdateUserAttributes')
        expect(headers['Content-Type']).toBe('application/x-amz-json-1.1')
        expect(JSON.parse(String(calls[0].init.body))).toEqual({
            UserAttributes: [{ Name: 'email', Value: 'new@example.test' }],
            AccessToken: 'access-token',
        })
    })

    it('verifies the code and changes the password through their own operations', async () => {
        const calls = stubCognito(200, {})

        await api.verifyEmail('123456')
        await api.changePassword('old', 'new')

        const targets = calls.map((call) => (call.init.headers as Record<string, string>)['X-Amz-Target'])
        expect(targets).toEqual([
            'AWSCognitoIdentityProviderService.VerifyUserAttribute',
            'AWSCognitoIdentityProviderService.ChangePassword',
        ])
        expect(JSON.parse(String(calls[0].init.body))).toEqual({ AttributeName: 'email', Code: '123456', AccessToken: 'access-token' })
        expect(JSON.parse(String(calls[1].init.body))).toEqual({ PreviousPassword: 'old', ProposedPassword: 'new', AccessToken: 'access-token' })
    })

    it.each([
        ['CodeMismatchException', 'codeMismatch'],
        ['com.amazonaws#ExpiredCodeException', 'codeExpired'],
        ['LimitExceededException', 'tooManyAttempts'],
        ['AliasExistsException', 'emailUnavailable'],
        ['NotAuthorizedException', 'notAuthorized'],
        ['InvalidPasswordException', 'passwordPolicy'],
        ['InternalErrorException', 'requestFailed'],
    ])('maps %s to %s', async (type, kind) => {
        stubCognito(400, { __type: type, message: 'details stay out of the page' })

        await expect(api.verifyEmail('1')).rejects.toMatchObject({ kind })
    })

    it('does not say that another account uses an address', () => {
        expect(accountErrorMessage(new CognitoUserApiError('emailUnavailable'))).toBe('store.account.errors.emailUnavailable')
    })

    it('calls nothing without a session', async () => {
        const calls = stubCognito(200, {})
        const signedOut = cognitoUserApi('ap-northeast-1', async () => null)

        await expect(signedOut.changePassword('a', 'b')).rejects.toMatchObject({ kind: 'notSignedIn' })
        expect(calls).toHaveLength(0)
    })

    it('reports a network failure as a failed request', async () => {
        vi.stubGlobal('fetch', () => Promise.reject(new TypeError('Failed to fetch')))

        await expect(api.resendEmailCode()).rejects.toMatchObject({ kind: 'requestFailed' })
    })
})
