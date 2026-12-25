import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import './cartLink.css'

/** Leads to the cart and shows how many products are in it. A narrow screen has room for the icon only. */
export default function CartLink({ totalQuantity }: { totalQuantity: number }) {
    const { t } = useTranslation()
    const name = t('store.navigation.cart')

    return (
        <Link
            to="/cart"
            className="cart-link"
            aria-label={totalQuantity > 0 ? t('store.navigation.cartWithProducts', { count: totalQuantity }) : name}
        >
            <svg
                aria-hidden="true"
                width="24"
                height="24"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.8"
                strokeLinecap="round"
                strokeLinejoin="round"
            >
                <circle cx="9.5" cy="20" r="1.3" />
                <circle cx="17.5" cy="20" r="1.3" />
                <path d="M2.5 3.5h2.7l2.6 12.1h10.6l2.1-8.6H6" />
            </svg>
            {totalQuantity > 0 && <span className="cart-count">{totalQuantity > 99 ? '99+' : totalQuantity}</span>}
            <span className="cart-name">{name}</span>
        </Link>
    )
}
