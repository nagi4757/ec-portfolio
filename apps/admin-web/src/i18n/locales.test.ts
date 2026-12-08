import { readdirSync, readFileSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'
import { commonResources } from '@ec/i18n'
import { adminJa } from '@/i18n/locales/ja'
import { adminKo } from '@/i18n/locales/ko'

// Guards issue #117: every visible string comes from the ja/ko resources,
// both locales define the same keys, and no component hardcodes UI text.

const SOURCE_ROOT = join(process.cwd(), 'src')
const KEY_NAMESPACES = ['admin', 'actions', 'language']
// The brand name and the ID column header read the same in every locale.
const ALLOWED_JSX_TEXT = new Set(['EC Admin', 'ID'])
// Text between a closing '>' (not an arrow) and the next '<'. Code-like characters end
// the match so that a generic type followed by an expression is not taken for text.
const JSX_TEXT = /(?<![=-])>\s*([^<>{}()=;\s][^<>{}()=;]*?)\s*</g
const LOCALE_SCRIPT = /[぀-ヿ㐀-鿿가-힣ᄀ-ᇿ㄰-㆏]/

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

    it('flag hardcoded text when it is reintroduced', () => {
        const sample = withoutComments([
            '// 한국어 comment is ignored',
            '<h1>상품 목록</h1>',
            '<div>Loading...</div>',
            'const f = (): Promise<void> => undefined',
        ].join('\n'))

        expect(LOCALE_SCRIPT.test(sample.split('\n')[0])).toBe(false)
        expect(LOCALE_SCRIPT.test(sample.split('\n')[1])).toBe(true)
        expect([...sample.matchAll(JSX_TEXT)].map((m) => m[1]))
            .toEqual(['상품 목록', 'Loading...'])
    })
})
