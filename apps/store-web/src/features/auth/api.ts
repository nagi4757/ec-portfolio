import { api } from '@/lib/api'
import type { AuthUser } from '@/lib/authStore'

const BASE = '/api/public/auth'
const AUTHENTICATED_BASE = '/api/user/auth'

export type SignUpRequest = {
    email: string
    password: string
    name: string
}

export type LoginRequest = {
    email: string
    password: string
}

export type AuthResponse = {
    accessToken: string
    tokenType: string
    user: AuthUser
}

/** A Cognito user's member profile. The email address is never sent: the API reads it from Cognito. */
export type RegistrationRequest = {
    name: string
}

export const authApi = {
    signUp: (data: SignUpRequest) => api.post<AuthResponse>(BASE + '/signup', data),
    login: (data: LoginRequest) => api.post<AuthResponse>(BASE + '/login', data),
    me: () => api.get<AuthUser>(AUTHENTICATED_BASE + '/me'),
    // Cognito members (the API answers 201 for a new member, 200 for one already registered).
    register: (data: RegistrationRequest) => api.post<AuthUser>(AUTHENTICATED_BASE + '/registration', data),
    // Copies the address Cognito verified to the member (after an email change).
    syncEmail: () => api.post<AuthUser>(AUTHENTICATED_BASE + '/email-sync', {}),
}
