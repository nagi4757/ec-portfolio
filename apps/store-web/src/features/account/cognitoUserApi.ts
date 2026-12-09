// The Cognito user API calls of the account page (ADR-002): an email change
// with a code sent to the new address, and a password change. They need the
// scope aws.cognito.signin.user.admin on the Store client, which is a
// separate, approved Terraform change; until then the pages say so.
// Passwords and codes go from the browser to Cognito only, never to the API.

export type CognitoUserApiErrorKind =
    | 'codeMismatch'
    | 'codeExpired'
    | 'tooManyAttempts'
    | 'emailUnavailable'
    | 'invalidInput'
    | 'notAuthorized'
    | 'passwordPolicy'
    | 'notSignedIn'
    | 'requestFailed'

export class CognitoUserApiError extends Error {
    readonly kind: CognitoUserApiErrorKind

    constructor(kind: CognitoUserApiErrorKind) {
        super(`Cognito user API error: ${kind}`)
        this.name = 'CognitoUserApiError'
        this.kind = kind
    }
}

type CodeDelivery = { CodeDeliveryDetailsList?: { Destination?: string }[]; CodeDeliveryDetails?: { Destination?: string } }

const ERROR_KINDS: Record<string, CognitoUserApiErrorKind> = {
    CodeMismatchException: 'codeMismatch',
    ExpiredCodeException: 'codeExpired',
    LimitExceededException: 'tooManyAttempts',
    TooManyRequestsException: 'tooManyAttempts',
    TooManyFailedAttemptsException: 'tooManyAttempts',
    // Another user has the address. The page does not say so (no account lookup).
    AliasExistsException: 'emailUnavailable',
    InvalidParameterException: 'invalidInput',
    NotAuthorizedException: 'notAuthorized',
    InvalidPasswordException: 'passwordPolicy',
}

export function cognitoUserApi(region: string, accessToken: () => Promise<string | null>) {
    const endpoint = `https://cognito-idp.${region}.amazonaws.com/`

    async function call<T>(action: string, body: Record<string, unknown>): Promise<T> {
        const token = await accessToken()
        if (!token) throw new CognitoUserApiError('notSignedIn')
        let res: Response
        try {
            res = await fetch(endpoint, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/x-amz-json-1.1',
                    'X-Amz-Target': `AWSCognitoIdentityProviderService.${action}`,
                },
                body: JSON.stringify({ ...body, AccessToken: token }),
            })
        } catch {
            throw new CognitoUserApiError('requestFailed')
        }
        const answer = await readJson(res)
        if (!res.ok) throw new CognitoUserApiError(errorKind(answer))
        return answer as T
    }

    return {
        /** Sends a code to the new address. The current address stays the sign-in name until it is verified. */
        async requestEmailChange(email: string): Promise<string | null> {
            const answer = await call<CodeDelivery>('UpdateUserAttributes', {
                UserAttributes: [{ Name: 'email', Value: email }],
            })
            return answer.CodeDeliveryDetailsList?.[0]?.Destination ?? null
        },
        async resendEmailCode(): Promise<string | null> {
            const answer = await call<CodeDelivery>('GetUserAttributeVerificationCode', { AttributeName: 'email' })
            return answer.CodeDeliveryDetails?.Destination ?? null
        },
        async verifyEmail(code: string): Promise<void> {
            await call('VerifyUserAttribute', { AttributeName: 'email', Code: code })
        },
        async changePassword(previous: string, proposed: string): Promise<void> {
            await call('ChangePassword', { PreviousPassword: previous, ProposedPassword: proposed })
        },
    }
}

async function readJson(res: Response): Promise<unknown> {
    try {
        const body = await res.text()
        return body ? JSON.parse(body) : {}
    } catch {
        return {}
    }
}

function errorKind(answer: unknown): CognitoUserApiErrorKind {
    const type = answer && typeof answer === 'object' && '__type' in answer ? String(answer.__type) : ''
    return ERROR_KINDS[type.split('#').pop() ?? ''] ?? 'requestFailed'
}
