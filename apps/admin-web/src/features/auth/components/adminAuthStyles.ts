import type { CSSProperties } from 'react'

// The card layout of the Admin login page (LoginPage), shared by the Cognito pages.
export const page: CSSProperties = {
    display: 'flex', justifyContent: 'center', alignItems: 'center',
    height: '100vh', background: '#f5f5f5', position: 'relative',
}
export const card: CSSProperties = {
    background: '#fff', padding: '40px', borderRadius: '8px',
    boxShadow: '0 2px 8px rgba(0,0,0,0.12)', width: '360px',
}
export const text: CSSProperties = { margin: 0, fontSize: '14px', color: '#444', lineHeight: 1.7 }
export const errorBox: CSSProperties = {
    color: '#e53e3e', fontSize: '14px', background: '#fff5f5', padding: '8px 12px', borderRadius: '4px',
}
export const infoBox: CSSProperties = {
    color: '#2c5282', fontSize: '14px', background: '#ebf8ff', padding: '8px 12px', borderRadius: '4px',
}
export const button = (disabled: boolean): CSSProperties => ({
    padding: '10px', background: disabled ? '#999' : '#2b6cb0', color: '#fff',
    border: 'none', borderRadius: '4px', cursor: disabled ? 'not-allowed' : 'pointer',
    fontWeight: 600, fontSize: '15px',
})
export const secondaryButton: CSSProperties = {
    padding: '8px', background: '#fff', color: '#2b6cb0', border: '1px solid #2b6cb0',
    borderRadius: '4px', cursor: 'pointer', fontWeight: 600, fontSize: '14px',
}
