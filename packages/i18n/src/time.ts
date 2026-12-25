// The API writes an order time as UTC without saying so ("2026-12-23 14:26:08").
// A value that names its zone ("...T14:26:08Z", "...T23:26:08+09:00") is read in that zone.
const API_TIME = /^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(?:\.\d+)?(?:Z|([+-]\d{2}):?(\d{2}))?$/

// The store sells in Japan, so a time reads in Japan time whatever the reader's
// language and the browser's time zone are.
const JAPAN_TIME = new Intl.DateTimeFormat('en-US', {
    timeZone: 'Asia/Tokyo',
    calendar: 'gregory',
    numberingSystem: 'latn',
    hourCycle: 'h23',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
})

/** Shows a time from the API in Japan time as "yyyy-MM-dd HH:mm:ss", and "-" when there is none. */
export function formatDateTime(value: string | null): string {
    if (!value) return '-'

    const instant = toInstant(value)
    // An unknown format is shown as it came: hiding it or guessing a time would be worse.
    if (!instant) return value

    const parts = Object.fromEntries(
        JAPAN_TIME.formatToParts(instant).map(({ type, value: text }) => [type, text]),
    )
    return `${parts.year}-${parts.month}-${parts.day} ${parts.hour}:${parts.minute}:${parts.second}`
}

function toInstant(value: string): Date | null {
    const match = API_TIME.exec(value)
    if (!match) return null

    const [, date, time, offsetHours, offsetMinutes] = match
    const zone = offsetHours ? `${offsetHours}:${offsetMinutes}` : 'Z'
    const instant = new Date(`${date}T${time}${zone}`)
    return Number.isNaN(instant.getTime()) ? null : instant
}
