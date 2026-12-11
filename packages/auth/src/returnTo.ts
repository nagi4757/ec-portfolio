const MAX_LENGTH = 2048
const PLACEHOLDER_ORIGIN = 'https://frontend.invalid'

/**
 * The path to open after sign-in. Only a path of this frontend is accepted:
 * an absolute URL, a protocol-relative `//host`, a backslash trick or a path
 * back into the sign-in flow falls back to `fallback`, so the value cannot
 * send a user to another site or into a redirect loop.
 */
export function safeReturnTo(value: unknown, fallback = '/'): string {
    if (typeof value !== 'string' || value.length > MAX_LENGTH) return fallback
    if (!value.startsWith('/') || value.startsWith('//') || value.includes('\\')) return fallback
    // eslint-disable-next-line no-control-regex
    if (/[\u0000-\u001f\u007f]/.test(value)) return fallback

    let url: URL
    try {
        url = new URL(value, PLACEHOLDER_ORIGIN)
    } catch {
        return fallback
    }
    if (url.origin !== PLACEHOLDER_ORIGIN) return fallback
    if (url.pathname === '/login' || url.pathname.startsWith('/auth/')) return fallback
    return `${url.pathname}${url.search}${url.hash}`
}
