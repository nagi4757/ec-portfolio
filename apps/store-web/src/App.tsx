import { BrowserRouter, Routes, Route, Link, useLocation, useNavigate } from 'react-router-dom';
import ProductListPage from '@/features/products/pages/ProductListPage';
import ProductDetailPage from '@/features/products/pages/ProductDetailPage';
import LoginPage from '@/features/auth/pages/LoginPage';
import SignUpPage from '@/features/auth/pages/SignUpPage';
import AuthCallbackPage from '@/features/auth/pages/AuthCallbackPage';
import LoginIdHelpPage from '@/features/auth/pages/LoginIdHelpPage';
import PasswordHelpPage from '@/features/auth/pages/PasswordHelpPage';
import MyPage from '@/features/account/pages/MyPage';
import EmailChangePage from '@/features/account/pages/EmailChangePage';
import PasswordChangePage from '@/features/account/pages/PasswordChangePage';
import CartPage from '@/features/cart/pages/CartPage';
import CheckoutPage from '@/features/orders/pages/CheckoutPage';
import PayjpPaymentPage from '@/features/checkout/pages/PayjpPaymentPage';
import OrderListPage from '@/features/orders/pages/OrderListPage';
import OrderDetailPage from '@/features/orders/pages/OrderDetailPage';
import { CartAPI } from '@/features/cart/api';
import { forgetCheckoutState } from '@/features/checkout/payjp/openPayment';
import { authStore } from '@/lib/authStore';
import { cartStore } from '@/lib/cartStore';
import { cognitoMember, cognitoSession } from '@/lib/cognitoAuth';
import LanguageSwitcher from '@/components/LanguageSwitcher';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';

function Header() {
    const navigate = useNavigate();
    const location = useLocation();
    const { t } = useTranslation();
    const [totalQuantity, setTotalQuantity] = useState(cartStore.getTotalQuantity());

    const user = authStore.getUser();

    useEffect(() => {
        return cartStore.subscribe(setTotalQuantity);
    }, []);

    // Every tab shares the legacy sign-in, and only another tab's change fires `storage`:
    // render again, so the previous member's name does not stay here (#192).
    const [, setOtherTabChanges] = useState(0);
    useEffect(() => {
        const changed = () => setOtherTabChanges((count) => count + 1);
        window.addEventListener('storage', changed);
        return () => window.removeEventListener('storage', changed);
    }, []);

    useEffect(() => {
        if (!authStore.isLoggedIn()) {
            cartStore.setTotalQuantity(0);
            return;
        }
        if (location.pathname === '/cart' || location.pathname === '/checkout') return;

        CartAPI.get()
            .then((data) => cartStore.setTotalQuantity(data.totalQuantity))
            .catch(() => {
                // 장바구니 조회 실패 시 기존 배지 값을 유지한다.
            });
    }, [location.pathname, user?.id]);

    function handleLogout() {
        cartStore.setTotalQuantity(0);
        // The next customer of this tab must not continue this customer's checkout.
        forgetCheckoutState();
        // A Cognito sign-out leaves for the managed login logout and comes back to '/'.
        void authStore.signOut();
        navigate('/', { replace: true });
    }

    return (
        <header style={hdr}>
            <Link to="/" style={brand}>EC Store</Link>
            <nav style={nav}>
                <Link to="/cart" style={{ ...navLink, position: 'relative', paddingRight: totalQuantity > 0 ? 20 : undefined }}>
                    {t('store.navigation.cart')}
                    {totalQuantity > 0 && (
                        <span style={badge}>{totalQuantity > 99 ? '99+' : totalQuantity}</span>
                    )}
                </Link>
                {user && (
                    <Link to="/orders" style={navLink}>{t('store.navigation.myOrders')}</Link>
                )}
                {cognitoMember.get() && (
                    <Link to="/mypage" style={navLink}>{t('store.account.title')}</Link>
                )}
                {user ? (
                    <>
                        <span style={userName}>{t('store.navigation.signedInUser', { name: user.name })}</span>
                        <button onClick={handleLogout} style={navBtn}>{t('actions.logout')}</button>
                    </>
                ) : (
                    <>
                        <Link to="/login" style={navLink}>{t('actions.login')}</Link>
                        <Link to="/signup" style={{ ...navLink, ...signUpLink }}>{t('store.actions.signUp')}</Link>
                    </>
                )}
                <LanguageSwitcher />
            </nav>
        </header>
    );
}

