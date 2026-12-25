import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { field, fieldLabel, fieldPair, formButtons, formCard, textArea } from '@/components/adminFormStyles'
import { LINK_COLOR, outlineButton, solidButton } from '@/components/adminStyles'
import type { CreateProduct, UpdateProduct, Product } from '@/types/product'
import { buildUpdatePayload } from '../updatePayload'
import ProductImage from './ProductImage'

type Props = {
    initial?: Product | null
    onSubmit: (data: CreateProduct | UpdateProduct) => Promise<void> | void
    submitting?: boolean
    onCancel?: () => void
}

export default function ProductForm({ initial, onSubmit, submitting, onCancel }: Props) {
    const { t } = useTranslation()
    const [name, setName] = useState(initial?.name ?? '')
    const [price, setPrice] = useState<number>(initial?.price ?? 0)
    const [stockQuantity, setStockQuantity] = useState<number>(initial?.stockQuantity ?? 0)
    const [imageUrl, setImageUrl] = useState<string>(initial?.imageUrl ?? '')
    const [description, setDescription] = useState<string>(initial?.description ?? '')
    const previewUrl = useSettled(imageUrl.trim())

    return (
        <form
            style={formCard}
            onSubmit={async (e) => {
                e.preventDefault()
                const payload = initial
                    ? buildUpdatePayload(initial, { name, price, stockQuantity, imageUrl, description })
                    : ({ name, price, stockQuantity, imageUrl, description } as CreateProduct)
                await onSubmit(payload)
            }}
        >
            <label>
                <div style={fieldLabel}>{t('admin.product.name')}</div>
                <input style={field} value={name} onChange={(e) => setName(e.target.value)} required />
            </label>

            <div style={fieldPair}>
                <label>
                    <div style={fieldLabel}>{t('admin.product.stockQuantity')}</div>
                    <input
                        style={field}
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
                    <div style={fieldLabel}>{t('admin.product.price')}</div>
                    <input
                        style={field}
                        type="number"
                        value={price}
                        min={0}
                        onChange={(e) => setPrice(Number(e.target.value))}
                        required
                    />
                </label>
            </div>

            <label>
                <div style={fieldLabel}>{t('admin.product.imageUrl')}</div>
                <input style={field} value={imageUrl} onChange={(e) => setImageUrl(e.target.value)} />
            </label>

            {previewUrl && <ProductImage src={previewUrl} size="preview" />}

            <label>
                <div style={fieldLabel}>{t('admin.product.description')}</div>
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

/** The value once typing pauses, so the preview does not ask for every half-typed address. */
function useSettled(value: string): string {
    const [settled, setSettled] = useState(value)
    useEffect(() => {
        const timer = setTimeout(() => setSettled(value), 400)
        return () => clearTimeout(timer)
    }, [value])
    return settled
}
