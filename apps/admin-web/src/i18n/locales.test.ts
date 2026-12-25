import { readdirSync, readFileSync } from 'node:fs'
import { join, relative } from 'node:path'
import i18next from 'i18next'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { commonResources, formatDateTime } from '@ec/i18n'
import { adminJa } from '@/i18n/locales/ja'
import { adminKo } from '@/i18n/locales/ko'

// Guards issue #117: every visible string comes from the ja/ko resources,
// both locales define the same keys, and no component hardcodes UI text.

const SOURCE_ROOT = join(process.cwd(), 'src')
const KEY_NAMESPACES = ['admin', 'actions', 'language', 'money', 'address']
// The brand name and the ID column header read the same in every locale.
const ALLOWED_JSX_TEXT = new Set(['EC Admin', 'ID'])
// Text between a closing '>' (not an arrow) and the next '<'. Code-like characters end
// the match so that a generic type followed by an expression is not taken for text.
const JSX_TEXT = /(?<![=-])>\s*([^<>{}()=;\s][^<>{}()=;]*?)\s*</g
// Includes the CJK symbols block, so a hardcoded postal mark (〒) is caught too.
const LOCALE_SCRIPT = /[\u3000-\u303f぀-ヿ㐀-鿿가-힣ᄀ-ᇿ㄰-㆏]/

const bundles = {
    ja: { ...commonResources.ja, ...adminJa },
    ko: { ...commonResources.ko, ...adminKo },
}

function flatten(node: unknown, prefix = ''): Map<string, unknown> {
    const entries = new Map<string, unknown>()
    if (node && typeof node === 'object') {
        for (const [key, child] of Object.entries(node)) {
            for (const [path, leaf] of flatten(child, prefix ? `${prefix}.${key}` : key)) {
                entries.set(path, leaf)
            }
        }
    } else {
        entries.set(prefix, node)
    }
    return entries
}

async function translator(locale: keyof typeof bundles) {
    const instance = i18next.createInstance()
    await instance.init({
        resources: { [locale]: { translation: bundles[locale] } },
        lng: locale,
        interpolation: { escapeValue: false },
    })
    return instance.t
}

function placeholders(text: unknown): string[] {
    return [...String(text).matchAll(/\{\{\s*(\w+)/g)].map((match) => match[1]).sort()
}

function sourceFiles(dir: string = SOURCE_ROOT): string[] {
    return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
        const path = join(dir, entry.name)
        if (entry.isDirectory()) return sourceFiles(path)
        const isSource = /\.tsx?$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name)
        const isLocale = relative(SOURCE_ROOT, path).startsWith(join('i18n', 'locales'))
        return isSource && !isLocale ? [path] : []
    })
}

