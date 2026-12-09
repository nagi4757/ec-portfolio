import { Link } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import type { CognitoSession } from '@ec/auth'
import { btn, errBox, form, link, links, text } from '@/features/auth/components/authStyles'
import { useManagedLogin } from '@/features/auth/components/useManagedLogin'

type Props = {
    session: CognitoSession
    returnTo?: string
}

export default function CognitoSignIn({ session, returnTo }: Props) {
    const { t } = useTranslation()
    const { start, starting, failed } = useManagedLogin(session)

    return (
        <div style={form}>
            <p style={text}>{t('store.cognito.signIn.description')}</p>
            {failed && <div role="alert" style={errBox}>{t('store.cognito.errors.startFailed')}</div>}
            <button type="button" onClick={() => void start('signIn', returnTo)} disabled={starting} style={btn(starting)}>
                {t('store.cognito.signIn.button')}
            </button>
            <div style={links}>
                <Link to="/help/login-id" style={link}>{t('store.cognito.help.loginId.title')}</Link>
                <Link to="/help/password" style={link}>{t('store.cognito.help.password.title')}</Link>
            </div>
        </div>
    )
}
