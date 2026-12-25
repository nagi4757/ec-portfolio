import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import type { CognitoSession } from '@ec/auth'
import LanguageSwitcher from '@/components/LanguageSwitcher'
import { button, card, errorBox, infoBox, page, text } from '@/features/auth/components/adminAuthStyles'
import { pageTitle, useTitle } from '@/lib/pageTitle'

type Props = {
    session: CognitoSession
}

/** Sign-in only: the Admin app offers no sign-up (ADR-002). */
export default function CognitoAdminSignIn({ session }: Props) {
    const { t, i18n } = useTranslation()
    useTitle(pageTitle(t('admin.auth.title')))
    const [params] = useSearchParams()
    const [starting, setStarting] = useState(false)
    const [failed, setFailed] = useState(false)

    async function start() {
        setStarting(true)
        setFailed(false)
        try {
            await session.signIn({ returnTo: params.get('returnTo') ?? undefined, lang: i18n.language })
        } catch {
            setFailed(true)
            setStarting(false)
        }
    }

    return (
        <div style={page}>
            <div style={{ position: 'absolute', top: 16, right: 16 }}>
                <LanguageSwitcher />
            </div>
            <div style={card}>
                <h1 style={{ margin: '0 0 24px', fontSize: '20px' }}>{t('admin.auth.title')}</h1>
                <div style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
                    {params.get('reason') === 'expired' && (
                        <div role="status" style={infoBox}>{t('admin.cognito.errors.sessionExpired')}</div>
                    )}
                    <p style={text}>{t('admin.cognito.signIn.description')}</p>
                    {failed && <div role="alert" style={errorBox}>{t('admin.cognito.errors.startFailed')}</div>}
                    <button type="button" onClick={() => void start()} disabled={starting} style={button(starting)}>
                        {t('admin.cognito.signIn.button')}
                    </button>
                </div>
            </div>
        </div>
    )
}
