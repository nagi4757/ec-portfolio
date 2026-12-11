import type { ReactNode } from 'react'
import { card, title as titleStyle, wrap } from '@/features/auth/components/authStyles'

type Props = {
    title: string
    children: ReactNode
}

export default function AuthCard({ title, children }: Props) {
    return (
        <div style={wrap}>
            <div style={card}>
                <h1 style={titleStyle}>{title}</h1>
                {children}
            </div>
        </div>
    )
}
