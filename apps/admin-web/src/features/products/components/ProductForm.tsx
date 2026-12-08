import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { CreateProduct, UpdateProduct, Product } from '@/types/product'
import { buildUpdatePayload } from '../updatePayload'

type Props = {
    initial?: Product | null
    onSubmit: (data: CreateProduct | UpdateProduct) => Promise<void> | void
    submitting?: boolean
}

export default function ProductForm({ initial, onSubmit, submitting }: Props) {
    const { t } = useTranslation()
    const [name, setName] = useState(initial?.name ?? '')
    const [price, setPrice] = useState<number>(initial?.price ?? 0)
    const [stockQuantity, setStockQuantity] = useState<number>(initial?.stockQuantity ?? 0)
    const [imageUrl, setImageUrl] = useState<string>(initial?.imageUrl ?? '')
    const [description, setDescription] = useState<string>(initial?.description ?? '')

    return (
        <form
            className="flex flex-col gap-12"
            onSubmit={async (e) => {
                e.preventDefault()
                const payload = initial
                    ? buildUpdatePayload(initial, { name, price, stockQuantity, imageUrl, description })
                    : ({ name, price, stockQuantity, imageUrl, description } as CreateProduct)
                await onSubmit(payload)
            }}
        >
            <label>
                <div>{t('admin.product.name')}</div>
                <input value={name} onChange={(e) => setName(e.target.value)} required />
            </label>

            <label>
                <div>{t('admin.product.stockQuantity')}</div>
                <input
                    type="number"
                    value={stockQuantity}
                    min={0}
                    step={1}
                    onChange={(e) => {
                        const nextValue = Number(e.target.value)
                        setStockQuantity(Number.isFinite(nextValue) ? Math.max(0, Math.trunc(nextValue)) : 0)
                    }}
                    required
                />
            </label>

            <label>
                <div>{t('admin.product.price')}</div>
                <input
                    type="number"
                    value={price}
                    min={0}
                    onChange={(e) => setPrice(Number(e.target.value))}
                    required
                />
            </label>

            <label>
                <div>{t('admin.product.imageUrl')}</div>
                <input value={imageUrl} onChange={(e) => setImageUrl(e.target.value)} />
            </label>

            <label>
                <div>{t('admin.product.description')}</div>
                <textarea value={description} onChange={(e) => setDescription(e.target.value)} />
            </label>

            <button type="submit" disabled={submitting}>
                {submitting ? t('admin.common.saving') : t('admin.common.save')}
            </button>
        </form>
    )
}
