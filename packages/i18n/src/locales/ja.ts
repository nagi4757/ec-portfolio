export const commonJa = {
    language: {
        label: '言語',
        japanese: '日本語',
        korean: '한국어',
    },
    actions: {
        login: 'ログイン',
        logout: 'ログアウト',
    },
    // Keyed by the currency the amount is in, not by the reader's language.
    money: {
        JPY: '{{amount, number}}円',
    },
    address: {
        postalCode: '〒{{postalCode}}',
    },
} as const
