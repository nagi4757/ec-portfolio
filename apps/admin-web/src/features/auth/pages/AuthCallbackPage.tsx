import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import type { CognitoSession } from '@ec/auth'
import { authApi } from '@/features/auth/api'
import { card, errorBox, page, secondaryButton, text } from '@/features/auth/components/adminAuthStyles'
import { ApiError, isApiErrorCode } from '@/lib/api'
import { cognitoMember } from '@/lib/cognitoAuth'
import { pageTitle, useTitle } from '@/lib/pageTitle'

type Props = {
    session: CognitoSession
}

type Step = { kind: 'processing' } | { kind: 'error'; message: string }

/**
 * The managed login callback of the Admin app. The member and its effective
 * role come from the API; anything but ADMIN (a customer, an unlinked user,
 * a member without the group or MFA) is not let in. No registration here.
 */
export default function AuthCallbackPage({ session }: Props) {
    const navigate = useNavigate()
    const { t } = useTranslation()
    useTitle(pageTitle(t('admin.auth.title')))
    const [callbackUrl] = useState(() => window.location.href)
    const [step, setStep] = useState<Step>({ kind: 'processing' })

    useEffect(() => {
        let active = true
        void (async () => {
            let returnTo: string
            try {
                ({ returnTo } = await session.completeSignIn(callbackUrl))
            } catch {
                if (active) setStep({ kind: 'error', message: 'admin.cognito.errors.callbackFailed' })
                return
            }
            if (!active) return
            window.history.replaceState(null, '', '/auth/callback')
            try {
                const user = await authApi.me()
                if (!active) return
                if (user.role !== 'ADMIN') {
                    setStep({ kind: 'error', message: 'admin.auth.adminRequired' })
                    return
                }
                cognitoMember.set(user)
                navigate(returnTo, { replace: true })
            } catch (error) {
                if (!active) return
                setStep({ kind: 'error', message: callbackError(error) })
            }
        })()
        return () => {
            active = false
        }
    }, [session, callbackUrl, navigate])

    return (
        <div style={page}>
            <div style={card}>
                <h1 style={{ margin: '0 0 24px', fontSize: '20px' }}>{t('admin.auth.title')}</h1>
                {step.kind === 'processing' ? (
                    <p style={text} role="status">{t('admin.auth.loginInProgress')}</p>
                ) : (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
                        <div role="alert" style={errorBox}>{t(step.message)}</div>
                        {session.isSignedIn() ? (
                            <button type="button" onClick={() => void session.signOut()} style={secondaryButton}>
                                {t('admin.cognito.signInAgain')}
                            </button>
                        ) : (
                            <Link to="/login">{t('admin.cognito.signInAgain')}</Link>
                        )}
                    </div>
                )}
            </div>
        </div>
    )
}

function callbackError(error: unknown): string {
    // An unlinked identity has no member, so it cannot be an administrator.
    if (isApiErrorCode(error, 'IDENTITY_NOT_LINKED')) return 'admin.auth.adminRequired'
    return error instanceof ApiError && error.status === 401
        ? 'admin.cognito.errors.sessionExpired'
        : 'admin.auth.requestFailed'
}
