import { useMemo, useState } from 'react'
import { Link, Navigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { ACCOUNT_SETTINGS_SCOPE, type CognitoSession } from '@ec/auth'
import { accountErrorMessage } from '@/features/account/accountErrors'
import { cognitoUserApi } from '@/features/account/cognitoUserApi'
import { authApi } from '@/features/auth/api'
import AuthCard from '@/features/auth/components/AuthCard'
import {
    btn, errBox, form, infoBox, input, labelStyle, labelText, link, links, secondaryBtn, text,
} from '@/features/auth/components/authStyles'
import { cognitoMember } from '@/lib/cognitoAuth'

type Props = {
    session: CognitoSession
}

type Step = 'address' | 'code' | 'sync' | 'done'

/**
 * Email change (ADR-002): Cognito sends a code to the new address and
 * changes the sign-in name only once the code is entered. The API then
 * copies the verified address to the member; the member ID and orders stay.
 */
export default function EmailChangePage({ session }: Props) {
    const { t } = useTranslation()
    const userApi = useMemo(() => cognitoUserApi(session.config.region, () => session.accessToken()), [session])
    const [step, setStep] = useState<Step>('address')
    const [email, setEmail] = useState('')
    const [code, setCode] = useState('')
    const [destination, setDestination] = useState<string | null>(null)
    const [notice, setNotice] = useState<string | null>(null)
    const [error, setError] = useState<string | null>(null)
    const [busy, setBusy] = useState(false)
    const member = cognitoMember.get()
    if (!member) return <Navigate to={`/login?returnTo=${encodeURIComponent('/mypage/email')}`} replace />

    async function run(action: () => Promise<void>, onError: (cause: unknown) => string = accountErrorMessage) {
        setError(null)
        setNotice(null)
        setBusy(true)
        try {
            await action()
        } catch (cause) {
            setError(onError(cause))
        } finally {
            setBusy(false)
        }
    }

    const syncEmail = () => run(async () => {
        setStep('sync')
        cognitoMember.set(await authApi.syncEmail())
        setStep('done')
    }, () => 'store.account.email.syncFailed')

    if (!session.grantedScopes().includes(ACCOUNT_SETTINGS_SCOPE)) {
        return (
            <AuthCard title={t('store.account.email.title')}>
                <div role="status" style={infoBox}>{t('store.account.unavailable')}</div>
                <div style={links}><Link to="/mypage" style={link}>{t('store.account.back')}</Link></div>
            </AuthCard>
        )
    }

    return (
        <AuthCard title={t('store.account.email.title')}>
            {step === 'address' && (
                <form style={form} onSubmit={(e) => {
                    e.preventDefault()
                    void run(async () => {
                        setDestination(await userApi.requestEmailChange(email.trim()))
                        setStep('code')
                    })
                }}>
                    <p style={text}>{t('store.account.email.description', { email: member.email })}</p>
                    <label style={labelStyle}>
                        <span style={labelText}>{t('store.account.email.newAddress')}</span>
                        <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoFocus
                            autoComplete="email" placeholder="example@email.com" style={input} />
                    </label>
                    {error && <div role="alert" style={errBox}>{t(error)}</div>}
                    <button type="submit" disabled={busy} style={btn(busy)}>{t('store.account.email.sendCode')}</button>
                </form>
            )}
            {step === 'code' && (
                <form style={form} onSubmit={(e) => {
                    e.preventDefault()
                    void run(async () => {
                        await userApi.verifyEmail(code.trim())
                        await syncEmail()
                    })
                }}>
                    <p style={text}>{t('store.account.email.codeSent', { destination: destination ?? '' })}</p>
                    <label style={labelStyle}>
                        <span style={labelText}>{t('store.account.email.code')}</span>
                        <input type="text" inputMode="numeric" value={code} onChange={(e) => setCode(e.target.value)}
                            required autoFocus autoComplete="one-time-code" style={input} />
                    </label>
                    {notice && <div role="status" style={infoBox}>{t(notice)}</div>}
                    {error && <div role="alert" style={errBox}>{t(error)}</div>}
                    <button type="submit" disabled={busy} style={btn(busy)}>{t('store.account.email.verify')}</button>
                    <button type="button" disabled={busy} style={secondaryBtn} onClick={() => void run(async () => {
                        setDestination(await userApi.resendEmailCode())
                        setNotice('store.account.email.codeResent')
                    })}>
                        {t('store.account.email.resend')}
                    </button>
                </form>
            )}
            {step === 'sync' && (
                <div style={form}>
                    {error ? <div role="alert" style={errBox}>{t(error)}</div> : <p style={text}>{t('store.auth.processing')}</p>}
                    {error && (
                        <button type="button" disabled={busy} style={btn(busy)} onClick={() => void syncEmail()}>
                            {t('store.account.email.retrySync')}
                        </button>
                    )}
                </div>
            )}
            {step === 'done' && (
                <div role="status" style={infoBox}>{t('store.account.email.done', { email: cognitoMember.get()?.email ?? '' })}</div>
            )}
            <div style={links}><Link to="/mypage" style={link}>{t('store.account.back')}</Link></div>
        </AuthCard>
    )
}
