import { useEffect } from 'react'
import { BrowserRouter, Routes, Route, Navigate, useNavigate } from 'react-router-dom'
import AdminProductListPage from '@/features/products/pages/AdminProductListPage'
import AdminProductEditPage from '@/features/products/pages/AdminProductEditPage'
import AdminCategoryListPage from '@/features/categories/pages/AdminCategoryListPage'
import AdminCategoryEditPage from '@/features/categories/pages/AdminCategoryEditPage'
import AdminOrderListPage from '@/features/orders/pages/AdminOrderListPage'
import AdminOrderDetailPage from '@/features/orders/pages/AdminOrderDetailPage'
import LoginPage from '@/features/auth/pages/LoginPage'
import AuthCallbackPage from '@/features/auth/pages/AuthCallbackPage'
import { cognitoSession } from '@/lib/cognitoAuth'
import PrivateRoute from '@/components/PrivateRoute'
import AdminLayout from '@/components/AdminLayout'

function ProtectedLayout({ children }: { children: React.ReactNode }) {
    return (
        <PrivateRoute>
            <AdminLayout>{children}</AdminLayout>
        </PrivateRoute>
    )
}

/** Sends the administrator to sign in again when the Cognito session ends. */
function CognitoSessionWatcher() {
    const navigate = useNavigate()

    useEffect(() => cognitoSession?.subscribe((event) => {
        if (event !== 'expired') return
        const returnTo = `${window.location.pathname}${window.location.search}`
        navigate(`/login?reason=expired&returnTo=${encodeURIComponent(returnTo)}`, { replace: true })
    }), [navigate])

    return null
}

export default function App() {
    return (
        <BrowserRouter>
            <CognitoSessionWatcher />
            <Routes>
                <Route path="/login" element={<LoginPage />} />
                {cognitoSession && (
                    <Route path="/auth/callback" element={<AuthCallbackPage session={cognitoSession} />} />
                )}
                <Route path="/" element={<Navigate to="/products" replace />} />
                <Route path="/products" element={<ProtectedLayout><AdminProductListPage /></ProtectedLayout>} />
                <Route path="/products/new" element={<ProtectedLayout><AdminProductEditPage /></ProtectedLayout>} />
                <Route path="/products/:id/edit" element={<ProtectedLayout><AdminProductEditPage /></ProtectedLayout>} />
                <Route path="/categories" element={<ProtectedLayout><AdminCategoryListPage /></ProtectedLayout>} />
                <Route path="/categories/new" element={<ProtectedLayout><AdminCategoryEditPage /></ProtectedLayout>} />
                <Route path="/categories/:id/edit" element={<ProtectedLayout><AdminCategoryEditPage /></ProtectedLayout>} />
                <Route path="/orders" element={<ProtectedLayout><AdminOrderListPage /></ProtectedLayout>} />
                <Route path="/orders/:id" element={<ProtectedLayout><AdminOrderDetailPage /></ProtectedLayout>} />
            </Routes>
        </BrowserRouter>
    )
}
