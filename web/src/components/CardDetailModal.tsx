import { useEffect, useId, useRef, useState } from 'react';
import {
  ArrowUpRight,
  ExternalLink,
  Layers,
  ShieldCheck,
  Tag,
  TrendingUp,
  X,
} from 'lucide-react';
import { ApiError, api } from '../api';
import type { CardDetailResponse, EscrowTargetListing, ListingItem } from '../types';
import { CardImage } from './CardImage';

export interface CardDetailModalProps {
  cardId: string | null;
  onClose: () => void;
  onSelectCard: (nextCardId: string) => void;
  onOpenEscrow: (target: EscrowTargetListing) => void;
}

function formatThb(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return '—';
  }
  return `฿${new Intl.NumberFormat('th-TH', {
    minimumFractionDigits: 0,
    maximumFractionDigits: 2,
  }).format(value)}`;
}

function statusBadgeClass(status: string): string {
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

export function CardDetailModal({
  cardId,
  onClose,
  onSelectCard,
  onOpenEscrow,
}: CardDetailModalProps) {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const titleId = useId();
  const [detail, setDetail] = useState<CardDetailResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (cardId) {
      if (!dialog.open) {
        dialog.showModal();
      }
    } else if (dialog.open) {
      dialog.close();
    }
  }, [cardId]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    const handleClose = () => {
      onClose();
    };
    dialog.addEventListener('close', handleClose);

    // Safari click-outside fallback when closedby="any" is unsupported
    const handleBackdropClick = (event: MouseEvent) => {
      if (event.target !== dialog) return;
      const rect = dialog.getBoundingClientRect();
      const isInside =
        rect.top <= event.clientY &&
        event.clientY <= rect.top + rect.height &&
        rect.left <= event.clientX &&
        event.clientX <= rect.left + rect.width;
      if (!isInside) {
        dialog.close();
      }
    };

    const needsFallback = !('closedBy' in HTMLDialogElement.prototype);
    if (needsFallback) {
      dialog.addEventListener('click', handleBackdropClick);
    }

    return () => {
      dialog.removeEventListener('close', handleClose);
      if (needsFallback) {
        dialog.removeEventListener('click', handleBackdropClick);
      }
    };
  }, [onClose]);

  useEffect(() => {
    if (!cardId) {
      setDetail(null);
      setError(null);
      return;
    }

    let cancelled = false;
    setLoading(true);
    setError(null);

    api
      .getCardDetail(cardId)
      .then((res) => {
        if (!cancelled) {
          setDetail(res);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(
            err instanceof ApiError
              ? err.detail
              : 'ไม่สามารถโหลดข้อมูลการ์ดได้ในขณะนี้'
          );
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [cardId]);

  const setCode = detail?.set_code ?? detail?.set?.set_code ?? '—';
  const setLang = detail?.lang ?? detail?.set?.lang ?? '—';
  const setName =
    detail?.set_name_en ?? detail?.set?.set_name_en ?? detail?.set_name ?? detail?.set?.set_name ?? '';
  const primaryTitle =
    detail?.name_th ?? detail?.name_en ?? detail?.name_ja ?? cardId ?? 'รายละเอียดการ์ด';

  const handleStartEscrow = (listing: ListingItem) => {
    if (listing.price_thb === null) return;
    dialogRef.current?.close();
    onOpenEscrow({
      listing_id: listing.listing_id,
      title:
        listing.raw_name_text ??
        `${primaryTitle} (${setCode} #${detail?.card_number ?? ''})`,
      price_thb: listing.price_thb,
      seller_name: listing.seller_name ?? listing.post_author ?? null,
      seller_user_id: listing.seller_user_id,
      grading: listing.grading,
      status: listing.status,
    });
  };

  return (
    <dialog
      ref={dialogRef}
      className="modal-dialog"
      aria-labelledby={titleId}
      {...({ closedby: 'any' } as Record<string, string>)}
    >
      <div className="modal-header">
        <div>
          <h2 id={titleId} className="modal-title">
            {primaryTitle}
          </h2>
          {detail ? (
            <div className="brand-subtitle mono">
              {detail.card_id} · {setCode} ({setLang}) #{detail.card_number}
            </div>
          ) : null}
        </div>
        <button
          type="button"
          className="icon-btn"
          onClick={() => dialogRef.current?.close()}
          aria-label="ปิดหน้าต่างรายละเอียดการ์ด"
        >
          <X size={18} aria-hidden="true" />
          <span>ปิด</span>
        </button>
      </div>

      <div className="modal-body">
        {loading ? (
          <div className="empty-state">กำลังโหลดข้อมูลการ์ดและราคากลาง...</div>
        ) : error ? (
          <div className="alert alert--error" role="alert">
            {error}
          </div>
        ) : detail ? (
          <>
            <div className="detail-hero">
              <CardImage
                src={detail.image_url ?? detail.canonical_card?.image_url}
                alt={primaryTitle}
                cardCode={detail.card_id}
                priority="low"
                width={180}
                height={251}
              />

              <div className="stack-list">
                <div>
                  <div className="alias-list">
                    <span className="badge badge--info">
                      {setCode} · {setLang}
                    </span>
                    {detail.rarity ? (
                      <span className="badge">{detail.rarity}</span>
                    ) : null}
                    {setName ? <span className="badge">{setName}</span> : null}
                  </div>
                  <p style={{ margin: '0.6rem 0 0.25rem' }}>
                    <strong>ชื่อ EN:</strong> {detail.name_en ?? '—'} ·{' '}
                    <strong>JP:</strong> {detail.name_ja ?? '—'} ·{' '}
                    <strong>TH:</strong> {detail.name_th ?? '—'}
                  </p>
                </div>

                {detail.canonical_card_id ? (
                  <div className="alert">
                    <Layers size={18} aria-hidden="true" />
                    <div>
                      <div>
                        ใบนี้เป็นฉบับพิมพ์อ้างอิงร่วมกับการ์ดต้นแบบ{' '}
                        <strong className="mono">
                          {detail.canonical_card_id}
                        </strong>
                      </div>
                      <button
                        type="button"
                        className="btn btn-sm"
                        style={{ marginTop: '0.45rem' }}
                        onClick={() =>
                          onSelectCard(detail.canonical_card_id as string)
                        }
                      >
                        เปิดการ์ดต้นแบบ ({detail.canonical_card_id})
                        <ArrowUpRight size={15} aria-hidden="true" />
                      </button>
                    </div>
                  </div>
                ) : null}

                {detail.species && detail.species.length > 0 ? (
                  <div>
                    <div
                      className="field-label"
                      style={{ marginBottom: '0.35rem', display: 'flex', alignItems: 'center', gap: '0.35rem' }}
                    >
                      <Tag size={14} aria-hidden="true" />
                      <span>สายพันธุ์ &amp; ชื่อเรียกในตลาดไทย (Aliases)</span>
                    </div>
                    <div className="alias-list">
                      {detail.species.map((sp) => (
                        <span
                          key={sp.species_code}
                          className="badge badge--info"
                        >
                          {sp.name_en}
                          {sp.dex_number ? ` #${sp.dex_number}` : ''}
                        </span>
                      ))}
                      {detail.species.flatMap((sp) =>
                        (sp.aliases ?? []).map((al, idx) => {
                          const label =
                            typeof al === 'string'
                              ? al
                              : `${al.alias_name} (${al.lang})`;
                          const key =
                            typeof al === 'string'
                              ? `${sp.species_code}-${al}-${idx}`
                              : `${sp.species_code}-${al.lang}-${al.alias_name}`;
                          return (
                            <span key={key} className="badge">
                              {label}
                            </span>
                          );
                        })
                      )}
                    </div>
                  </div>
                ) : null}
              </div>
            </div>

            <section aria-label="ราคากลางอ้างอิง">
              <h3 className="section-title" style={{ fontSize: '0.98rem', marginBottom: '0.5rem' }}>
                <TrendingUp size={16} aria-hidden="true" />
                <span>ราคากลางอ้างอิง (Market Reference)</span>
              </h3>
              {detail.market_prices.length === 0 ? (
                <div className="empty-state">
                  ยังไม่มีข้อมูลราคากลางสำหรับการ์ดใบนี้โดยตรง
                </div>
              ) : (
                <div className="mini-table-wrap">
                  <table className="mini-table">
                    <thead>
                      <tr>
                        <th>แหล่งอ้างอิง</th>
                        <th>เกรด / สภาพ</th>
                        <th>ราคาต้นทาง</th>
                        <th>ราคา (THB)</th>
                        <th>อัปเดต</th>
                      </tr>
                    </thead>
                    <tbody>
                      {detail.market_prices.map((mp) => (
                        <tr key={mp.price_id}>
                          <td>{mp.source_name || mp.source_code}</td>
                          <td>
                            {mp.grading} · {mp.condition}
                          </td>
                          <td className="mono">
                            {mp.price_original.toLocaleString('en-US')}{' '}
                            {mp.currency}
                          </td>
                          <td className="mono" style={{ color: 'var(--color-accent)', fontWeight: 700 }}>
                            {formatThb(mp.price_thb)}
                          </td>
                          <td className="mono">
                            {mp.recorded_at.slice(0, 10)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            <section aria-label="ประกาศขายและประมูลจาก Facebook">
              <h3 className="section-title" style={{ fontSize: '0.98rem', marginBottom: '0.5rem' }}>
                <ShieldCheck size={16} aria-hidden="true" />
                <span>ประกาศขาย &amp; ประมูลในกลุ่ม ({detail.listings.length})</span>
              </h3>
              {detail.listings.length === 0 ? (
                <div className="empty-state">
                  ยังไม่มีประกาศขายสำหรับการ์ดใบนี้
                </div>
              ) : (
                <div className="stack-list">
                  {detail.listings.map((item) => {
                    const canEscrow =
                      (item.status === 'available' ||
                        item.status === 'reserved') &&
                      item.price_thb !== null;
                    return (
                      <div key={item.listing_id} className="order-row">
                        <div className="listing-head">
                          <strong>
                            {item.raw_name_text ?? item.listing_key}
                          </strong>
                          <span className={statusBadgeClass(item.status)}>
                            {item.status}
                          </span>
                        </div>
                        <div className="listing-details">
                          <span>
                            ผู้ขาย:{' '}
                            {item.seller_name ??
                              item.post_author ??
                              'ไม่ระบุ'}
                          </span>
                          <span>· เกรด: {item.grading}</span>
                          <span>· ประเภท: {item.price_type}</span>
                          {item.n_bids > 0 ? (
                            <span className="mono">· {item.n_bids} บิด</span>
                          ) : null}
                        </div>
                        <div className="listing-footer">
                          <span
                            className="mono"
                            style={{
                              fontSize: '1.05rem',
                              fontWeight: 700,
                              color: 'var(--color-accent)',
                            }}
                          >
                            {formatThb(item.price_thb)}
                          </span>
                          <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
                            <a
                              href={item.post_url}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="btn btn-sm"
                            >
                              เปิดโพสต์ FB
                              <ExternalLink size={14} aria-hidden="true" />
                            </a>
                            {canEscrow ? (
                              <button
                                type="button"
                                className="btn btn-primary btn-sm"
                                onClick={() => handleStartEscrow(item)}
                              >
                                <ShieldCheck size={15} aria-hidden="true" />
                                เปิด Escrow
                              </button>
                            ) : null}
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </section>
          </>
        ) : null}
      </div>
    </dialog>
  );
}
