import { useState } from 'react'
import { Link, Navigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import type { CognitoSession } from '@ec/auth'
import AuthCard from '@/features/auth/components/AuthCard'
import { btn, errBox, form, link, links, steps, text } from '@/features/auth/components/authStyles'
import { cognitoMember } from '@/lib/cognitoAuth'

type Props = {
    session: CognitoSession
}

/**
 * Password change through the managed login reset (ADR-002, #145): this sign-in ends here, the
 * code and the new password go to Cognito only, and the Store never holds a token that can change
 * account settings.
 */
export default function PasswordChangePage({ session }: Props) {
    const { t, i18n } = useTranslation()
    const [leaving, setLeaving] = useState(false)
    const [failed, setFailed] = useState(false)
    // While leaving, the sign-in has already ended: stay here until the browser moves on.
    if (!leaving && !cognitoMember.get()) {
        return <Navigate to={`/login?returnTo=${encodeURIComponent('/mypage/password')}`} replace />
    }

    async function start() {
        setLeaving(true)
        setFailed(false)
        try {
            await session.resetPassword({ returnTo: '/mypage', lang: i18n.language })
        } catch {
            // Nothing was ended: the user is still signed in.
            setFailed(true)
            setLeaving(false)
        }
    }

    return (
        <AuthCard title={t('store.account.password.title')}>
            <div style={form}>
                <p style={text}>{t('store.account.password.lead')}</p>
                <ol style={steps}>
                    <li>{t('store.account.password.steps.signOut')}</li>
                    <li>{t('store.account.password.steps.code')}</li>
                    <li>{t('store.account.password.steps.signIn')}</li>
                </ol>
                <p style={text}>{t('store.account.password.note')}</p>
                <p style={text}>{t('store.account.password.otherDevices')}</p>
                {failed && <div role="alert" style={errBox}>{t('store.cognito.errors.startFailed')}</div>}
                <button type="button" onClick={() => void start()} disabled={leaving} style={btn(leaving)}>
                    {t('store.account.password.button')}
                </button>
            </div>
            <div style={links}><Link to="/mypage" style={link}>{t('store.account.back')}</Link></div>
        </AuthCard>
    )
}
