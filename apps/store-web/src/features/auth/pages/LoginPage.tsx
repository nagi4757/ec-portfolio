import { useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { authApi } from '@/features/auth/api'
import { authStore } from '@/lib/authStore'
import { ApiError } from '@/lib/api'
import { pageTitle, useTitle } from '@/lib/pageTitle'
import { useTranslation } from 'react-i18next'
import { safeReturnTo } from '@ec/auth'
import CognitoSignIn from '@/features/auth/components/CognitoSignIn'
import { infoBox, subTitle, text } from '@/features/auth/components/authStyles'
import { cognitoSession } from '@/lib/cognitoAuth'

export default function LoginPage() {
    const navigate = useNavigate()
    const { t } = useTranslation()
    useTitle(pageTitle(t('actions.login')))
    const [params] = useSearchParams()
    const [email, setEmail] = useState('')
    const [password, setPassword] = useState('')
    const [error, setError] = useState<string | null>(null)
    const [loading, setLoading] = useState(false)

    async function handleSubmit(e: React.FormEvent) {
        e.preventDefault()
        setError(null)
        setLoading(true)
        try {
            const res = await authApi.login({ email, password })
            authStore.save(res.accessToken, res.user)
            // Back to where the sign-in was asked for, as the Cognito callback does (#169).
            navigate(safeReturnTo(params.get('returnTo')), { replace: true })
        } catch (cause) {
            setError(cause instanceof ApiError && cause.status === 401
                ? 'store.auth.invalidCredentials'
                : 'store.auth.requestFailed')
        } finally {
            setLoading(false)
        }
    }

    return (
        <div style={wrap}>
            <div style={card}>
                <h1 style={title}>{t('actions.login')}</h1>
                {params.get('reason') === 'expired' && (
                    <div role="status" style={{ ...infoBox, marginBottom: 16 }}>{t('store.cognito.errors.sessionExpired')}</div>
                )}
                {cognitoSession && (
                    <>
                        <CognitoSignIn session={cognitoSession} returnTo={params.get('returnTo') ?? undefined} />
                        {/* Until existing members are linked (P3), they keep the legacy sign-in. */}
                        <h2 style={subTitle}>{t('store.cognito.signIn.legacyTitle')}</h2>
                        <p style={{ ...text, marginBottom: 12 }}>{t('store.cognito.signIn.legacyDescription')}</p>
                    </>
                )}
                <form onSubmit={handleSubmit} style={form}>
                    <label style={labelStyle}>
                        <span style={labelText}>{t('store.auth.email')}</span>
                        <input
                            type="email"
                            value={email}
                            onChange={(e) => setEmail(e.target.value)}
                            required
                            autoFocus
                            placeholder="example@email.com"
                            style={input}
                        />
                    </label>
                    <label style={labelStyle}>
                        <span style={labelText}>{t('store.auth.password')}</span>
                        <input
                            type="password"
                            autoComplete="current-password"
                            value={password}
                            onChange={(e) => setPassword(e.target.value)}
                            required
                            placeholder={t('store.auth.password')}
                            style={input}
                        />
                    </label>
                    {error && <div role="alert" style={errBox}>{t(error)}</div>}
                    <button type="submit" disabled={loading} style={btn(loading)}>
                        {loading ? t('store.auth.loggingIn') : t('actions.login')}
                    </button>
                </form>
                <div style={{ marginTop: 16, textAlign: 'center', fontSize: 14, color: '#555' }}>
                    {t('store.auth.noAccount')}{' '}
                    <Link to="/signup" style={{ color: '#2b6cb0', fontWeight: 600 }}>{t('store.actions.signUp')}</Link>
                </div>
            </div>
        </div>
    )
}

const wrap: React.CSSProperties = {
    display: 'flex', justifyContent: 'center', alignItems: 'center',
    minHeight: 'calc(100vh - 56px)', background: '#f7f8fa', padding: 24,
}
const card: React.CSSProperties = {
    background: '#fff', padding: '40px 36px', borderRadius: 12,
    boxShadow: '0 2px 12px rgba(0,0,0,0.08)', width: '100%', maxWidth: 400,
}
const title: React.CSSProperties = { margin: '0 0 28px', fontSize: 22, fontWeight: 700 }
const form: React.CSSProperties = { display: 'flex', flexDirection: 'column', gap: 16 }
const labelStyle: React.CSSProperties = { display: 'flex', flexDirection: 'column', gap: 6 }
const labelText: React.CSSProperties = { fontWeight: 500, fontSize: 14 }
const input: React.CSSProperties = {
    padding: '10px 12px', border: '1px solid #ddd', borderRadius: 6,
    fontSize: 14, outline: 'none',
}
const errBox: React.CSSProperties = {
    background: '#fff5f5', color: '#e53e3e', padding: '10px 12px',
    borderRadius: 6, fontSize: 14,
}
const btn = (disabled: boolean): React.CSSProperties => ({
    padding: '12px', background: disabled ? '#aaa' : '#2b6cb0',
    color: '#fff', border: 'none', borderRadius: 6,
    cursor: disabled ? 'not-allowed' : 'pointer',
    fontWeight: 600, fontSize: 15, marginTop: 4,
})
