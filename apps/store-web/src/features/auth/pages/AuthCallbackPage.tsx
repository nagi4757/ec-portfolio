import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import type { CognitoSession } from '@ec/auth'
import { authApi } from '@/features/auth/api'
import AuthCard from '@/features/auth/components/AuthCard'
import {
    btn, errBox, form, infoBox, input, labelStyle, labelText, link, links, secondaryBtn, text,
} from '@/features/auth/components/authStyles'
import { ApiError, isApiErrorCode } from '@/lib/api'
import { cognitoMember } from '@/lib/cognitoAuth'

type Props = {
    session: CognitoSession
}

type Step =
    | { kind: 'processing' }
    | { kind: 'profile'; returnTo: string }
    | { kind: 'done'; title: string; message: string; returnTo: string }
    | { kind: 'error'; message: string }

const NAME_MAX_LENGTH = 100

/**
 * The managed login callback: exchanges the code, then finds the member. A
 * Cognito user with no member yet completes the registration here (a name;
 * the address comes from Cognito through the API, never from this page).
 */
export default function AuthCallbackPage({ session }: Props) {
    const navigate = useNavigate()
    const { t } = useTranslation()
    const [callbackUrl] = useState(() => window.location.href)
    const [step, setStep] = useState<Step>({ kind: 'processing' })
    const [name, setName] = useState('')
    const [formError, setFormError] = useState<string | null>(null)
    const [submitting, setSubmitting] = useState(false)

    useEffect(() => {
        let active = true
        void (async () => {
            let returnTo: string
            let flow: string
            try {
                ({ returnTo, flow } = await session.completeSignIn(callbackUrl))
            } catch {
                if (active) setStep({ kind: 'error', message: 'store.cognito.errors.callbackFailed' })
                return
            }
            if (!active) return
            // The code and state are spent; keep them out of the address bar and history.
            window.history.replaceState(null, '', '/auth/callback')
            try {
                cognitoMember.set(await authApi.me())
                if (!active) return
                if (flow === 'forgotPassword') {
                    setStep({
                        kind: 'done',
                        title: 'store.cognito.callback.passwordResetTitle',
                        message: 'store.cognito.callback.passwordReset',
                        returnTo,
                    })
                } else {
                    navigate(returnTo, { replace: true })
                }
            } catch (error) {
                if (!active) return
                setStep(isApiErrorCode(error, 'IDENTITY_NOT_LINKED')
                    ? { kind: 'profile', returnTo }
                    : { kind: 'error', message: callbackError(error) })
            }
        })()
        return () => {
            active = false
        }
    }, [session, callbackUrl, navigate])

    async function register(e: React.FormEvent, returnTo: string) {
        e.preventDefault()
        setFormError(null)
        setSubmitting(true)
        try {
            cognitoMember.set(await authApi.register({ name: name.trim() }))
            setStep({
                kind: 'done',
                title: 'store.cognito.callback.registeredTitle',
                message: 'store.cognito.callback.registered',
                returnTo,
            })
        } catch (error) {
            const message = registrationError(error)
            if (message.final) setStep({ kind: 'error', message: message.key })
            else setFormError(message.key)
        } finally {
            setSubmitting(false)
        }
    }

    if (step.kind === 'processing') {
        return (
            <AuthCard title={t('actions.login')}>
                <p style={text} role="status">{t('store.cognito.callback.processing')}</p>
            </AuthCard>
        )
    }

    if (step.kind === 'profile') {
        return (
            <AuthCard title={t('store.cognito.callback.profileTitle')}>
                <form onSubmit={(e) => void register(e, step.returnTo)} style={form}>
                    <p style={text}>{t('store.cognito.callback.profileDescription')}</p>
                    <label style={labelStyle}>
                        <span style={labelText}>{t('store.auth.name')}</span>
                        <input
                            type="text"
                            value={name}
                            onChange={(e) => setName(e.target.value)}
                            required
                            maxLength={NAME_MAX_LENGTH}
                            autoFocus
                            autoComplete="name"
                            placeholder={t('store.auth.namePlaceholder')}
                            style={input}
                        />
                    </label>
                    {formError && <div role="alert" style={errBox}>{t(formError)}</div>}
                    <button type="submit" disabled={submitting || !name.trim()} style={btn(submitting || !name.trim())}>
                        {submitting ? t('store.auth.processing') : t('store.cognito.callback.register')}
                    </button>
                </form>
            </AuthCard>
        )
    }

    if (step.kind === 'done') {
        return (
            <AuthCard title={t(step.title)}>
                <div style={form}>
                    <div role="status" style={infoBox}>{t(step.message)}</div>
                    <button type="button" onClick={() => navigate(step.returnTo, { replace: true })} style={btn(false)}>
                        {t('store.common.continueShopping')}
                    </button>
                </div>
            </AuthCard>
        )
    }

    return (
        <AuthCard title={t('actions.login')}>
            <div style={form}>
                <div role="alert" style={errBox}>{t(step.message)}</div>
                {session.isSignedIn() && (
                    <button type="button" onClick={() => void session.signOut()} style={secondaryBtn}>
                        {t('actions.logout')}
                    </button>
                )}
            </div>
            <div style={links}>
                <Link to="/login" style={link}>{t('store.common.goToLogin')}</Link>
            </div>
        </AuthCard>
    )
}

function callbackError(error: unknown): string {
    return error instanceof ApiError && error.status === 401
        ? 'store.cognito.errors.sessionExpired'
        : 'store.cognito.errors.requestFailed'
}

function registrationError(error: unknown): { key: string; final: boolean } {
    if (isApiErrorCode(error, 'EMAIL_ALREADY_EXISTS')) return { key: 'store.cognito.errors.emailInUse', final: true }
    if (isApiErrorCode(error, 'EMAIL_NOT_VERIFIED')) return { key: 'store.cognito.errors.emailNotVerified', final: true }
    if (error instanceof ApiError && error.status === 401) return { key: 'store.cognito.errors.sessionExpired', final: true }
    if (isApiErrorCode(error, 'IDENTITY_PROVIDER_UNAVAILABLE')) return { key: 'store.cognito.errors.unavailable', final: false }
    if (error instanceof ApiError && error.status === 400) return { key: 'store.auth.invalidInput', final: false }
    return { key: 'store.cognito.errors.requestFailed', final: false }
}
