import { cognitoMember, cognitoSession } from '@/lib/cognitoAuth'

// The legacy sign-in keeps its token and user in localStorage. With Cognito
// sign-in on, administrators use the Admin app client only (ADR-002, P2): a
// legacy token left in this browser is not used, and the member lives in
// memory (cognitoAuth).
const TOKEN_KEY = 'admin_access_token'
const USER_KEY = 'admin_user'

export type AuthUser = {
    id: number
    email: string
    name: string
    role: string
}

export const authStore = {
    getToken(): string | null {
        if (cognitoSession) return null
        return localStorage.getItem(TOKEN_KEY)
    },
    getUser(): AuthUser | null {
        if (cognitoSession) return cognitoMember.get()
        try {
            const raw = localStorage.getItem(USER_KEY)
            const user: unknown = raw ? JSON.parse(raw) : null
            if (!user || typeof user !== 'object') return null
            const candidate = user as Partial<AuthUser>
            return typeof candidate.id === 'number' && Number.isFinite(candidate.id)
                && typeof candidate.email === 'string'
                && typeof candidate.name === 'string'
                && typeof candidate.role === 'string'
                ? candidate as AuthUser : null
        } catch {
            return null
        }
    },
    save(token: string, user: AuthUser) {
        localStorage.setItem(TOKEN_KEY, token)
        localStorage.setItem(USER_KEY, JSON.stringify(user))
    },
    clear() {
        localStorage.removeItem(TOKEN_KEY)
        localStorage.removeItem(USER_KEY)
    },
    isLoggedIn(): boolean {
        return cognitoSession ? cognitoMember.get() !== null : !!this.getToken()
    },
    /** Signs out of whichever sign-in is active. A Cognito sign-out leaves the page. */
    async signOut() {
        this.clear()
        if (cognitoSession?.isSignedIn()) await cognitoSession.signOut()
    },
}
