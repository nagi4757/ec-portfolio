import { useEffect } from 'react'

/** The title of the tab on the page of this name. Without a name, the site's. */
export function pageTitle(name?: string): string {
    return name ? `${name} | EC Admin` : 'EC Admin'
}

export function useTitle(title: string): void {
    useEffect(() => { document.title = title }, [title])
}
