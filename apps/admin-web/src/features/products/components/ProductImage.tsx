import { useState } from 'react'

type Props = {
    src?: string | null
    size: 'small' | 'preview'
}

/** A product's picture, or an empty box when there is none or it cannot be shown. */
export default function ProductImage({ src, size }: Props) {
    const [failedSrc, setFailedSrc] = useState<string | null>(null)
    const className = `product-image is-${size}`

    // The name is next to every picture, so the picture itself has no text.
    return src && src !== failedSrc
        ? <img src={src} alt="" loading="lazy" className={className} onError={() => setFailedSrc(src)} />
        : <div className={className} />
}