/** Sends the user to sign in again when the Cognito session ends (refresh failed or the API refused the token). */
function CognitoSessionWatcher() {
    const navigate = useNavigate();

    useEffect(() => cognitoSession?.subscribe((event) => {
        if (event !== 'expired') return;
        cartStore.setTotalQuantity(0);
        const returnTo = `${window.location.pathname}${window.location.search}`;
        navigate(`/login?reason=expired&returnTo=${encodeURIComponent(returnTo)}`, { replace: true });
    }), [navigate]);

    return null;
}

export default function App() {
    return (
        <BrowserRouter>
            <CognitoSessionWatcher />
            <Header />
            <Routes>
                <Route path="/" element={<ProductListPage />} />
                <Route path="/products/:id" element={<ProductDetailPage />} />
                <Route path="/cart" element={<CartPage />} />
                <Route path="/checkout" element={<CheckoutPage />} />
                <Route path="/checkout/payment/:orderId" element={<PayjpPaymentPage />} />
                <Route path="/checkout/payment/:orderId/return" element={<PayjpPaymentPage returned />} />
                <Route path="/orders" element={<OrderListPage />} />
                <Route path="/orders/:id" element={<OrderDetailPage />} />
                <Route path="/login" element={<LoginPage />} />
                <Route path="/signup" element={<SignUpPage />} />
                {cognitoSession && (
                    <>
                        <Route path="/auth/callback" element={<AuthCallbackPage session={cognitoSession} />} />
                        <Route path="/help/login-id" element={<LoginIdHelpPage />} />
                        <Route path="/help/password" element={<PasswordHelpPage session={cognitoSession} />} />
                        <Route path="/mypage" element={<MyPage session={cognitoSession} />} />
                        <Route path="/mypage/email" element={<EmailChangePage session={cognitoSession} />} />
                        <Route path="/mypage/password" element={<PasswordChangePage session={cognitoSession} />} />
                    </>
                )}
            </Routes>
        </BrowserRouter>
    );
}

const hdr: React.CSSProperties = {
    minHeight: 56,
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    flexWrap: 'wrap',
    gap: 10,
    padding: '10px clamp(12px, 4vw, 24px)',
    borderBottom: '1px solid #e5e7eb',
    background: '#fff',
    position: 'sticky', top: 0, zIndex: 10,
};
const brand: React.CSSProperties = { textDecoration: 'none', color: '#111', fontWeight: 700, fontSize: 17 };
const nav: React.CSSProperties = { display: 'flex', alignItems: 'center', gap: 12, fontSize: 14, flexWrap: 'wrap' };
const navLink: React.CSSProperties = { textDecoration: 'none', color: '#334155', fontWeight: 500 };
const userName: React.CSSProperties = { color: '#475569', fontSize: 13, maxWidth: 140, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' };
const signUpLink: React.CSSProperties = { background: '#2b6cb0', color: '#fff', padding: '6px 12px', borderRadius: 6 };
const badge: React.CSSProperties = {
    position: 'absolute',
    top: -8,
    right: -12,
    minWidth: 18,
    height: 18,
    padding: '0 5px',
    borderRadius: 9999,
    background: '#e53e3e',
    color: '#fff',
    fontSize: 11,
    fontWeight: 700,
    display: 'inline-flex',
    alignItems: 'center',
    justifyContent: 'center',
    lineHeight: 1,
    boxSizing: 'border-box',
};
const navBtn: React.CSSProperties = {
    background: '#fff', border: '1px solid #d1d5db', borderRadius: 6,
    padding: '5px 10px', cursor: 'pointer', fontSize: 13, color: '#475569',
};
