import { createCognitoSession, readCognitoConfig, type CognitoConfigResult, type CognitoSession } from '@ec/auth'
import type { AuthUser } from '@/lib/authStore'

// Cognito sign-in for Admin (ADR-002), behind VITE_AUTH_COGNITO_ENABLED
// (off by default). The build holds the Admin app client's ID; Admin never
// asks for the account settings scope. With the flag off the legacy screens
// stay as they are.

function readConfig(): CognitoConfigResult {
    if (typeof window === 'undefined') return { status: 'disabled' }
    return readCognitoConfig({
        enabled: import.meta.env.VITE_AUTH_COGNITO_ENABLED,
        managedLoginUrl: import.meta.env.VITE_COGNITO_MANAGED_LOGIN_URL,
        clientId: import.meta.env.VITE_COGNITO_CLIENT_ID,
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

// The member behind the session, as GET /api/user/auth/me reported it: its role
// is the effective one (ADR-002), so a Store token or a missing condition never
// shows ADMIN. Display only; the API checks every request. Memory only.
let member: AuthUser | null = null
cognitoSession?.subscribe((event) => {
    if (event === 'expired' || event === 'signedOut') member = null
})

export const cognitoMember = {
    get(): AuthUser | null {
        return cognitoSession?.isSignedIn() ? member : null
    },
    set(user: AuthUser) {
        member = user
    },
}
