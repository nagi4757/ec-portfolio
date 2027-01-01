import { createCognitoSession, readCognitoConfig, type CognitoConfigResult, type CognitoSession } from '@ec/auth'
import type { AuthUser } from '@/lib/authStore'

// Cognito sign-in for the Store (ADR-002), behind VITE_AUTH_COGNITO_ENABLED
// (off by default). With the flag off the legacy screens stay as they are.

function readConfig(): CognitoConfigResult {
    if (typeof window === 'undefined') return { status: 'disabled' }
    return readCognitoConfig({
        enabled: import.meta.env.VITE_AUTH_COGNITO_ENABLED,
        managedLoginUrl: import.meta.env.VITE_COGNITO_MANAGED_LOGIN_URL,
        clientId: import.meta.env.VITE_COGNITO_CLIENT_ID,
        accountSettings: import.meta.env.VITE_COGNITO_ACCOUNT_SETTINGS_ENABLED,
    }, window.location.origin)
}

const config = readConfig()
if (config.status === 'invalid') {
    console.error(`Cognito sign-in is unavailable: ${config.reason}`)
}

/** The tab's Cognito session, or null when Cognito sign-in is off or misconfigured. */
export const cognitoSession: CognitoSession | null = config.status === 'enabled'
    ? createCognitoSession(config.config, {
        stateStorage: window.sessionStorage,
        navigate: (url) => window.location.assign(url),
    })
    : null

/**
 * Whether new members sign up through managed login. The user pool keeps self
 * sign-up closed (ADR-002), so this needs its own flag: without it /signup keeps
 * the legacy form instead of sending visitors to a screen that refuses them.
 */
export const cognitoSignUpOpen: boolean =
    cognitoSession !== null && import.meta.env.VITE_COGNITO_SIGN_UP_ENABLED?.trim() === 'true'

/**
 * The member behind the session, as the API reported it. Memory only, like the tokens. An answer
 * that arrives after the session ended is dropped, so it cannot bring a member back.
 */
export function createCognitoMember(session: Pick<CognitoSession, 'isSignedIn' | 'subscribe'> | null) {
    let member: AuthUser | null = null
    // Counts sign-ins and their ends; a refresh keeps the same sign-in.
    let generation = 0
    session?.subscribe((event) => {
        if (event === 'expired' || event === 'signedOut') member = null
        if (event !== 'refreshed') generation += 1
    })
    return {
        get(): AuthUser | null {
            return session?.isSignedIn() ? member : null
        },
        set(user: AuthUser) {
            if (session?.isSignedIn()) member = user
        },
        /** Which sign-in the member belongs to; it changes whenever a sign-in starts or ends. */
        generation(): number {
            return generation
        },
    }
}

export const cognitoMember = createCognitoMember(cognitoSession)
