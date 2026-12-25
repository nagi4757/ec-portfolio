import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ProductAPI } from '@/features/products/api';
import { useTitle } from '@/lib/pageTitle';
import type { ProductListResponse, ProductSearchParams } from '@/types/product';
import { ProductCard } from '../components/ProductCard';

const PAGE_SIZE = 8;

export default function ProductListPage() {
    const { t } = useTranslation();
    useTitle(t('store.siteTitle'));
    const [queryResult, setQueryResult] = useState<{
        requestKey: string | null;
        data: ProductListResponse | null;
        error: { messageKey?: string; message?: string } | null;
    }>({ requestKey: null, data: null, error: null });

    const [keywordInput, setKeywordInput] = useState('');
    const [keyword, setKeyword] = useState('');
    const [minPrice, setMinPrice] = useState('');
    const [maxPrice, setMaxPrice] = useState('');
    const [sort, setSort] = useState<ProductSearchParams['sort']>('newest');
    const [page, setPage] = useState(1);

    const searchParams = useMemo<ProductSearchParams>(() => ({
        keyword: keyword || undefined,
        minPrice: minPrice ? Number(minPrice) : undefined,
        maxPrice: maxPrice ? Number(maxPrice) : undefined,
        sort,
        page,
        size: PAGE_SIZE,
    }), [keyword, minPrice, maxPrice, sort, page]);

    const requestKey = JSON.stringify(searchParams);

    useEffect(() => {
        let active = true;

        ProductAPI.list(searchParams)
            .then((data) => {
                if (active) setQueryResult({ requestKey, data, error: null });
            })
            .catch((error: unknown) => {
                if (!active) return;
                setQueryResult({
                    requestKey,
                    data: null,
                    error: error instanceof Error
                        ? { message: error.message }
                        : { messageKey: 'store.products.loadFailed' },
                });
            });

        return () => {
            active = false;
        };
    }, [requestKey, searchParams]);

    function applyFilters() {
        setPage(1);
        setKeyword(keywordInput.trim());
    }

    function resetFilters() {
        setKeywordInput('');
        setKeyword('');
        setMinPrice('');
        setMaxPrice('');
        setSort('newest');
        setPage(1);
    }

    if (queryResult.requestKey !== requestKey) return <div style={{ padding: 24 }}>{t('store.common.loading')}</div>;
    if (queryResult.error) {
        const { messageKey, message } = queryResult.error;
        return (
            <div style={{ padding: 24, color: 'crimson' }}>
                {t('store.common.error', { message: messageKey ? t(messageKey) : message })}
            </div>
        );
    }

    const data = queryResult.data;
    const products = data?.items ?? [];

    return (
        <div style={{ padding: 24 }}>
            <h1 style={{ margin: '8px 0 16px' }}>{t('store.products.title')}</h1>

            <section style={filterBox}>
                <div style={filterGrid}>
                    <input
                        value={keywordInput}
                        onChange={(e) => setKeywordInput(e.target.value)}
                        placeholder={t('store.products.searchPlaceholder')}
                        style={input}
                    />
                    <input
                        type="number"
                        min={0}
                        value={minPrice}
                        onChange={(e) => setMinPrice(e.target.value)}
                        placeholder={t('store.products.minPrice')}
                        style={input}
                    />
                    <input
                        type="number"
                        min={0}
                        value={maxPrice}
                        onChange={(e) => setMaxPrice(e.target.value)}
                        placeholder={t('store.products.maxPrice')}
                        style={input}
                    />
                    <select value={sort} onChange={(e) => setSort(e.target.value as ProductSearchParams['sort'])} style={input}>
                        <option value="newest">{t('store.products.sort.newest')}</option>
                        <option value="priceAsc">{t('store.products.sort.priceAsc')}</option>
                        <option value="priceDesc">{t('store.products.sort.priceDesc')}</option>
                        <option value="nameAsc">{t('store.products.sort.nameAsc')}</option>
                    </select>
                </div>
                <div style={{ display: 'flex', gap: 8, marginTop: 12 }}>
                    <button onClick={applyFilters}>{t('store.products.search')}</button>
                    <button onClick={resetFilters}>{t('store.products.reset')}</button>
                </div>
            </section>

            {!products.length ? (
                <div style={{ padding: '16px 4px' }}>{t('store.products.empty')}</div>
            ) : (
                <>
                    <div style={{ margin: '8px 0 12px', color: '#555', fontSize: 14 }}>
                        {t('store.products.summary', { total: data?.total ?? 0, page: data?.page ?? 1 })}
                    </div>
                    <div style={grid}>
                        {products.map((p) => <ProductCard key={p.id} product={p} />)}
                    </div>
                </>
            )}

            <div style={{ display: 'flex', gap: 8, marginTop: 20 }}>
                <button
                    onClick={() => setPage((prev) => Math.max(1, prev - 1))}
                    disabled={(data?.page ?? 1) <= 1}
                >
                    {t('store.products.previous')}
                </button>
                <span style={{ alignSelf: 'center', fontSize: 14 }}>
                    {data?.page ?? 1} / {Math.max(1, data?.totalPages ?? 1)}
                </span>
                <button
                    onClick={() => setPage((prev) => prev + 1)}
                    disabled={(data?.totalPages ?? 0) === 0 || (data?.page ?? 1) >= (data?.totalPages ?? 1)}
                >
                    {t('store.products.next')}
                </button>
            </div>
        </div>
    );
}

const filterBox: React.CSSProperties = {
    border: '1px solid #eee',
    borderRadius: 10,
    padding: 12,
    marginBottom: 16,
    background: '#fff',
};

const filterGrid: React.CSSProperties = {
    display: 'grid',
    gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))',
    gap: 8,
};

const input: React.CSSProperties = {
    padding: '8px 10px',
    borderRadius: 6,
    border: '1px solid #ddd',
    fontSize: 14,
};

const grid: React.CSSProperties = {
    display: 'grid',
    gridTemplateColumns: 'repeat(auto-fill, minmax(220px, 1fr))',
    gap: 16,
};
