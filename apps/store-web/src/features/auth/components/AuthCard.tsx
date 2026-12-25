import type { ReactNode } from 'react'
import { card, title as titleStyle, wrap } from '@/features/auth/components/authStyles'
import { pageTitle, useTitle } from '@/lib/pageTitle'

type Props = {
    /** Of the card, which is the whole page, and of the tab. */
    title: string
    children: ReactNode
}

export default function AuthCard({ title, children }: Props) {
    useTitle(pageTitle(title))
    return (
        <div style={wrap}>
            <div style={card}>
                <h1 style={titleStyle}>{title}</h1>
                {children}
            </div>
        </div>
    )
}
