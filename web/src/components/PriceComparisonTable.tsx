import type { CSSProperties } from 'react';
import { ChevronRight, Minus, TrendingDown, TrendingUp } from 'lucide-react';
import type { PriceComparisonItem } from '../types';

export interface PriceComparisonTableProps {
  items: PriceComparisonItem[];
  onSelectCard: (cardId: string) => void;
}

function formatThb(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return '—';
  }
  return new Intl.NumberFormat('th-TH', {
    minimumFractionDigits: 0,
    maximumFractionDigits: 2,
  }).format(value);
}

const TABLE_LABEL_VARS = {
  '--label-1': '"การ์ด"',
  '--label-2': '"เซต / ภาษา"',
  '--label-3': '"เกรด"',
  '--label-4': '"จำนวนประกาศ"',
  '--label-5': '"ต่ำสุด – เฉลี่ย (THB)"',
  '--label-6': '"ราคากลาง (THB)"',
  '--label-7': '"เทียบราคากลาง"',
} as CSSProperties;

export function PriceComparisonTable({
  items,
  onSelectCard,
}: PriceComparisonTableProps) {
  if (items.length === 0) {
    return (
      <div className="empty-state">
        ไม่พบรายการเปรียบเทียบราคาที่ตรงกับเงื่อนไขการค้นหา
      </div>
    );
  }

  return (
    <div
      tabIndex={0}
      role="region"
      aria-labelledby="compare-caption"
      className="table-wrapper"
    >
      <table className="compare-table" style={TABLE_LABEL_VARS}>
        <caption id="compare-caption" className="sr-only">
          ตารางเปรียบเทียบราคาประกาศขายการ์ดโปเกมอนกับราคากลางอ้างอิง
        </caption>
        <thead>
          <tr>
            <th scope="col">การ์ด</th>
            <th scope="col">เซต / ภาษา</th>
            <th scope="col">เกรด</th>
            <th scope="col">ประกาศ</th>
            <th scope="col">ต่ำสุด – เฉลี่ย (THB)</th>
            <th scope="col">ราคากลาง (THB)</th>
            <th scope="col">เทียบราคากลาง</th>
          </tr>
        </thead>
        <tbody>
          {items.map((row) => {
            const displayName =
              row.name_th ?? row.name_en ?? row.name_ja ?? row.card_id;
            const secondaryName =
              row.name_th && row.name_en ? row.name_en : row.name_ja;
            const diff = row.diff_vs_market_pct;
            const isCheaper = diff !== null && diff < 0;
            const isHigher = diff !== null && diff > 0;
            const rowKey = `${row.card_id}::${row.print_lang ?? 'NA'}::${row.grading}`;

            return (
              <tr
                key={rowKey}
                onClick={(event) => {
                  const target = event.target as HTMLElement | null;
                  if (target?.closest('button')) return;
                  onSelectCard(row.card_id);
                }}
              >
                <th scope="row">
                  <button
                    type="button"
                    className="row-trigger"
                    onClick={() => onSelectCard(row.card_id)}
                  >
                    <span className="row-trigger-title">
                      {displayName}
                      {secondaryName ? ` (${secondaryName})` : ''}
                    </span>
                    <span className="row-trigger-sub">
                      {row.card_id} · #{row.card_number}
                    </span>
                  </button>
                </th>
                <td>
                  <span className="badge badge--info">
                    {row.set_code} · {row.print_lang ?? 'N/A'}
                  </span>
                </td>
                <td>
                  <span className="badge">{row.grading}</span>
                </td>
                <td className="mono">{row.active_count} รายการ</td>
                <td className="mono">
                  ฿{formatThb(row.min_price_thb)}
                  {row.avg_price_thb !== row.min_price_thb
                    ? ` – ฿${formatThb(row.avg_price_thb)}`
                    : ''}
                </td>
                <td className="mono">
                  {row.market_price_thb !== null
                    ? `฿${formatThb(row.market_price_thb)}`
                    : 'ยังไม่มีข้อมูล'}
                </td>
                <td>
                  <span
                    className={
                      isCheaper
                        ? 'badge badge--green mono'
                        : isHigher
                          ? 'badge badge--red mono'
                          : 'badge mono'
                    }
                  >
                    {isCheaper ? (
                      <TrendingDown size={14} aria-hidden="true" />
                    ) : isHigher ? (
                      <TrendingUp size={14} aria-hidden="true" />
                    ) : (
                      <Minus size={14} aria-hidden="true" />
                    )}
                    {diff !== null
                      ? `${diff > 0 ? '+' : ''}${diff.toFixed(1)}%`
                      : 'N/A'}
                    <ChevronRight size={14} aria-hidden="true" />
                  </span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
