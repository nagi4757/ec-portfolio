import { cognitoMember, cognitoSession } from '@/lib/cognitoAuth'

// The legacy sign-in keeps its token and user in localStorage. A Cognito
// sign-in keeps both in memory (cognitoAuth) and takes precedence here.
const TOKEN_KEY = 'store_access_token'
const USER_KEY = 'store_user'

export type AuthUser = {
    id: number
    email: string
    name: string
    role: string
}

/**
 * The member signed in now and the sign-in that holds them. An asynchronous answer
 * is acted on only while the session that asked is still the current one: a sign-out
 * or another sign-in in between, in this tab or another, makes it stale (#192).
 * Compared only; never shown, logged or stored.
 */
export type AuthSession = { readonly userId: number; readonly key: string }

export const authStore = {
    getToken(): string | null {
        return localStorage.getItem(TOKEN_KEY)
    },
    getUser(): AuthUser | null {
        const member = cognitoMember.get()
        if (member) return member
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
        return cognitoMember.get() !== null || !!this.getToken()
    },
    session(): AuthSession | null {
        const member = cognitoMember.get()
        if (member) return { userId: member.id, key: `cognito:${cognitoMember.generation()}` }
        const token = this.getToken()
        const user = this.getUser()
        return token && user ? { userId: user.id, key: `legacy:${token}` } : null
    },
    /** True while the member and the sign-in of `session` are still the current ones. */
    isCurrent(session: AuthSession | null): session is AuthSession {
        const now = this.session()
        return session !== null && now !== null && now.userId === session.userId && now.key === session.key
    },
    /** Signs out of whichever sign-in is active. A Cognito sign-out leaves the page. */
    async signOut() {
        this.clear()
        if (cognitoSession?.isSignedIn()) await cognitoSession.signOut()
    },
}
