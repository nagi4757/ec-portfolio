import type { CSSProperties } from 'react'

// The look of the Admin's order screens, shared with the product and category screens.
// The tables are in adminTable.css, which also turns their rows into cards on a phone.

export const LINK_COLOR = '#2b6cb0'
/** For an action that removes something or stops a sale. */
export const DANGER_COLOR = '#c53030'

export const listPage: CSSProperties = { padding: 24 }

/** The title and, next to it, the button that adds an entry. */
export const listHeading: CSSProperties = {
    display: 'flex',
    flexWrap: 'wrap',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 12,
    marginBottom: 12,
}

export const listSummary: CSSProperties = { marginBottom: 12, color: '#555', fontSize: 14 }

export const rowLink: CSSProperties = {
    color: LINK_COLOR,
    textDecoration: 'none',
    fontWeight: 600,
}

export const badge = (background: string): CSSProperties => ({
    display: 'inline-block',
    padding: '2px 10px',
    borderRadius: 9999,
    background,
    color: '#fff',
    fontSize: 12,
    fontWeight: 600,
})

export const card: CSSProperties = {
    border: '1px solid #eee',
    borderRadius: 10,
    background: '#fff',
    padding: 16,
}

export const label: CSSProperties = {
    fontSize: 12,
    color: '#666',
    marginBottom: 4,
}

export const outlineButton = (color: string, busy = false): CSSProperties => ({
    border: `1px solid ${color}`,
    borderRadius: 6,
    padding: '8px 14px',
    background: busy ? '#e2e8f0' : '#fff',
    color,
    cursor: busy ? 'not-allowed' : 'pointer',
    fontWeight: 600,
})

export const solidButton = (color: string, busy = false): CSSProperties => ({
    border: 'none',
    borderRadius: 6,
    padding: '8px 14px',
    background: busy ? '#a0aec0' : color,
    color: '#fff',
    cursor: busy ? 'not-allowed' : 'pointer',
    fontWeight: 600,
})
