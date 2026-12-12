/**
 * Every VITE_* variable is built into the browser bundle. A build whose public
 * environment holds something shaped like a PAY.JP secret key, or a live public key,
 * is refused, so a mistake fails the build instead of shipping a key. The messages
 * name the variable, never its value.
 */

const SECRET_KEY = /(^|[^A-Za-z0-9])sk_(test|live)_/
const LIVE_PUBLIC_KEY = /(^|[^A-Za-z0-9])pk_live_/

export function publicEnvironmentProblems(env: Record<string, string | undefined>): string[] {
    return Object.entries(env)
        .filter(([name]) => name.startsWith('VITE_'))
        .flatMap(([name, value]) => {
            if (!value) return []
            if (SECRET_KEY.test(value)) return [`${name} holds a PAY.JP secret key`]
            if (LIVE_PUBLIC_KEY.test(value)) return [`${name} holds a PAY.JP live public key`]
            return []
        })
}
