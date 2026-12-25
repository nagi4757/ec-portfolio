import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { field, fieldLabel, formButtons, formCard, textArea } from '@/components/adminFormStyles'
import { LINK_COLOR, outlineButton, solidButton } from '@/components/adminStyles'
import type { Category, CreateCategory, UpdateCategory } from '@/types/category'

type Props = {
    initial?: Category | null
    onSubmit: (data: CreateCategory | UpdateCategory) => Promise<void> | void
    submitting?: boolean
    onCancel?: () => void
}

export default function CategoryForm({ initial, onSubmit, submitting, onCancel }: Props) {
    const { t } = useTranslation()
    const [name, setName] = useState(initial?.name ?? '')
    const [description, setDescription] = useState(initial?.description ?? '')

    return (
        <form
            style={formCard}
            onSubmit={async (e) => {
                e.preventDefault()
                const payload = initial
                    ? ({ name, description } as UpdateCategory)
                    : ({ name, description } as CreateCategory)
                await onSubmit(payload)
            }}
        >
            <label>
                <div style={fieldLabel}>{t('admin.category.name')}</div>
                <input style={field} value={name} onChange={(e) => setName(e.target.value)} required />
            </label>

            <label>
                <div style={fieldLabel}>{t('admin.category.description')}</div>
                <textarea style={textArea} value={description} onChange={(e) => setDescription(e.target.value)} />
            </label>

            <div style={formButtons}>
                <button type="submit" disabled={submitting} style={solidButton(LINK_COLOR, submitting)}>
                    {submitting ? t('admin.common.saving') : t('admin.common.save')}
                </button>
                {onCancel && (
                    <button type="button" onClick={onCancel} style={outlineButton('#475569')}>
                        {t('admin.common.cancel')}
                    </button>
                )}
            </div>
        </form>
    )
}
