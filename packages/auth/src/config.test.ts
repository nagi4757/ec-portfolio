import { describe, expect, it } from 'vitest'
import { ACCOUNT_SETTINGS_SCOPE, readCognitoConfig } from './config'
import { safeReturnTo } from './returnTo'

const MANAGED_LOGIN = 'https://ec-portfolio-demo.auth.ap-northeast-1.amazoncognito.com'
const CLIENT_ID = 'abcdefghijklmnopqrstuvwxyz'
const ORIGIN = 'https://store.example.test'

describe('readCognitoConfig', () => {
    const env = { enabled: 'true', managedLoginUrl: MANAGED_LOGIN, clientId: CLIENT_ID }

    it('is off unless the flag is exactly true', () => {
        for (const enabled of [undefined, '', 'false', 'TRUE', '1', 'yes']) {
            expect(readCognitoConfig({ ...env, enabled }, ORIGIN)).toEqual({ status: 'disabled' })
        }
    })

    it('derives the callback and sign-out URLs from the origin and the region from the domain', () => {
        expect(readCognitoConfig(env, ORIGIN)).toEqual({
            status: 'enabled',
            config: {
                managedLoginUrl: MANAGED_LOGIN,
                region: 'ap-northeast-1',
                clientId: CLIENT_ID,
                redirectUri: `${ORIGIN}/auth/callback`,
                logoutUri: `${ORIGIN}/`,
                scopes: ['openid', 'email'],
            },
        })
    })

    it('requests the account settings scope only when asked to', () => {
        const result = readCognitoConfig({ ...env, accountSettings: 'true' }, ORIGIN)
        expect(result.status === 'enabled' && result.config.scopes).toEqual(['openid', 'email', ACCOUNT_SETTINGS_SCOPE])
    })

    it.each([
        'http://ec-portfolio-demo.auth.ap-northeast-1.amazoncognito.com',
        'https://ec-portfolio-demo.auth.ap-northeast-1.amazoncognito.com/oauth2',
        'https://ec-portfolio-demo.auth.ap-northeast-1.amazoncognito.com/?x=1',
        'https://ec-portfolio-demo.auth.ap-northeast-1.amazoncognito.com:8443',
        'https://user@ec-portfolio-demo.auth.ap-northeast-1.amazoncognito.com',
        'https://ec-portfolio-demo.auth.ap-northeast-1.amazoncognito.com.evil.example',
        'https://login.example.test',
        '',
    ])('refuses the managed login URL %s', (managedLoginUrl) => {
        expect(readCognitoConfig({ ...env, managedLoginUrl }, ORIGIN).status).toBe('invalid')
    })

    it.each(['', 'UPPERCASE', 'with-dash', 'a'.repeat(129)])('refuses the client ID %s', (clientId) => {
        expect(readCognitoConfig({ ...env, clientId }, ORIGIN).status).toBe('invalid')
    })

    it('needs https, except on a local host', () => {
        expect(readCognitoConfig(env, 'http://store.example.test').status).toBe('invalid')
        expect(readCognitoConfig(env, 'http://127.0.0.1:5174').status).toBe('enabled')
        expect(readCognitoConfig(env, 'http://localhost:5173').status).toBe('enabled')
    })
})

describe('safeReturnTo', () => {
    it('keeps a path of this site with its query and fragment', () => {
        expect(safeReturnTo('/orders/1?x=1#top')).toBe('/orders/1?x=1#top')
    })

    it.each([
        'https://evil.example/',
        '//evil.example/',
        '/\\evil.example',
        '\\\\evil.example',
        'javascript:alert(1)',
        'orders',
        '/orders\n/x',
        '/login',
        '/auth/callback?code=1',
        '/' + 'a'.repeat(2048),
        42,
        null,
    ])('falls back for %s', (value) => {
        expect(safeReturnTo(value)).toBe('/')
        expect(safeReturnTo(value, '/products')).toBe('/products')
    })
})
