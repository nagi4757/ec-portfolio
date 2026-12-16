import { Link } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import type { CognitoSession } from '@ec/auth'
import AuthCard from '@/features/auth/components/AuthCard'
import { btn, errBox, form, link, links, steps, text } from '@/features/auth/components/authStyles'
import { useManagedLogin } from '@/features/auth/components/useManagedLogin'

type Props = {
    session: CognitoSession
}

/** Sign-up through managed login: the account, the email code and its resend happen there. */
export default function CognitoSignUp({ session }: Props) {
    const { t } = useTranslation()
    const { start, starting, failed } = useManagedLogin(session)

    return (
        <AuthCard title={t('store.actions.signUp')}>
            <div style={form}>
                <p style={text}>{t('store.cognito.signUp.description')}</p>
                <ol style={steps}>
                    <li>{t('store.cognito.signUp.steps.account')}</li>
                    <li>{t('store.cognito.signUp.steps.code')}</li>
                    <li>{t('store.cognito.signUp.steps.mfa')}</li>
                    <li>{t('store.cognito.signUp.steps.profile')}</li>
                </ol>
                {failed && <div role="alert" style={errBox}>{t('store.cognito.errors.startFailed')}</div>}
                <button type="button" onClick={() => void start('signUp')} disabled={starting} style={btn(starting)}>
                    {t('store.cognito.signUp.button')}
                </button>
            </div>
            <div style={links}>
                <span>
                    {t('store.auth.haveAccount')}{' '}
                    <Link to="/login" style={link}>{t('actions.login')}</Link>
                </span>
            </div>
        </AuthCard>
    )
}
