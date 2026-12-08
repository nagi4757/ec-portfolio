import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { Category, CreateCategory, UpdateCategory } from '@/types/category'

type Props = {
    initial?: Category | null
    onSubmit: (data: CreateCategory | UpdateCategory) => Promise<void> | void
    submitting?: boolean
}

export default function CategoryForm({ initial, onSubmit, submitting }: Props) {
    const { t } = useTranslation()
    const [name, setName] = useState(initial?.name ?? '')
    const [description, setDescription] = useState(initial?.description ?? '')

    return (
        <form
            className="flex flex-col gap-12"
            onSubmit={async (e) => {
                e.preventDefault()
                const payload = initial
                    ? ({ name, description } as UpdateCategory)
                    : ({ name, description } as CreateCategory)
                await onSubmit(payload)
            }}
        >
            <label>
                <div>{t('admin.category.name')}</div>
                <input value={name} onChange={(e) => setName(e.target.value)} required />
            </label>

            <label>
                <div>{t('admin.category.description')}</div>
                <textarea value={description} onChange={(e) => setDescription(e.target.value)} />
            </label>

            <button type="submit" disabled={submitting}>
                {submitting ? t('admin.common.saving') : t('admin.common.save')}
            </button>
        </form>
    )
}
