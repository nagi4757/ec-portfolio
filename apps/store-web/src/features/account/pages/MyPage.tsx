import { useState } from 'react'
import { Link, Navigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import type { CognitoSession } from '@ec/auth'
import AuthCard from '@/features/auth/components/AuthCard'
import { definition, form, link, links, secondaryBtn } from '@/features/auth/components/authStyles'
import { cognitoMember } from '@/lib/cognitoAuth'

type Props = {
    session: CognitoSession
}

export default function MyPage({ session }: Props) {
    const { t } = useTranslation()
    const [signingOut, setSigningOut] = useState(false)
    const member = cognitoMember.get()
    if (!member) return <Navigate to={`/login?returnTo=${encodeURIComponent('/mypage')}`} replace />

    function signOut() {
        setSigningOut(true)
        void session.signOut()
    }

    return (
        <AuthCard title={t('store.account.title')}>
            <div style={form}>
                <dl style={definition}>
                    <dt>{t('store.auth.name')}</dt>
                    <dd style={{ margin: 0 }}>{member.name}</dd>
                    <dt>{t('store.account.loginId')}</dt>
                    <dd style={{ margin: 0 }}>{member.email}</dd>
                </dl>
                <div style={links}>
                    <Link to="/mypage/email" style={link}>{t('store.account.email.title')}</Link>
                    <Link to="/mypage/password" style={link}>{t('store.account.password.title')}</Link>
                    <Link to="/orders" style={link}>{t('store.navigation.myOrders')}</Link>
                </div>
                <button type="button" onClick={signOut} disabled={signingOut} style={secondaryBtn}>
                    {t('actions.logout')}
                </button>
            </div>
        </AuthCard>
    )
}
