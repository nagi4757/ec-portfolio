/**
 * Build-time settings of one frontend's Cognito app client. Each frontend
 * (Store, Admin) is built with its own client ID; the managed login domain
 * is shared by the user pool.
 */
export type CognitoConfig = {
    /** `https://<prefix>.auth.<region>.amazoncognito.com`, without a path. */
    managedLoginUrl: string
    /** The AWS region of the user pool, taken from the managed login domain. */
    region: string
    clientId: string
    /** `<origin>/auth/callback`, registered on the app client. */
    redirectUri: string
    /** `<origin>/`, registered on the app client as its sign-out URL. */
    logoutUri: string
    /** OAuth scopes requested at sign-in. */
    scopes: readonly string[]
}

export type CognitoConfigResult =
    | { status: 'disabled' }
    | { status: 'invalid'; reason: string }
    | { status: 'enabled'; config: CognitoConfig }

export type CognitoEnv = {
    enabled?: string
    managedLoginUrl?: string
    clientId?: string
    /** Request `aws.cognito.signin.user.admin` too (Store account settings). */
    accountSettings?: string
}

export const ACCOUNT_SETTINGS_SCOPE = 'aws.cognito.signin.user.admin'

const BASE_SCOPES = ['openid', 'email'] as const
const MANAGED_LOGIN_HOST = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.auth\.([a-z]{2}(?:-[a-z]+)+-\d)\.amazoncognito\.com$/
const CLIENT_ID = /^[a-z0-9]{1,128}$/
const LOCAL_HOSTS = new Set(['localhost', '127.0.0.1', '[::1]'])

/**
 * Reads the Cognito settings of a frontend. The feature is off unless the
 * flag is exactly `true`; with the flag on, a missing or malformed value
 * keeps Cognito sign-in unavailable instead of sending users anywhere else.
 */
export function readCognitoConfig(env: CognitoEnv, origin: string): CognitoConfigResult {
    if (env.enabled?.trim() !== 'true') return { status: 'disabled' }

    const managedLogin = parseManagedLoginUrl(env.managedLoginUrl)
    if (!managedLogin) return invalid('The managed login URL must be https://<prefix>.auth.<region>.amazoncognito.com')

    const clientId = env.clientId?.trim() ?? ''
    if (!CLIENT_ID.test(clientId)) return invalid('The app client ID is missing or malformed')

    const appOrigin = parseAppOrigin(origin)
    if (!appOrigin) return invalid('The frontend must be served over https (http only on localhost)')

    const scopes = env.accountSettings?.trim() === 'true'
        ? [...BASE_SCOPES, ACCOUNT_SETTINGS_SCOPE]
        : [...BASE_SCOPES]

    return {
        status: 'enabled',
        config: {
            managedLoginUrl: managedLogin.url,
            region: managedLogin.region,
            clientId,
            redirectUri: `${appOrigin}/auth/callback`,
            logoutUri: `${appOrigin}/`,
            scopes,
        },
    }
}

function parseManagedLoginUrl(value: string | undefined): { url: string; region: string } | null {
    const url = parseUrl(value?.trim())
    if (!url || url.protocol !== 'https:' || url.username || url.password || url.port) return null
    if (url.pathname !== '/' || url.search || url.hash) return null
    const match = MANAGED_LOGIN_HOST.exec(url.hostname)
    return match ? { url: url.origin, region: match[1] } : null
}

function parseAppOrigin(value: string): string | null {
    const url = parseUrl(value)
    if (!url) return null
    if (url.protocol === 'https:') return url.origin
    return url.protocol === 'http:' && LOCAL_HOSTS.has(url.hostname) ? url.origin : null
}

function parseUrl(value: string | undefined): URL | null {
    if (!value) return null
    try {
        return new URL(value)
    } catch {
        return null
    }
}

function invalid(reason: string): CognitoConfigResult {
    return { status: 'invalid', reason }
}
