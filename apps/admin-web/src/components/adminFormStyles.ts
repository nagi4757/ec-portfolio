import type { CSSProperties } from 'react'
import { card } from '@/components/adminStyles'

// The create and edit screens of products and categories: one white card with the
// fields, then the buttons.

export const formPage: CSSProperties = { padding: 'clamp(12px, 4vw, 24px)', maxWidth: 720, margin: '0 auto' }

export const formCard: CSSProperties = { ...card, display: 'grid', gap: 16, marginTop: 16, padding: 20 }

/** Two short fields next to each other, or one above the other on a narrow screen. */
export const fieldPair: CSSProperties = {
    display: 'grid',
    gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))',
    gap: 16,
}

export const fieldLabel: CSSProperties = { marginBottom: 6, fontSize: 13, fontWeight: 600, color: '#555' }

export const field: CSSProperties = {
    display: 'block',
    width: '100%',
    padding: '8px 10px',
    border: '1px solid #d1d5db',
    borderRadius: 6,
    background: '#fff',
}

export const textArea: CSSProperties = { ...field, minHeight: 120, resize: 'vertical' }

export const formButtons: CSSProperties = { display: 'flex', flexWrap: 'wrap', gap: 8 }
