import { useCallback, useEffect, useId, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  ArrowLeftRight,
  ChevronLeft,
  ChevronRight,
  Database,
  ExternalLink,
  Flame,
  Gavel,
  Layers,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
  TrendingDown,
  Users,
} from 'lucide-react';
import { ApiError, api } from './api';
import { CardDetailModal } from './components/CardDetailModal';
import { CardImage } from './components/CardImage';
import { EscrowOrderModal } from './components/EscrowOrderModal';
import { PriceComparisonTable } from './components/PriceComparisonTable';
import type {
  CardSet,
  CatalogCard,
  DealItem,
  EscrowOrder,
  EscrowTargetListing,
  HealthResponse,
  ListingItem,
  PriceComparisonItem,
  PublicUser,
  StatsResponse,
} from './types';

type TabKey = 'compare' | 'catalog' | 'listings' | 'escrow';

function formatThb(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return '—';
  }
  return `฿${new Intl.NumberFormat('th-TH', {
    minimumFractionDigits: 0,
    maximumFractionDigits: 2,
  }).format(value)}`;
}

function listingStatusBadge(status: string): string {
  switch (status) {
    case 'available':
      return 'badge badge--green';
    case 'auction_open':
      return 'badge badge--info';
    case 'reserved':
      return 'badge badge--amber';
    case 'sold':
    case 'auction_closed':
      return 'badge badge--red';
    default:
      return 'badge';
  }
}

function escrowStatusBadge(status: string): string {
  switch (status) {
    case 'completed':
    case 'delivered':
      return 'badge badge--green';
    case 'paid_in_escrow':
    case 'shipped':
      return 'badge badge--info';
    case 'pending_payment':
      return 'badge badge--amber';
    case 'disputed':
    case 'cancelled':
    case 'refunded':
      return 'badge badge--red';
    default:
      return 'badge';
  }
}

