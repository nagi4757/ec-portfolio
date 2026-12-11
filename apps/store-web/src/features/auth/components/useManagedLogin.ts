import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { CognitoSession, SignInScreen } from '@ec/auth'

/** Starts a managed login page in the Store's current language. */
export function useManagedLogin(session: CognitoSession) {
    const { i18n } = useTranslation()
    const [starting, setStarting] = useState(false)
    const [failed, setFailed] = useState(false)

    async function start(screen: SignInScreen, returnTo?: string) {
        setStarting(true)
        setFailed(false)
        try {
            await session.signIn({ screen, returnTo, lang: i18n.language })
        } catch {
            setFailed(true)
            setStarting(false)
        }
    }

    return { start, starting, failed }
}
