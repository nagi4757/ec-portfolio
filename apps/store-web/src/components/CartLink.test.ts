import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { afterAll, describe, expect, it, vi } from 'vitest'

vi.stubGlobal('document', { documentElement: { lang: '' } })
const { default: i18n } = await import('@/i18n')
const { default: CartLink } = await import('@/components/CartLink')

function shown(totalQuantity: number) {
    const markup = renderToStaticMarkup(createElement(MemoryRouter, null, createElement(CartLink, { totalQuantity })))
    return {
        name: /<a [^>]*aria-label="([^"]*)"/.exec(markup)?.[1],
        count: /class="cart-count">([^<]*)</.exec(markup)?.[1],
        hiddenIcon: /<svg [^>]*aria-hidden="true"/.test(markup),
    }
}

describe('the link to the cart', () => {
    afterAll(() => vi.unstubAllGlobals())

    it.each([
        [0, undefined, 'カート', '장바구니'],
        [1, '1', 'カート、商品1点', '장바구니, 상품 1개'],
        [12, '12', 'カート、商品12点', '장바구니, 상품 12개'],
        [99, '99', 'カート、商品99点', '장바구니, 상품 99개'],
        [100, '99+', 'カート、商品100点', '장바구니, 상품 100개'],
    ])('with %i products shows %s and is named after them', async (totalQuantity, count, ja, ko) => {
        await i18n.changeLanguage('ja')
        expect(shown(totalQuantity)).toEqual({ name: ja, count, hiddenIcon: true })
        await i18n.changeLanguage('ko')
        expect(shown(totalQuantity)).toEqual({ name: ko, count, hiddenIcon: true })
    })
})