export function App() {
  const [activeTab, setActiveTab] = useState<TabKey>('compare');
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [stats, setStats] = useState<StatsResponse | null>(null);

  // Modals
  const [selectedCardId, setSelectedCardId] = useState<string | null>(null);
  const [escrowTarget, setEscrowTarget] = useState<EscrowTargetListing | null>(null);

  // Shared directories
  const [users, setUsers] = useState<PublicUser[]>([]);
  const [sets, setSets] = useState<CardSet[]>([]);

  // Compare & Deals tab state
  const [deals, setDeals] = useState<DealItem[]>([]);
  const [compareItems, setCompareItems] = useState<PriceComparisonItem[]>([]);
  const [compareTotal, setCompareTotal] = useState(0);
  const [compareQ, setCompareQ] = useState('');
  const [compareLang, setCompareLang] = useState('');
  const [compareGrading, setCompareGrading] = useState('');
  const [compareSort, setCompareSort] = useState<'diff_asc' | 'price_asc' | 'active_desc'>('diff_asc');
  const [compareOffset, setCompareOffset] = useState(0);
  const [compareLoading, setCompareLoading] = useState(false);
  const [compareError, setCompareError] = useState<string | null>(null);

  // Catalog tab state
  const [catalogItems, setCatalogItems] = useState<CatalogCard[]>([]);
  const [catalogTotal, setCatalogTotal] = useState(0);
  const [catalogQ, setCatalogQ] = useState('');
  const [catalogLang, setCatalogLang] = useState('');
  const [catalogSetCode, setCatalogSetCode] = useState('');
  const [catalogRarity, setCatalogRarity] = useState('');
  const [catalogOffset, setCatalogOffset] = useState(0);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [catalogError, setCatalogError] = useState<string | null>(null);

  // Listings tab state
  const [listingItems, setListingItems] = useState<ListingItem[]>([]);
  const [listingTotal, setListingTotal] = useState(0);
  const [listingQ, setListingQ] = useState('');
  const [listingStatus, setListingStatus] = useState('');
  const [listingLang, setListingLang] = useState('');
  const [listingGrading, setListingGrading] = useState('');
  const [listingOffset, setListingOffset] = useState(0);
  const [listingLoading, setListingLoading] = useState(false);
  const [listingError, setListingError] = useState<string | null>(null);

  // Escrow tab state
  const [escrowOrders, setEscrowOrders] = useState<EscrowOrder[]>([]);
  const [escrowLoading, setEscrowLoading] = useState(false);
  const [escrowError, setEscrowError] = useState<string | null>(null);

  const compareSearchId = useId();
  const catalogSearchId = useId();
  const listingSearchId = useId();

  const loadBootstrap = useCallback(async () => {
    try {
      const h = await api.getHealth();
      setHealth(h);
      setHealthError(null);
    } catch (err: unknown) {
      setHealth(null);
      setHealthError(
        err instanceof ApiError ? err.detail : 'API ไม่ตอบสนอง'
      );
    }

    const [statsRes, usersRes, setsRes] = await Promise.allSettled([
      api.getStats(),
      api.getUsers(),
      api.getSets({ limit: 200 }),
    ]);

    if (statsRes.status === 'fulfilled') setStats(statsRes.value);
    if (usersRes.status === 'fulfilled') setUsers(usersRes.value);
    if (setsRes.status === 'fulfilled') setSets(setsRes.value);
  }, []);

  useEffect(() => {
    void loadBootstrap();
  }, [loadBootstrap]);

  const loadCompareAndDeals = useCallback(async () => {
    setCompareLoading(true);
    setCompareError(null);
    try {
      const [dealsRes, compareRes] = await Promise.all([
        api.getDeals({
          lang: compareLang || undefined,
          grading: compareGrading || undefined,
          limit: 8,
        }),
        api.getCompare({
          q: compareQ.trim() || undefined,
          lang: compareLang || undefined,
          grading: compareGrading || undefined,
          sort: compareSort,
          limit: 50,
          offset: compareOffset,
        }),
      ]);
      setDeals(dealsRes.items);
      setCompareItems(compareRes.items);
      setCompareTotal(compareRes.total);
    } catch (err: unknown) {
      setCompareError(
        err instanceof ApiError
          ? err.detail
          : 'ไม่สามารถโหลดข้อมูลเทียบราคาได้'
      );
    } finally {
      setCompareLoading(false);
    }
  }, [compareQ, compareLang, compareGrading, compareSort, compareOffset]);

  useEffect(() => {
    if (activeTab === 'compare') {
      void loadCompareAndDeals();
    }
  }, [activeTab, loadCompareAndDeals]);

  const loadCatalog = useCallback(async () => {
    setCatalogLoading(true);
    setCatalogError(null);
    try {
      const res = await api.getCards({
        q: catalogQ.trim() || undefined,
        lang: catalogLang || undefined,
        set_code: catalogSetCode || undefined,
        rarity: catalogRarity.trim() || undefined,
        limit: 24,
        offset: catalogOffset,
      });
      setCatalogItems(res.items);
      setCatalogTotal(res.total);
    } catch (err: unknown) {
      setCatalogError(
        err instanceof ApiError ? err.detail : 'ไม่สามารถโหลดคลังการ์ดได้'
      );
    } finally {
      setCatalogLoading(false);
    }
  }, [catalogQ, catalogLang, catalogSetCode, catalogRarity, catalogOffset]);

  useEffect(() => {
    if (activeTab === 'catalog') {
      void loadCatalog();
    }
  }, [activeTab, loadCatalog]);

  const loadListings = useCallback(async () => {
    setListingLoading(true);
    setListingError(null);
    try {
      const res = await api.getListings({
        q: listingQ.trim() || undefined,
        status: listingStatus || undefined,
        lang: listingLang || undefined,
        grading: listingGrading || undefined,
        limit: 30,
        offset: listingOffset,
      });
      setListingItems(res.items);
      setListingTotal(res.total);
    } catch (err: unknown) {
      setListingError(
        err instanceof ApiError ? err.detail : 'ไม่สามารถโหลดประกาศขายได้'
      );
    } finally {
      setListingLoading(false);
    }
  }, [listingQ, listingStatus, listingLang, listingGrading, listingOffset]);

  useEffect(() => {
    if (activeTab === 'listings') {
      void loadListings();
    }
  }, [activeTab, loadListings]);

  const loadEscrow = useCallback(async () => {
    setEscrowLoading(true);
    setEscrowError(null);
    try {
      const [orders, userList] = await Promise.all([
        api.getEscrowOrders(),
        api.getUsers(),
      ]);
      setEscrowOrders(orders);
      setUsers(userList);
    } catch (err: unknown) {
      setEscrowError(
        err instanceof ApiError ? err.detail : 'ไม่สามารถโหลดรายการ Escrow ได้'
      );
    } finally {
      setEscrowLoading(false);
    }
  }, []);

  useEffect(() => {
    if (activeTab === 'escrow') {
      void loadEscrow();
    }
  }, [activeTab, loadEscrow]);

  const handleEscrowCreated = useCallback(
    (_order: EscrowOrder) => {
      void loadBootstrap();
      if (activeTab === 'compare') void loadCompareAndDeals();
      if (activeTab === 'listings') void loadListings();
      if (activeTab === 'escrow') void loadEscrow();
    },
    [activeTab, loadBootstrap, loadCompareAndDeals, loadListings, loadEscrow]
  );

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand">
            <div className="brand-mark" aria-hidden="true">
              <Sparkles size={22} />
            </div>
            <div>
              <h1 className="brand-title">PokeMarket TH</h1>
              <p className="brand-subtitle">
                เปรียบเทียบราคาการ์ดโปเกมอนไทย–ญี่ปุ่น–อังกฤษ &amp; ระบบกลาง Escrow
              </p>
            </div>
          </div>

          <div
            className={`health-pill ${health?.database === 'ok' ? 'health-pill--ok' : 'health-pill--err'}`}
            role="status"
            aria-live="polite"
          >
            <span className="health-dot" aria-hidden="true" />
            <Activity size={15} aria-hidden="true" />
            <span>
              {health?.database === 'ok'
                ? 'API & PostgreSQL พร้อมใช้งาน'
                : healthError ?? 'กำลังตรวจสอบการเชื่อมต่อ API...'}
            </span>
          </div>
        </div>

        <nav className="nav-tabs" aria-label="เมนูหลัก">
          <button
            type="button"
            className={`nav-tab ${activeTab === 'compare' ? 'nav-tab--active' : ''}`}
            onClick={() => setActiveTab('compare')}
            aria-current={activeTab === 'compare' ? 'page' : undefined}
          >
            <ArrowLeftRight size={17} aria-hidden="true" />
            <span>เทียบราคา &amp; ดีล</span>
          </button>

          <button
            type="button"
            className={`nav-tab ${activeTab === 'catalog' ? 'nav-tab--active' : ''}`}
            onClick={() => setActiveTab('catalog')}
            aria-current={activeTab === 'catalog' ? 'page' : undefined}
          >
            <Layers size={17} aria-hidden="true" />
            <span>
              คลังการ์ด{' '}
              {stats ? `(${stats.total_cards.toLocaleString('en-US')})` : ''}
            </span>
          </button>

          <button
            type="button"
            className={`nav-tab ${activeTab === 'listings' ? 'nav-tab--active' : ''}`}
            onClick={() => setActiveTab('listings')}
            aria-current={activeTab === 'listings' ? 'page' : undefined}
          >
            <Gavel size={17} aria-hidden="true" />
            <span>ประกาศ &amp; ประมูล FB</span>
          </button>

          <button
            type="button"
            className={`nav-tab ${activeTab === 'escrow' ? 'nav-tab--active' : ''}`}
            onClick={() => setActiveTab('escrow')}
            aria-current={activeTab === 'escrow' ? 'page' : undefined}
          >
            <ShieldCheck size={17} aria-hidden="true" />
            <span>ศูนย์ Escrow</span>
          </button>
        </nav>
      </header>

      <main className="main-content">
        {/* TAB 1: COMPARE & DEALS */}
        {activeTab === 'compare' ? (
          <>
            <section aria-label="ตัวเลขภาพรวมตลาด">
              <div className="kpi-grid">
                <article className="kpi-card">
                  <div className="kpi-label">
                    <span>คลังการ์ดทั้งหมด</span>
                    <Database size={16} aria-hidden="true" />
                  </div>
                  <div className="kpi-value">
                    {stats ? stats.total_cards.toLocaleString('en-US') : '—'}
                  </div>
                  <div className="kpi-meta mono">
                    {stats
                      ? `JP ${(stats.cards_by_lang.JP ?? 0).toLocaleString()} · EN ${(stats.cards_by_lang.EN ?? 0).toLocaleString()} · TH ${(stats.cards_by_lang.TH ?? 0).toLocaleString()}`
                      : 'กำลังโหลด...'}
                  </div>
                </article>

                <article className="kpi-card">
                  <div className="kpi-label">
                    <span>ประกาศขายที่เปิดอยู่</span>
                    <Gavel size={16} aria-hidden="true" />
                  </div>
                  <div className="kpi-value">
                    {stats ? stats.active_listings.toLocaleString('en-US') : '—'}
                  </div>
                  <div className="kpi-meta">
                    พร้อมราคาตลาดอ้างอิง{' '}
                    {stats ? stats.total_market_prices.toLocaleString('en-US') : '—'}{' '}
                    รายการ
                  </div>
                </article>

                <article className="kpi-card">
                  <div className="kpi-label">
                    <span>ดีลต่ำกว่าราคากลาง</span>
                    <TrendingDown size={16} color="var(--color-accent)" aria-hidden="true" />
                  </div>
                  <div className="kpi-value" style={{ color: 'var(--color-accent)' }}>
                    {stats ? stats.deals_below_market.toLocaleString('en-US') : '—'}
                  </div>
                  <div className="kpi-meta">เทียบราคาจากกลุ่ม FB กับตลาดอ้างอิง</div>
                </article>

                <article className="kpi-card">
                  <div className="kpi-label">
                    <span>คำสั่งซื้อ Escrow ที่ดำเนินการ</span>
                    <ShieldCheck size={16} color="var(--color-info)" aria-hidden="true" />
                  </div>
                  <div className="kpi-value" style={{ color: 'var(--color-info)' }}>
                    {stats ? stats.active_escrow_orders.toLocaleString('en-US') : '—'}
                  </div>
                  <div className="kpi-meta">
                    คุ้มครองการซื้อขาย 2% · ครอบคลุม {stats ? stats.total_species : '—'} สายพันธุ์
                  </div>
                </article>
              </div>
            </section>

            <section aria-labelledby="deals-heading">
              <div className="section-header">
                <div>
                  <h2 id="deals-heading" className="section-title">
                    <Flame size={20} color="var(--color-accent)" aria-hidden="true" />
                    <span>ดีลต่ำกว่าราคากลาง (Deals Below Market)</span>
                  </h2>
                  <p className="section-desc">
                    ประกาศขายที่ราคาถูกกว่าราคากลางอ้างอิงในหมวดเดียวกัน — กดเปิด Escrow เพื่อล็อกสิทธิ์ได้ทันที
                  </p>
                </div>
              </div>

              {deals.length === 0 ? (
                <div className="empty-state">
                  {compareLoading
                    ? 'กำลังโหลดดีลแนะนำ...'
                    : 'ยังไม่มีดีลต่ำกว่าราคากลางในเงื่อนไขที่เลือก'}
                </div>
              ) : (
                <div className="deals-grid">
                  {deals.map((deal, index) => {
                    const cardTitle =
                      deal.name_th ?? deal.name_en ?? deal.name_ja ?? deal.card_id;
                    const canEscrow =
                      deal.status === 'available' || deal.status === 'reserved';
                    return (
                      <article key={deal.listing_id} className="deal-card">
                        <CardImage
                          src={deal.image_url}
                          alt={cardTitle}
                          cardCode={`${deal.set_code} #${deal.card_number}`}
                          priority={index < 2 ? 'high' : 'normal'}
                          width={76}
                          height={106}
                        />
                        <div className="deal-card-body">
                          <div className="listing-head">
                            <span className="badge badge--green mono">
                              -{deal.discount_pct.toFixed(1)}%
                            </span>
                            <span className="badge">
                              {deal.print_lang ?? '—'} · {deal.grading}
                            </span>
                          </div>
                          <h3 className="deal-title" title={cardTitle}>
                            {cardTitle}
                          </h3>
                          <div className="deal-meta">
                            {deal.set_code} #{deal.card_number} · ผู้ขาย:{' '}
                            {deal.seller_name ?? 'ไม่ระบุ'}
                          </div>
                          <div className="deal-prices">
                            <span className="deal-price-now">
                              {formatThb(deal.price_thb)}
                            </span>
                            <span className="deal-price-ref">
                              {formatThb(deal.market_price_thb)}
                            </span>
                          </div>
                          <div className="deal-actions">
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={() => setSelectedCardId(deal.card_id)}
                            >
                              ดูราคากลาง
                            </button>
                            {canEscrow ? (
                              <button
                                type="button"
                                className="btn btn-primary btn-sm"
                                onClick={() =>
                                  setEscrowTarget({
                                    listing_id: deal.listing_id,
                                    title:
                                      deal.raw_name_text ??
                                      `${cardTitle} (${deal.set_code} #${deal.card_number})`,
                                    price_thb: deal.price_thb,
                                    seller_name: deal.seller_name,
                                    seller_user_id: deal.seller_user_id ?? null,
                                    grading: deal.grading,
                                    status: deal.status,
                                  })
                                }
                              >
                                เปิด Escrow
                              </button>
                            ) : null}
                          </div>
                        </div>
                      </article>
                    );
                  })}
                </div>
              )}
            </section>

            <section aria-labelledby="compare-heading">
              <div className="section-header">
                <div>
                  <h2 id="compare-heading" className="section-title">
                    <ArrowLeftRight size={20} color="var(--color-info)" aria-hidden="true" />
                    <span>ตารางเปรียบเทียบราคากลาง (Market Price Comparison)</span>
                  </h2>
                  <p className="section-desc">
                    รองรับชื่อไทย ชื่ออังกฤษ รหัสเซต และชื่อเล่นในกลุ่ม เช่น &ldquo;ด้อน&rdquo;, &ldquo;แบล็กกี&rdquo;, &ldquo;นันจาโม&rdquo;
                  </p>
                </div>
              </div>

              <div className="filter-bar">
                <div className="field">
                  <label htmlFor={compareSearchId} className="field-label">
                    ค้นหาการ์ด / รหัสเซต / ชื่อเล่นไทย
                  </label>
                  <div className="search-input-wrap">
                    <Search size={16} className="search-input-icon" aria-hidden="true" />
                    <input
                      id={compareSearchId}
                      type="search"
                      className="input"
                      placeholder="เช่น Charizard, SV2a, ลิซาร์ดอน, ด้อน..."
                      value={compareQ}
                      onChange={(e) => {
                        setCompareQ(e.target.value);
                        setCompareOffset(0);
                      }}
                    />
                  </div>
                </div>

                <div className="field">
                  <label htmlFor="compare-lang" className="field-label">
                    ภาษา (Print Lang)
                  </label>
                  <select
                    id="compare-lang"
                    className="select"
                    value={compareLang}
                    onChange={(e) => {
                      setCompareLang(e.target.value);
                      setCompareOffset(0);
                    }}
                  >
                    <option value="">ทั้งหมด</option>
                    <option value="JP">JP (ญี่ปุ่น)</option>
                    <option value="EN">EN (อังกฤษ)</option>
                    <option value="TH">TH (ไทย)</option>
                  </select>
                </div>

                <div className="field">
                  <label htmlFor="compare-grading" className="field-label">
                    เกรด (Grading)
                  </label>
                  <select
                    id="compare-grading"
                    className="select"
                    value={compareGrading}
                    onChange={(e) => {
                      setCompareGrading(e.target.value);
                      setCompareOffset(0);
                    }}
                  >
                    <option value="">ทั้งหมด</option>
                    <option value="RAW">RAW (ใบดิบ)</option>
                    <option value="PSA 10">PSA 10</option>
                    <option value="PSA 9">PSA 9</option>
                  </select>
                </div>

                <div className="field">
                  <label htmlFor="compare-sort" className="field-label">
                    เรียงลำดับ
                  </label>
                  <select
                    id="compare-sort"
                    className="select"
                    value={compareSort}
                    onChange={(e) => {
                      setCompareSort(
                        e.target.value as 'diff_asc' | 'price_asc' | 'active_desc'
                      );
                      setCompareOffset(0);
                    }}
                  >
                    <option value="diff_asc">ส่วนต่างคุ้มสุดก่อน</option>
                    <option value="price_asc">ราคาต่ำสุดก่อน</option>
                    <option value="active_desc">จำนวนประกาศมากสุด</option>
                  </select>
                </div>
              </div>

              {compareError ? (
                <div className="alert alert--error" role="alert">
                  <AlertTriangle size={18} aria-hidden="true" />
                  <span>{compareError}</span>
                </div>
              ) : compareLoading ? (
                <div className="empty-state">กำลังคำนวณตารางเทียบราคา...</div>
              ) : (
                <>
                  <PriceComparisonTable
                    items={compareItems}
                    onSelectCard={(id) => setSelectedCardId(id)}
                  />
                  <div className="pagination">
                    <span>
                      แสดง {compareItems.length} จากทั้งหมด {compareTotal} รายการ
                    </span>
                    <div className="pagination-controls">
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={compareOffset === 0}
                        onClick={() =>
                          setCompareOffset((prev) => Math.max(0, prev - 50))
                        }
                      >
                        <ChevronLeft size={16} aria-hidden="true" />
                        ก่อนหน้า
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={compareOffset + compareItems.length >= compareTotal}
                        onClick={() => setCompareOffset((prev) => prev + 50)}
                      >
                        ถัดไป
                        <ChevronRight size={16} aria-hidden="true" />
                      </button>
                    </div>
                  </div>
                </>
              )}
            </section>
          </>
        ) : null}

        {/* TAB 2: CATALOG */}
        {activeTab === 'catalog' ? (
          <section aria-labelledby="catalog-heading">
            <div className="section-header">
              <div>
                <h2 id="catalog-heading" className="section-title">
                  <Layers size={20} color="var(--color-info)" aria-hidden="true" />
                  <span>คลังการ์ดโปเกมอน (Full Card Catalog)</span>
                </h2>
                <p className="section-desc">
                  ค้นหาการ์ดกว่า 34,751 ใบ รองรับรหัสเซต เลขใบ และชื่อเล่นภาษาไทย
                </p>
              </div>
            </div>

            <div className="filter-bar">
              <div className="field">
                <label htmlFor={catalogSearchId} className="field-label">
                  ค้นหาชื่อการ์ด / ชื่อเล่น / เลขใบ
                </label>
                <div className="search-input-wrap">
                  <Search size={16} className="search-input-icon" aria-hidden="true" />
                  <input
                    id={catalogSearchId}
                    type="search"
                    className="input"
                    placeholder="เช่น ด้อน, Pikachu, 201/165, SV2a..."
                    value={catalogQ}
                    onChange={(e) => {
                      setCatalogQ(e.target.value);
                      setCatalogOffset(0);
                    }}
                  />
                </div>
              </div>

              <div className="field">
                <label htmlFor="catalog-lang" className="field-label">
                  ภาษา
                </label>
                <select
                  id="catalog-lang"
                  className="select"
                  value={catalogLang}
                  onChange={(e) => {
                    setCatalogLang(e.target.value);
                    setCatalogOffset(0);
                  }}
                >
                  <option value="">ทั้งหมด</option>
                  <option value="JP">JP</option>
                  <option value="EN">EN</option>
                  <option value="TH">TH</option>
                </select>
              </div>

              <div className="field">
                <label htmlFor="catalog-set" className="field-label">
                  เซต (Set)
                </label>
                <select
                  id="catalog-set"
                  className="select"
                  value={catalogSetCode}
                  onChange={(e) => {
                    setCatalogSetCode(e.target.value);
                    setCatalogOffset(0);
                  }}
                >
                  <option value="">ทุกเซต ({sets.length})</option>
                  {sets.map((s) => (
                    <option key={`${s.lang}-${s.set_code}`} value={s.set_code}>
                      [{s.lang}] {s.set_code} — {s.set_name_en ?? s.set_name}
                    </option>
                  ))}
                </select>
              </div>

              <div className="field">
                <label htmlFor="catalog-rarity" className="field-label">
                  ระดับความหายาก (Rarity)
                </label>
                <input
                  id="catalog-rarity"
                  type="text"
                  className="input"
                  placeholder="เช่น Special Illustration Rare"
                  value={catalogRarity}
                  onChange={(e) => {
                    setCatalogRarity(e.target.value);
                    setCatalogOffset(0);
                  }}
                />
              </div>
            </div>

            {catalogError ? (
              <div className="alert alert--error" role="alert">
                <AlertTriangle size={18} aria-hidden="true" />
                <span>{catalogError}</span>
              </div>
            ) : catalogLoading ? (
              <div className="empty-state">กำลังค้นหาคลังการ์ด...</div>
            ) : catalogItems.length === 0 ? (
              <div className="empty-state">ไม่พบการ์ดที่ตรงกับคำค้นหา</div>
            ) : (
              <>
                <div className="catalog-grid">
                  {catalogItems.map((card) => {
                    const label =
                      card.name_th ?? card.name_en ?? card.name_ja ?? card.card_id;
                    return (
                      <button
                        key={card.card_id}
                        type="button"
                        className="catalog-card"
                        onClick={() => setSelectedCardId(card.card_id)}
                      >
                        <CardImage
                          src={card.image_url}
                          alt={label}
                          cardCode={`${card.set_code} #${card.card_number}`}
                          priority="normal"
                          width={189}
                          height={264}
                        />
                        <div className="catalog-card-name">{label}</div>
                        <div className="catalog-card-sub mono">
                          {card.lang} · {card.set_code} #{card.card_number}
                        </div>
                        {card.rarity ? (
                          <div className="catalog-card-sub">{card.rarity}</div>
                        ) : null}
                      </button>
                    );
                  })}
                </div>

                <div className="pagination">
                  <span>
                    แสดง {catalogOffset + 1}–{catalogOffset + catalogItems.length}{' '}
                    จากทั้งหมด {catalogTotal.toLocaleString('en-US')} ใบ
                  </span>
                  <div className="pagination-controls">
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={catalogOffset === 0}
                      onClick={() =>
                        setCatalogOffset((prev) => Math.max(0, prev - 24))
                      }
                    >
                      <ChevronLeft size={16} aria-hidden="true" />
                      ก่อนหน้า
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={catalogOffset + catalogItems.length >= catalogTotal}
                      onClick={() => setCatalogOffset((prev) => prev + 24)}
                    >
                      ถัดไป
                      <ChevronRight size={16} aria-hidden="true" />
                    </button>
                  </div>
                </div>
              </>
            )}
          </section>
        ) : null}

        {/* TAB 3: FB LISTINGS & AUCTIONS */}
        {activeTab === 'listings' ? (
          <section aria-labelledby="listings-heading">
            <div className="section-header">
              <div>
                <h2 id="listings-heading" className="section-title">
                  <Gavel size={20} color="var(--color-accent)" aria-hidden="true" />
                  <span>ประกาศขาย &amp; ประมูลจาก Facebook (ไม่ต้องล็อกอิน FB)</span>
                </h2>
                <p className="section-desc">
                  รวมโพสต์ขายตรง ระบบ F จอง และประมูลแบบเรียลไทม์ พร้อมเปิด Escrow ได้ทันที
                </p>
              </div>
            </div>

            <div className="filter-bar">
              <div className="field">
                <label htmlFor={listingSearchId} className="field-label">
                  ค้นหาข้อความประกาศ / ผู้ขาย / การ์ด
                </label>
                <div className="search-input-wrap">
                  <Search size={16} className="search-input-icon" aria-hidden="true" />
                  <input
                    id={listingSearchId}
                    type="search"
                    className="input"
                    placeholder="เช่น ลิซาร์ดอน, แบล็กกี, Somchai..."
                    value={listingQ}
                    onChange={(e) => {
                      setListingQ(e.target.value);
                      setListingOffset(0);
                    }}
                  />
                </div>
              </div>

              <div className="field">
                <label htmlFor="listing-status" className="field-label">
                  สถานะประกาศ
                </label>
                <select
                  id="listing-status"
                  className="select"
                  value={listingStatus}
                  onChange={(e) => {
                    setListingStatus(e.target.value);
                    setListingOffset(0);
                  }}
                >
                  <option value="">ทุกสถานะ</option>
                  <option value="available">available (พร้อมขาย)</option>
                  <option value="auction_open">auction_open (กำลังประมูล)</option>
                  <option value="reserved">reserved (จองแล้ว/Escrow)</option>
                  <option value="sold">sold (ปิดการขาย)</option>
                  <option value="auction_closed">auction_closed</option>
                </select>
              </div>

              <div className="field">
                <label htmlFor="listing-lang" className="field-label">
                  ภาษาการ์ด
                </label>
                <select
                  id="listing-lang"
                  className="select"
                  value={listingLang}
                  onChange={(e) => {
                    setListingLang(e.target.value);
                    setListingOffset(0);
                  }}
                >
                  <option value="">ทั้งหมด</option>
                  <option value="JP">JP</option>
                  <option value="EN">EN</option>
                  <option value="TH">TH</option>
                </select>
              </div>

              <div className="field">
                <label htmlFor="listing-grading" className="field-label">
                  เกรด
                </label>
                <select
                  id="listing-grading"
                  className="select"
                  value={listingGrading}
                  onChange={(e) => {
                    setListingGrading(e.target.value);
                    setListingOffset(0);
                  }}
                >
                  <option value="">ทั้งหมด</option>
                  <option value="RAW">RAW</option>
                  <option value="PSA 10">PSA 10</option>
                  <option value="PSA 9">PSA 9</option>
                </select>
              </div>
            </div>

            {listingError ? (
              <div className="alert alert--error" role="alert">
                <AlertTriangle size={18} aria-hidden="true" />
                <span>{listingError}</span>
              </div>
            ) : listingLoading ? (
              <div className="empty-state">กำลังโหลดรายการประกาศ...</div>
            ) : listingItems.length === 0 ? (
              <div className="empty-state">ไม่พบประกาศที่ตรงกับตัวกรอง</div>
            ) : (
              <>
                <div className="listings-grid">
                  {listingItems.map((item) => {
                    const title =
                      item.raw_name_text ??
                      item.card_name_th ??
                      item.card_name_en ??
                      item.listing_key;
                    const canEscrow =
                      (item.status === 'available' ||
                        item.status === 'reserved') &&
                      item.price_thb !== null;
                    return (
                      <article key={item.listing_id} className="listing-card">
                        <CardImage
                          src={item.image_url}
                          alt={title}
                          cardCode={
                            item.set_code && item.card_number
                              ? `${item.set_code} #${item.card_number}`
                              : item.product_type
                          }
                          priority="normal"
                          width={72}
                          height={101}
                        />
                        <div style={{ minWidth: 0 }}>
                          <div className="listing-head">
                            <h3 className="listing-title">{title}</h3>
                            <span className={listingStatusBadge(item.status)}>
                              {item.status}
                            </span>
                          </div>

                          <div className="listing-details">
                            <span>ผู้ขาย: {item.seller_name ?? 'ไม่ระบุ'}</span>
                            <span>
                              · {item.print_lang ?? 'N/A'} · {item.grading}
                            </span>
                            <span>· {item.price_type}</span>
                            {item.n_bids > 0 ? (
                              <span className="mono">
                                · {item.n_bids} บิด
                                {item.buyer_or_bidder_name
                                  ? ` (นำโดย ${item.buyer_or_bidder_name})`
                                  : ''}
                              </span>
                            ) : null}
                          </div>

                          <div className="listing-footer">
                            <span
                              className="mono"
                              style={{
                                fontSize: '1.1rem',
                                fontWeight: 700,
                                color: 'var(--color-accent)',
                              }}
                            >
                              {formatThb(item.price_thb)}
                            </span>

                            <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
                              {item.card_id ? (
                                <button
                                  type="button"
                                  className="btn btn-sm"
                                  onClick={() =>
                                    setSelectedCardId(item.card_id as string)
                                  }
                                >
                                  เทียบราคา
                                </button>
                              ) : null}

                              <a
                                href={item.post_url}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="btn btn-sm"
                              >
                                โพสต์ FB
                                <ExternalLink size={14} aria-hidden="true" />
                              </a>

                              {canEscrow ? (
                                <button
                                  type="button"
                                  className="btn btn-primary btn-sm"
                                  onClick={() =>
                                    setEscrowTarget({
                                      listing_id: item.listing_id,
                                      title,
                                      price_thb: item.price_thb as number,
                                      seller_name: item.seller_name,
                                      seller_user_id: item.seller_user_id,
                                      grading: item.grading,
                                      status: item.status,
                                    })
                                  }
                                >
                                  <ShieldCheck size={15} aria-hidden="true" />
                                  เปิด Escrow
                                </button>
                              ) : null}
                            </div>
                          </div>
                        </div>
                      </article>
                    );
                  })}
                </div>

                <div className="pagination">
                  <span>
                    แสดง {listingItems.length} จากทั้งหมด {listingTotal} รายการ
                  </span>
                  <div className="pagination-controls">
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={listingOffset === 0}
                      onClick={() =>
                        setListingOffset((prev) => Math.max(0, prev - 30))
                      }
                    >
                      <ChevronLeft size={16} aria-hidden="true" />
                      ก่อนหน้า
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={listingOffset + listingItems.length >= listingTotal}
                      onClick={() => setListingOffset((prev) => prev + 30)}
                    >
                      ถัดไป
                      <ChevronRight size={16} aria-hidden="true" />
                    </button>
                  </div>
                </div>
              </>
            )}
          </section>
        ) : null}

        {/* TAB 4: ESCROW CONSOLE */}
        {activeTab === 'escrow' ? (
          <section aria-labelledby="escrow-heading">
            <div className="section-header">
              <div>
                <h2 id="escrow-heading" className="section-title">
                  <ShieldCheck size={20} color="var(--color-accent)" aria-hidden="true" />
                  <span>ศูนย์ควบคุมคำสั่งซื้อ Escrow &amp; ความน่าเชื่อถือผู้ใช้</span>
                </h2>
                <p className="section-desc">
                  ติดตามสถานะการจอง ป้องกันการซื้อซ้อนด้วย PostgreSQL Transaction + Tokenized Gateway
                </p>
              </div>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => void loadEscrow()}
                disabled={escrowLoading}
              >
                <RefreshCw size={15} aria-hidden="true" />
                รีเฟรชข้อมูล
              </button>
            </div>

            {escrowError ? (
              <div className="alert alert--error" role="alert">
                <AlertTriangle size={18} aria-hidden="true" />
                <span>{escrowError}</span>
              </div>
            ) : null}

            <div className="escrow-layout">
              <div className="panel">
                <h3 className="section-title" style={{ fontSize: '1rem' }}>
                  รายการคำสั่งซื้อ Escrow ({escrowOrders.length})
                </h3>
                {escrowLoading ? (
                  <div className="empty-state">กำลังโหลดรายการ Escrow...</div>
                ) : escrowOrders.length === 0 ? (
                  <div className="empty-state">ยังไม่มีคำสั่งซื้อ Escrow</div>
                ) : (
                  <div className="stack-list">
                    {escrowOrders.map((order) => (
                      <article key={order.order_id} className="order-row">
                        <div className="listing-head">
                          <strong className="mono">
                            Order #{order.order_id} · Listing #{order.listing_id}
                          </strong>
                          <span className={escrowStatusBadge(order.order_status)}>
                            {order.order_status}
                          </span>
                        </div>
                        <div>
                          {order.raw_name_text ??
                            order.card_name_th ??
                            order.card_name_en ??
                            order.card_id ??
                            'รายการการ์ด'}
                        </div>
                        <div className="listing-details" style={{ margin: 0 }}>
                          <span>
                            ผู้ซื้อ:{' '}
                            {order.buyer_display_name ??
                              order.buyer_name ??
                              `User #${order.buyer_user_id}`}
                          </span>
                          <span>
                            · ผู้ขาย:{' '}
                            {order.seller_display_name ??
                              order.seller_name ??
                              `User #${order.seller_user_id}`}
                          </span>
                          <span>
                            · ช่องทาง: {order.payment_gateway ?? 'demo'}
                          </span>
                        </div>
                        <div className="listing-footer">
                          <span className="mono">
                            ราคา {formatThb(order.agreed_price_thb)} + ค่ากลาง{' '}
                            {formatThb(order.escrow_fee_thb)}
                          </span>
                          <span className="mono" style={{ fontSize: '0.78rem', color: 'var(--color-muted-foreground)' }}>
                            {order.payment_token ?? '—'}
                            {order.tracking_number
                              ? ` · Track: ${order.tracking_number}`
                              : ''}
                          </span>
                        </div>
                      </article>
                    ))}
                  </div>
                )}
              </div>

              <aside className="panel" aria-label="ทำเนียบผู้ใช้งานที่ผ่านการตรวจสอบ">
                <h3 className="section-title" style={{ fontSize: '1rem' }}>
                  <Users size={17} aria-hidden="true" />
                  <span>ทำเนียบความน่าเชื่อถือ ({users.length})</span>
                </h3>
                <p className="brand-subtitle">
                  แสดงเฉพาะข้อมูลสาธารณะ (ไม่มีอีเมลหรือเบอร์โทรศัพท์)
                </p>
                {users.length === 0 ? (
                  <div className="empty-state">ไม่พบข้อมูลผู้ใช้</div>
                ) : (
                  <div className="stack-list">
                    {users.map((u) => (
                      <div key={u.user_id} className="user-row">
                        <div className="listing-head">
                          <strong>{u.display_name}</strong>
                          <span
                            className={
                              u.is_verified ? 'badge badge--green' : 'badge'
                            }
                          >
                            {u.is_verified ? 'Verified' : u.role}
                          </span>
                        </div>
                        <div className="listing-details" style={{ margin: 0 }}>
                          <span>FB: {u.fb_profile_name ?? '—'}</span>
                          <span className="mono">
                            · Trust {u.trust_score.toFixed(2)} / 5.00
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </aside>
            </div>
          </section>
        ) : null}
      </main>

      <CardDetailModal
        cardId={selectedCardId}
        onClose={() => setSelectedCardId(null)}
        onSelectCard={(nextId) => setSelectedCardId(nextId)}
        onOpenEscrow={(target) => setEscrowTarget(target)}
      />

      <EscrowOrderModal
        target={escrowTarget}
        users={users}
        onClose={() => setEscrowTarget(null)}
        onSuccess={handleEscrowCreated}
      />
    </div>
  );
}

export default App;
