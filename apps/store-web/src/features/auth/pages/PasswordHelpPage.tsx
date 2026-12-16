import { Link } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import type { CognitoSession } from '@ec/auth'
import AuthCard from '@/features/auth/components/AuthCard'
import { btn, errBox, form, link, links, steps, text } from '@/features/auth/components/authStyles'
import { useManagedLogin } from '@/features/auth/components/useManagedLogin'

type Props = {
    session: CognitoSession
}

/** The reset itself (code, new password) happens on managed login. */
export default function PasswordHelpPage({ session }: Props) {
    const { t } = useTranslation()
    const { start, starting, failed } = useManagedLogin(session)

    return (
        <AuthCard title={t('store.cognito.help.password.title')}>
            <div style={form}>
                <ol style={steps}>
                    <li>{t('store.cognito.help.password.steps.email')}</li>
                    <li>{t('store.cognito.help.password.steps.code')}</li>
                    <li>{t('store.cognito.help.password.steps.signIn')}</li>
                </ol>
                <p style={text}>{t('store.cognito.help.password.note')}</p>
                {failed && <div role="alert" style={errBox}>{t('store.cognito.errors.startFailed')}</div>}
                <button type="button" onClick={() => void start('forgotPassword')} disabled={starting} style={btn(starting)}>
                    {t('store.cognito.help.password.button')}
                </button>
            </div>
            <div style={links}>
                <Link to="/login" style={link}>{t('actions.login')}</Link>
                <Link to="/help/login-id" style={link}>{t('store.cognito.help.loginId.title')}</Link>
            </div>
        </AuthCard>
    )
}
