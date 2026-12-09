import { CognitoUserApiError, type CognitoUserApiErrorKind } from '@/features/account/cognitoUserApi'

const MESSAGES: Record<CognitoUserApiErrorKind, string> = {
    codeMismatch: 'store.account.errors.codeMismatch',
    codeExpired: 'store.account.errors.codeExpired',
    tooManyAttempts: 'store.account.errors.tooManyAttempts',
    emailUnavailable: 'store.account.errors.emailUnavailable',
    invalidInput: 'store.auth.invalidInput',
    notAuthorized: 'store.account.errors.notAuthorized',
    passwordPolicy: 'store.account.errors.passwordPolicy',
    notSignedIn: 'store.cognito.errors.sessionExpired',
    requestFailed: 'store.cognito.errors.requestFailed',
}

/** The message key for an error of the Cognito user API. */
export function accountErrorMessage(error: unknown, overrides: Partial<Record<CognitoUserApiErrorKind, string>> = {}): string {
    if (!(error instanceof CognitoUserApiError)) return MESSAGES.requestFailed
    return overrides[error.kind] ?? MESSAGES[error.kind]
}
