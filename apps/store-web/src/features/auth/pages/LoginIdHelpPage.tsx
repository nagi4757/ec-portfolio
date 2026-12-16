import { Link } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import AuthCard from '@/features/auth/components/AuthCard'
import { form, link, links, steps, text } from '@/features/auth/components/authStyles'

/**
 * The login ID is the email address. This page only explains that: it never
 * looks an account up or says whether an address is registered.
 */
export default function LoginIdHelpPage() {
    const { t } = useTranslation()

    return (
        <AuthCard title={t('store.cognito.help.loginId.title')}>
            <div style={form}>
                <p style={text}>{t('store.cognito.help.loginId.description')}</p>
                <ul style={steps}>
                    <li>{t('store.cognito.help.loginId.tryAddresses')}</li>
                    <li>{t('store.cognito.help.loginId.checkMail')}</li>
                    <li>{t('store.cognito.help.loginId.noLookup')}</li>
                    <li>{t('store.cognito.help.loginId.support')}</li>
                </ul>
            </div>
            <div style={links}>
                <Link to="/login" style={link}>{t('actions.login')}</Link>
                <Link to="/help/password" style={link}>{t('store.cognito.help.password.title')}</Link>
            </div>
        </AuthCard>
    )
}
