import { useMemo, useState } from 'react'
import { Link, Navigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { ACCOUNT_SETTINGS_SCOPE, type CognitoSession } from '@ec/auth'
import { accountErrorMessage } from '@/features/account/accountErrors'
import { cognitoUserApi } from '@/features/account/cognitoUserApi'
import AuthCard from '@/features/auth/components/AuthCard'
import {
    btn, errBox, form, infoBox, input, labelStyle, labelText, link, links, text,
} from '@/features/auth/components/authStyles'
import { cognitoMember } from '@/lib/cognitoAuth'

type Props = {
    session: CognitoSession
}

// The user pool's password policy (Terraform): Cognito checks the rest.
const MIN_PASSWORD_LENGTH = 12

export default function PasswordChangePage({ session }: Props) {
    const { t } = useTranslation()
    const userApi = useMemo(() => cognitoUserApi(session.config.region, () => session.accessToken()), [session])
    const [current, setCurrent] = useState('')
    const [next, setNext] = useState('')
    const [confirm, setConfirm] = useState('')
    const [error, setError] = useState<string | null>(null)
    const [busy, setBusy] = useState(false)
    const [done, setDone] = useState(false)
    if (!cognitoMember.get()) return <Navigate to={`/login?returnTo=${encodeURIComponent('/mypage/password')}`} replace />

    if (!session.grantedScopes().includes(ACCOUNT_SETTINGS_SCOPE)) {
        return (
            <AuthCard title={t('store.account.password.title')}>
                <div role="status" style={infoBox}>{t('store.account.unavailable')}</div>
                <div style={links}>
                    <Link to="/help/password" style={link}>{t('store.cognito.help.password.title')}</Link>
                    <Link to="/mypage" style={link}>{t('store.account.back')}</Link>
                </div>
            </AuthCard>
        )
    }

    async function submit(e: React.FormEvent) {
        e.preventDefault()
        setError(null)
        if (next !== confirm) {
            setError('store.auth.passwordMismatch')
            return
        }
        if (next.length < MIN_PASSWORD_LENGTH) {
            setError('store.account.errors.passwordPolicy')
            return
        }
        setBusy(true)
        try {
            await userApi.changePassword(current, next)
            setDone(true)
        } catch (cause) {
            setError(accountErrorMessage(cause, { notAuthorized: 'store.account.errors.currentPasswordWrong' }))
        } finally {
            setBusy(false)
            setCurrent('')
            setNext('')
            setConfirm('')
        }
    }

    return (
        <AuthCard title={t('store.account.password.title')}>
            {done ? (
                <div role="status" style={infoBox}>{t('store.account.password.done')}</div>
            ) : (
                <form style={form} onSubmit={(e) => void submit(e)}>
                    <p style={text}>{t('store.account.password.policy')}</p>
                    <label style={labelStyle}>
                        <span style={labelText}>{t('store.account.password.current')}</span>
                        <input type="password" value={current} onChange={(e) => setCurrent(e.target.value)} required
                            autoFocus autoComplete="current-password" style={input} />
                    </label>
                    <label style={labelStyle}>
                        <span style={labelText}>{t('store.account.password.new')}</span>
                        <input type="password" value={next} onChange={(e) => setNext(e.target.value)} required
                            autoComplete="new-password" style={input} />
                    </label>
                    <label style={labelStyle}>
                        <span style={labelText}>{t('store.auth.passwordConfirm')}</span>
                        <input type="password" value={confirm} onChange={(e) => setConfirm(e.target.value)} required
                            autoComplete="new-password" style={input} />
                    </label>
                    {error && <div role="alert" style={errBox}>{t(error)}</div>}
                    <button type="submit" disabled={busy} style={btn(busy)}>{t('store.account.password.submit')}</button>
                </form>
            )}
            <div style={links}><Link to="/mypage" style={link}>{t('store.account.back')}</Link></div>
        </AuthCard>
    )
}
