// apps/store-web/src/lib/api.ts
import { authStore } from '@/lib/authStore';
import { cognitoMember, cognitoSession } from '@/lib/cognitoAuth';

const BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? '').trim().replace(/\/+$/, '');

type ApiErrorResponse = {
    code?: unknown;
    correlationId?: unknown;
};

export class ApiError extends Error {
    public readonly status: number;
    public readonly code: string | null;
    public readonly correlationId: string | null;

    constructor(
        status: number,
        code: string | null,
        message: string,
        correlationId: string | null = null,
    ) {
        super(message);
        this.name = 'ApiError';
        this.status = status;
        this.code = code;
        this.correlationId = correlationId;
    }
}

export function isApiErrorCode(error: unknown, code: string): error is ApiError {
    return error instanceof ApiError && error.code === code;
}

async function request<T>(path: string, init?: RequestInit, extraHeaders?: Record<string, string>): Promise<T> {
    const cognito = cognitoSession?.isSignedIn() ? cognitoSession : null;
    // The sign-in this request is sent for; a token refresh keeps it (#192).
    const signIn = cognito ? cognitoMember.generation() : null;
    const cognitoToken = cognito ? await cognito.accessToken() : null;
    // The refresh failed and the session ended; the session watcher sends the user to sign in.
    if (cognito && !cognitoToken) throw new ApiError(401, 'SESSION_EXPIRED', 'The sign-in session has ended.');
    const token = cognitoToken ?? authStore.getToken();
    const headers: Record<string, string> = { ...extraHeaders };
    if (init?.body !== undefined) headers['Content-Type'] = 'application/json';
    if (token) {
        headers['Authorization'] = `Bearer ${token}`;
    }

    const res = await fetch(`${BASE_URL}${path}`, { headers, ...init });
    let correlationId = res.headers.get('X-Correlation-ID');

    if (!res.ok) {
        let code: string | null = null;
        try {
            const body: unknown = await res.json();
            if (body && typeof body === 'object') {
                const error = body as ApiErrorResponse;
                code = typeof error.code === 'string' ? error.code : null;
                if (typeof error.correlationId === 'string') correlationId = error.correlationId;
            }
        } catch {
            // An upstream HTML error must not become a user-facing server payload.
        }

        const isAuthRequest = path === '/api/public/auth/login' || path === '/api/public/auth/signup';
        if (cognito && res.status === 401 && code !== 'IDENTITY_NOT_LINKED') {
            // The API refused this Cognito token: end the session, never retry with it.
            // An unlinked identity is handled by the sign-in callback (registration).
            // A late 401 for an earlier sign-in leaves the current one alone (#192).
            if (cognitoMember.generation() === signIn) cognito.expire();
        }
        // A late 401 must not clear a newer session. Failed logins stay on the form.
        else if (res.status === 401 && !isAuthRequest && !cognito && token && token === authStore.getToken()) {
            authStore.clear();
            window.location.href = '/login';
        }
        throw new ApiError(res.status, code, `API request failed (HTTP ${res.status}).`, correlationId);
    }

    if (res.status === 204) return undefined as T;

    const contentType = res.headers.get('content-type')?.split(';')[0].trim().toLowerCase();
    if (contentType !== 'application/json') {
        throw new ApiError(res.status, null, 'Expected a JSON API response. Check VITE_API_BASE_URL.', correlationId);
    }

    try {
        return await res.json() as T;
    } catch {
        throw new ApiError(res.status, null, 'Invalid JSON API response.', correlationId);
    }
}

export const api = {
    get: <T>(path: string) => request<T>(path),
    post: <T>(path: string, body: unknown, headers?: Record<string, string>) =>
        request<T>(path, { method: 'POST', body: JSON.stringify(body) }, headers),
    patch: <T>(path: string, body: unknown) =>
        request<T>(path, { method: 'PATCH', body: JSON.stringify(body) }),
    delete: <T>(path: string) =>
        request<T>(path, { method: 'DELETE' }),
};
