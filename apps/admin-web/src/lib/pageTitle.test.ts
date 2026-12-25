import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { createElement, type ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterAll, beforeEach, describe, expect, it, vi } from 'vitest'

// The title each route of the app asks for, in both languages. Pages are rendered as they first appear, before any
// answer of the API; what the browser does with a title is not shown here.
const shown = vi.hoisted(() => ({ path: '/', titles: [] as string[] }))

vi.mock('@/lib/pageTitle', async (importOriginal) => ({
    ...await importOriginal<typeof import('@/lib/pageTitle')>(),
    useTitle: (title: string) => void shown.titles.push(title),
}))
vi.mock('react-router-dom', async (importOriginal) => {
    const router = await importOriginal<typeof import('react-router-dom')>()
    return {
        ...router,
        BrowserRouter: ({ children }: { children: ReactNode }) =>
            createElement(router.MemoryRouter, { initialEntries: [shown.path] }, children),
    }
})

const entries = new Map<string, string>()
const storage = {
    getItem: (key: string) => entries.get(key) ?? null,
    setItem: (key: string, value: string) => void entries.set(key, value),
    removeItem: (key: string) => void entries.delete(key),
}
vi.stubGlobal('localStorage', storage)
vi.stubGlobal('document', { documentElement: { lang: '' } })
vi.stubGlobal('window', {
    localStorage: storage,
    sessionStorage: storage,
    location: { origin: 'https://admin.test', href: 'https://admin.test/', pathname: '/', search: '' },
})

/** What the tab says at each route, for an administrator who is signed in to the sign-in of before Cognito. */
const TITLES: Record<string, { at?: string; ja: string; ko: string }> = {
    '/login': { ja: '管理者ログイン | EC Admin', ko: '관리자 로그인 | EC Admin' },
    '/products': { ja: '商品管理 | EC Admin', ko: '상품 관리 | EC Admin' },
    '/products/new': { ja: '商品登録 | EC Admin', ko: '상품 등록 | EC Admin' },
    '/products/:id/edit': { at: '/products/12/edit', ja: '商品編集 #12 | EC Admin', ko: '상품 수정 #12 | EC Admin' },
    '/categories': { ja: 'カテゴリー管理 | EC Admin', ko: '카테고리 관리 | EC Admin' },
    '/categories/new': { ja: 'カテゴリー登録 | EC Admin', ko: '카테고리 등록 | EC Admin' },
    '/categories/:id/edit': { at: '/categories/3/edit', ja: 'カテゴリー編集 #3 | EC Admin', ko: '카테고리 수정 #3 | EC Admin' },
    '/orders': { ja: '注文管理 | EC Admin', ko: '주문 관리 | EC Admin' },
    '/orders/:id': { at: '/orders/345', ja: '注文詳細 | EC Admin', ko: '주문 상세 | EC Admin' },
}
const COGNITO_TITLES: Record<string, { at?: string; ja: string; ko: string }> = {
    '/login': TITLES['/login'],
    '/auth/callback': TITLES['/login'],
}

async function titlesOf(routes: typeof TITLES) {
    vi.resetModules()
    const { default: i18n } = await import('@/i18n')
    const { default: App } = await import('@/App')
    const found: typeof TITLES = {}
    for (const [route, { at }] of Object.entries(routes)) {
        const titles = { ja: '', ko: '' }
        for (const language of ['ja', 'ko'] as const) {
            await i18n.changeLanguage(language)
            shown.path = at ?? route
            shown.titles = []
            renderToStaticMarkup(createElement(App))
            titles[language] = shown.titles.join(' + ')
        }
        found[route] = { ...(at && { at }), ...titles }
    }
    return found
}

describe('the title of the tab', () => {
    beforeEach(() => {
        entries.clear()
        vi.unstubAllEnvs()
    })

    afterAll(() => {
        vi.unstubAllGlobals()
        vi.unstubAllEnvs()
    })

    it('names the page and the site, or the site alone', async () => {
        const { pageTitle } = await import('@/lib/pageTitle')

        expect(pageTitle('Mug')).toBe('Mug | EC Admin')
        expect(pageTitle()).toBe('EC Admin')
    })

    it('is that of the route, in the chosen language, without the number of an order', async () => {
        vi.stubEnv('VITE_AUTH_COGNITO_ENABLED', 'false')
        entries.set('admin_access_token', 'token')
        entries.set('admin_user', JSON.stringify({ id: 7, email: 'admin@example.test', name: 'Admin', role: 'ADMIN' }))

        expect(await titlesOf(TITLES)).toEqual(TITLES)
    })

    it('is that of the route with the Cognito sign-in', async () => {
        vi.stubEnv('VITE_AUTH_COGNITO_ENABLED', 'true')
        vi.stubEnv('VITE_COGNITO_MANAGED_LOGIN_URL', 'https://demo.auth.ap-northeast-1.amazoncognito.com')
        vi.stubEnv('VITE_COGNITO_CLIENT_ID', 'adminclient')

        expect(await titlesOf(COGNITO_TITLES)).toEqual(COGNITO_TITLES)
    })

    it('is known here for every route of the app', () => {
        const app = readFileSync(join(process.cwd(), 'src/App.tsx'), 'utf8')
        const routes = [...app.matchAll(/<Route path="([^"]+)"/g)].map(([, path]) => path)

        // '/' only leads to the products.
        expect(new Set(routes.filter((path) => path !== '/'))).toEqual(new Set([...Object.keys(TITLES), ...Object.keys(COGNITO_TITLES)]))
    })

    it('is that of no page for an address that has none, and before the app starts', async () => {
        entries.set('admin_access_token', 'token')
        entries.set('admin_user', JSON.stringify({ id: 7, email: 'admin@example.test', name: 'Admin', role: 'ADMIN' }))
        const none = { '/products/:id/edit': { at: '/products/abc/edit', ja: 'EC Admin', ko: 'EC Admin' } }

        expect(await titlesOf(none)).toEqual(none)
        expect(readFileSync(join(process.cwd(), 'index.html'), 'utf8')).toContain('<title>EC Admin</title>')
    })
})
