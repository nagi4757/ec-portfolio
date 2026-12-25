import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { createElement, type ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterAll, beforeEach, describe, expect, it, vi } from 'vitest'

// The title each route of the app asks for, in both languages. Pages are rendered as they first appear, before any
// answer of the API, so the title of a loaded product and what the browser does with a title are not shown here.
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
    location: { origin: 'https://store.test', href: 'https://store.test/', pathname: '/', search: '' },
})

/** What the tab says at each route, for a member who is signed in to the sign-in of before Cognito. */
const TITLES: Record<string, { at?: string; ja: string; ko: string }> = {
    '/': { ja: 'EC Store｜暮らしの雑貨オンラインショップ', ko: 'EC Store｜생활 잡화 온라인 숍' },
    '/products/:id': { at: '/products/12', ja: 'EC Store', ko: 'EC Store' },
    '/cart': { ja: 'カート | EC Store', ko: '장바구니 | EC Store' },
    '/checkout': { ja: '配送先と注文内容の確認 | EC Store', ko: '배송지 및 주문 확인 | EC Store' },
    '/checkout/payment/:orderId': { at: '/checkout/payment/345', ja: 'お支払い | EC Store', ko: '결제 | EC Store' },
    '/checkout/payment/:orderId/return': { at: '/checkout/payment/345/return', ja: 'お支払い | EC Store', ko: '결제 | EC Store' },
    '/orders': { ja: '注文履歴 | EC Store', ko: '주문 내역 | EC Store' },
    '/orders/:id': { at: '/orders/345', ja: '注文履歴 | EC Store', ko: '주문 내역 | EC Store' },
    '/login': { ja: 'ログイン | EC Store', ko: '로그인 | EC Store' },
    '/signup': { ja: '新規登録 | EC Store', ko: '회원가입 | EC Store' },
}
/** The routes there are only with the Cognito sign-in. The pages of the account need a member, so they lead away here. */
const COGNITO_TITLES: Record<string, { at?: string; ja: string; ko: string }> = {
    '/login': TITLES['/login'],
    '/signup': TITLES['/signup'],
    '/auth/callback': { ja: 'ログイン | EC Store', ko: '로그인 | EC Store' },
    '/help/login-id': { ja: 'ログインIDをお忘れの方 | EC Store', ko: '로그인 ID를 잊으셨나요? | EC Store' },
    '/help/password': { ja: 'パスワードをお忘れの方 | EC Store', ko: '비밀번호를 잊으셨나요? | EC Store' },
}
const ACCOUNT_ROUTES = ['/mypage', '/mypage/email', '/mypage/password']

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

        expect(pageTitle('Mug')).toBe('Mug | EC Store')
        expect(pageTitle()).toBe('EC Store')
    })

    it('is that of the route, in the chosen language, without the number of an order', async () => {
        vi.stubEnv('VITE_AUTH_COGNITO_ENABLED', 'false')
        entries.set('store_access_token', 'token')
        entries.set('store_user', JSON.stringify({ id: 7, email: 'member@example.test', name: 'Member', role: 'USER' }))

        expect(await titlesOf(TITLES)).toEqual(TITLES)
    })

    it('is that of the route with the Cognito sign-in', async () => {
        vi.stubEnv('VITE_AUTH_COGNITO_ENABLED', 'true')
        vi.stubEnv('VITE_COGNITO_MANAGED_LOGIN_URL', 'https://demo.auth.ap-northeast-1.amazoncognito.com')
        vi.stubEnv('VITE_COGNITO_CLIENT_ID', 'storeclient')

        expect(await titlesOf(COGNITO_TITLES)).toEqual(COGNITO_TITLES)
    })

    it('is known here for every route of the app', () => {
        const app = readFileSync(join(process.cwd(), 'src/App.tsx'), 'utf8')
        const routes = [...app.matchAll(/<Route path="([^"]+)"/g)].map(([, path]) => path)

        expect(new Set(routes)).toEqual(new Set([...Object.keys(TITLES), ...Object.keys(COGNITO_TITLES), ...ACCOUNT_ROUTES]))
    })

    it('starts as that of the first page', () => {
        expect(readFileSync(join(process.cwd(), 'index.html'), 'utf8')).toContain(`<title>${TITLES['/'].ja}</title>`)
    })
})
