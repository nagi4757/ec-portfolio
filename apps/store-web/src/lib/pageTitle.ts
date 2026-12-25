import { useEffect } from 'react'

/** The title of the tab on the page of this name. Without a name, as while it loads or when that fails, the site's. */
export function pageTitle(name?: string): string {
    return name ? `${name} | EC Store` : 'EC Store'
}

export function useTitle(title: string): void {
    useEffect(() => { document.title = title }, [title])
}