function withoutComments(source: string): string {
    return source
        .replace(/\/\*[\s\S]*?\*\//g, '')
        .replace(/(^|[^:'"`])\/\/.*$/gm, '$1')
}

const flat = { ja: flatten(bundles.ja), ko: flatten(bundles.ko) }
const files = sourceFiles().map((path) => ({
    name: relative(SOURCE_ROOT, path),
    code: withoutComments(readFileSync(path, 'utf8')),
}))

describe('admin translation resources', () => {
    it('define the same keys in ja and ko', () => {
        expect([...flat.ko.keys()].sort()).toEqual([...flat.ja.keys()].sort())
    })

    it('have a non-empty text for every key', () => {
        for (const locale of ['ja', 'ko'] as const) {
            for (const [key, text] of flat[locale]) {
                expect(typeof text === 'string' && text.trim() !== '', `${locale}: ${key}`).toBe(true)
            }
        }
    })

    it('use the same placeholders in ja and ko', () => {
        for (const [key, text] of flat.ja) {
            expect(placeholders(flat.ko.get(key)), key).toEqual(placeholders(text))
        }
    })

    it('define every key the source refers to', () => {
        const keyPattern = new RegExp(`['"\`]((?:${KEY_NAMESPACES.join('|')})\\.[\\w.]+)['"\`]`, 'g')
        const used = files.flatMap(({ name, code }) =>
            [...code.matchAll(keyPattern)].map((match) => ({ name, key: match[1] })))

        expect(used.length).toBeGreaterThan(0)
        for (const { name, key } of used) {
            expect(typeof flat.ja.get(key), `${name}: ${key}`).toBe('string')
            expect(typeof flat.ko.get(key), `${name}: ${key}`).toBe('string')
        }
    })
})

// Guards issue #133: an amount reads in the currency it is in, whatever the reader's
// language. The store sells in yen only (the API's CHECKOUT_CURRENCY).
describe('amount and postal code formats', () => {
    it('show yen amounts in yen in every locale', async () => {
        expect((await translator('ja'))('money.JPY', { amount: 1200 })).toBe('1,200円')
        expect((await translator('ko'))('money.JPY', { amount: 1200 })).toBe('1,200엔')
    })

    it('format the postal code for each locale', async () => {
        expect((await translator('ja'))('address.postalCode', { postalCode: '920-0000' })).toBe('〒920-0000')
        expect((await translator('ko'))('address.postalCode', { postalCode: '920-0000' })).toBe('우편번호 920-0000')
    })

    it('format amounts only under money.<currency code>', () => {
        for (const locale of ['ja', 'ko'] as const) {
            const amountKeys = [...flat[locale]]
                .filter(([, text]) => /\{\{\s*amount\s*,\s*number/.test(String(text)))
                .map(([key]) => key)
            expect(amountKeys.length, locale).toBeGreaterThan(0)
            for (const key of amountKeys) {
                expect(key, `${locale}: ${key}`).toMatch(/^money\.[A-Z]{3}$/)
            }
        }
    })
})

// Guards issue #231, the time shown on the order screens: the API writes UTC without a zone, the
// screens read in Japan time, and the zone of the computer they run on changes nothing.
describe('time format', () => {
    const originalZone = process.env.TZ

    afterEach(() => {
        if (originalZone === undefined) delete process.env.TZ
        else process.env.TZ = originalZone
    })

    it.each([
        ['a time without a zone, as UTC', '2026-12-23 14:26:08', '2026-12-23 23:26:08'],
        ['a time without a zone, over midnight', '2026-12-31 15:00:00', '2027-01-01 00:00:00'],
        ['a time without a zone, in the ISO form', '2026-12-23T14:26:08.123456', '2026-12-23 23:26:08'],
        ['a time in UTC', '2026-12-23T14:26:08Z', '2026-12-23 23:26:08'],
        ['a time in Japan time', '2026-12-23T23:26:08+09:00', '2026-12-23 23:26:08'],
        ['a time in another zone', '2026-12-23T09:26:08.5-0500', '2026-12-23 23:26:08'],
    ])('shows %s', async (_, value, shown) => {
        for (const [zone, offset] of [['UTC', 0], ['Asia/Tokyo', -540], ['America/New_York', 300]] as const) {
            process.env.TZ = zone
            expect(new Date('2026-12-23T00:00:00Z').getTimezoneOffset(), zone).toBe(offset)
            // Loaded again, as a formatter keeps the zone it was made in.
            vi.resetModules()
            const loaded = await import('@ec/i18n')
            expect(loaded.formatDateTime(value), zone).toBe(shown)
        }
    })

    it('shows a dash without a time, and a value it cannot read as it came', () => {
        expect(formatDateTime(null)).toBe('-')
        for (const value of ['2026-12-23', '2026-13-23 14:26:08', 'yesterday']) {
            expect(formatDateTime(value)).toBe(value)
        }
    })

    it('is used wherever a component shows an order time', () => {
        const shown = files.filter(({ name }) => name.endsWith('.tsx'))
            .flatMap(({ name, code }) => [...code.matchAll(/(\w+\()?\w+\.createdAt/g)].map((match) => ({ name, call: match[1] })))

        expect(shown.length).toBeGreaterThan(0)
        expect(shown.filter(({ call }) => call !== 'formatDateTime(')).toEqual([])
    })
})

describe('admin components', () => {
    it('contain no hardcoded Japanese or Korean text', () => {
        const offending = files.flatMap(({ name, code }) =>
            code.split('\n')
                .map((line, index) => ({ line, index }))
                .filter(({ line }) => LOCALE_SCRIPT.test(line))
                .map(({ line, index }) => `${name}:${index + 1}: ${line.trim()}`))

        expect(offending).toEqual([])
    })

    it('contain no hardcoded English text between JSX tags', () => {
        const offending = files.filter(({ name }) => name.endsWith('.tsx')).flatMap(({ name, code }) =>
            [...code.matchAll(JSX_TEXT)]
                .map((match) => match[1])
                .filter((text) => /[A-Za-z]/.test(text) && !ALLOWED_JSX_TEXT.has(text))
                .map((text) => `${name}: ${text}`))

        expect(offending).toEqual([])
    })

    it('contain no hardcoded English placeholder, title, label or alt text', () => {
        const offending = files.filter(({ name }) => name.endsWith('.tsx')).flatMap(({ name, code }) =>
            [...code.matchAll(/\b(?:placeholder|title|aria-label|alt)="([^"]*)"/g)]
                .map((match) => match[1])
                // A format example such as an email address reads the same in every locale.
                .filter((text) => /[A-Za-z]/.test(text) && !/^[^\s@]+@[^\s@]+$/.test(text))
                .map((text) => `${name}: ${text}`))

        expect(offending).toEqual([])
    })

    it('format amounts through the money resources, not the browser locale', () => {
        const offending = files.filter(({ code }) => /\.toLocaleString\(/.test(code)).map(({ name }) => name)

        expect(offending).toEqual([])
    })

    it('flag hardcoded text when it is reintroduced', () => {
        const sample = withoutComments([
            '// 한국어 comment is ignored',
            '<h1>상품 목록</h1>',
            '<div>Loading...</div>',
            'const f = (): Promise<void> => undefined',
        ].join('\n'))

        expect(LOCALE_SCRIPT.test(sample.split('\n')[0])).toBe(false)
        expect(LOCALE_SCRIPT.test(sample.split('\n')[1])).toBe(true)
        expect(LOCALE_SCRIPT.test('<div>〒{postalCode}</div>')).toBe(true)
        expect([...sample.matchAll(JSX_TEXT)].map((m) => m[1]))
            .toEqual(['상품 목록', 'Loading...'])
    })
})
