import type { CSSProperties } from 'react'

// The card layout of the Store's sign-in pages (LoginPage), shared by the
// Cognito sign-in, help and account pages.
export const wrap: CSSProperties = {
    display: 'flex', justifyContent: 'center', alignItems: 'center',
    minHeight: 'calc(100vh - 56px)', background: '#f7f8fa', padding: 24,
}
export const card: CSSProperties = {
    background: '#fff', padding: '40px 36px', borderRadius: 12,
    boxShadow: '0 2px 12px rgba(0,0,0,0.08)', width: '100%', maxWidth: 440,
}
export const title: CSSProperties = { margin: '0 0 24px', fontSize: 22, fontWeight: 700 }
export const subTitle: CSSProperties = { margin: '28px 0 12px', fontSize: 16, fontWeight: 700 }
export const form: CSSProperties = { display: 'flex', flexDirection: 'column', gap: 16 }
export const labelStyle: CSSProperties = { display: 'flex', flexDirection: 'column', gap: 6 }
export const labelText: CSSProperties = { fontWeight: 500, fontSize: 14 }
export const input: CSSProperties = {
    padding: '10px 12px', border: '1px solid #ddd', borderRadius: 6,
    fontSize: 14, outline: 'none',
}
export const text: CSSProperties = { margin: 0, fontSize: 14, color: '#444', lineHeight: 1.7 }
export const steps: CSSProperties = { margin: 0, paddingLeft: 20, fontSize: 14, color: '#444', lineHeight: 1.8 }
export const errBox: CSSProperties = {
    background: '#fff5f5', color: '#e53e3e', padding: '10px 12px',
    borderRadius: 6, fontSize: 14,
}
export const infoBox: CSSProperties = {
    background: '#ebf8ff', color: '#2c5282', padding: '10px 12px',
    borderRadius: 6, fontSize: 14,
}
export const btn = (disabled: boolean): CSSProperties => ({
    padding: '12px', background: disabled ? '#aaa' : '#2b6cb0',
    color: '#fff', border: 'none', borderRadius: 6,
    cursor: disabled ? 'not-allowed' : 'pointer',
    fontWeight: 600, fontSize: 15,
})
export const secondaryBtn: CSSProperties = {
    padding: '10px', background: '#fff', color: '#2b6cb0',
    border: '1px solid #2b6cb0', borderRadius: 6, cursor: 'pointer',
    fontWeight: 600, fontSize: 14,
}
export const links: CSSProperties = {
    marginTop: 16, display: 'flex', flexDirection: 'column', gap: 8,
    fontSize: 14, textAlign: 'center',
}
export const link: CSSProperties = { color: '#2b6cb0', fontWeight: 600 }
export const definition: CSSProperties = {
    display: 'grid', gridTemplateColumns: 'max-content 1fr', gap: '8px 16px',
    margin: 0, fontSize: 14, wordBreak: 'break-all',
}
