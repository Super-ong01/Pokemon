import { useEffect, useId, useRef, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Lock,
  ShieldCheck,
  X,
} from 'lucide-react';
import { ApiError, api } from '../api';
import type { EscrowOrder, EscrowTargetListing, PublicUser } from '../types';

export interface EscrowOrderModalProps {
  target: EscrowTargetListing | null;
  users: PublicUser[];
  onClose: () => void;
  onSuccess: (order: EscrowOrder) => void;
}

function formatThb(value: number): string {
  return `฿${new Intl.NumberFormat('th-TH', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(value)}`;
}

export function EscrowOrderModal({
  target,
  users,
  onClose,
  onSuccess,
}: EscrowOrderModalProps) {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const titleId = useId();
  const buyerSelectId = useId();
  const gatewaySelectId = useId();

  const [buyerUserId, setBuyerUserId] = useState<string>('');
  const [gateway, setGateway] = useState<string>('promptpay_demo');
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [createdOrder, setCreatedOrder] = useState<EscrowOrder | null>(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (target) {
      setErrorMsg(null);
      setCreatedOrder(null);
      const preferredBuyer =
        users.find((u) => u.user_id !== target.seller_user_id) ?? users[0];
      setBuyerUserId(preferredBuyer ? String(preferredBuyer.user_id) : '');
      if (!dialog.open) {
        dialog.showModal();
      }
    } else if (dialog.open) {
      dialog.close();
    }
  }, [target, users]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    const handleClose = () => {
      onClose();
    };
    dialog.addEventListener('close', handleClose);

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

  const price = target?.price_thb ?? 0;
  const fee = Math.round(price * 0.02 * 100) / 100;
  const totalPayable = price + fee;

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!target) return;

    const parsedBuyerId = Number(buyerUserId);
    if (!parsedBuyerId) {
      setErrorMsg('กรุณาเลือกบัญชีผู้ซื้อก่อนยืนยัน Escrow');
      return;
    }

    setSubmitting(true);
    setErrorMsg(null);

    try {
      const order = await api.createEscrow({
        listing_id: target.listing_id,
        buyer_user_id: parsedBuyerId,
        payment_gateway: gateway,
      });
      setCreatedOrder(order);
      onSuccess(order);
    } catch (err: unknown) {
      if (err instanceof ApiError) {
        setErrorMsg(
          err.status === 409
            ? `รายการนี้ถูกจองหรือชำระเงินไปแล้ว (409 Conflict): ${err.detail}`
            : `ไม่สามารถสร้าง Escrow ได้ (${err.status}): ${err.detail}`
        );
      } else {
        setErrorMsg('เกิดข้อผิดพลาดระหว่างเชื่อมต่อ API');
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <dialog
      ref={dialogRef}
      className="modal-dialog modal-dialog--sm"
      aria-labelledby={titleId}
      {...({ closedby: 'any' } as Record<string, string>)}
    >
      <div className="modal-header">
        <div>
          <h2 id={titleId} className="modal-title">
            เปิดคำสั่งซื้อผ่านระบบกลาง (Escrow)
          </h2>
          {target ? (
            <div className="brand-subtitle mono">
              Listing #{target.listing_id} · {target.grading}
            </div>
          ) : null}
        </div>
        <button
          type="button"
          className="icon-btn"
          onClick={() => dialogRef.current?.close()}
          aria-label="ปิดหน้าต่าง Escrow"
        >
          <X size={18} aria-hidden="true" />
          <span>ปิด</span>
        </button>
      </div>

      <div className="modal-body">
        {target ? (
          <>
            <div className="order-row">
              <strong>{target.title}</strong>
              <div className="listing-details" style={{ margin: 0 }}>
                <span>ผู้ขาย: {target.seller_name ?? 'ไม่ระบุ'}</span>
                <span>· สถานะ: {target.status}</span>
              </div>
            </div>

            <div className="order-row">
              <div className="listing-head">
                <span>ราคาการ์ด</span>
                <span className="mono">{formatThb(price)}</span>
              </div>
              <div className="listing-head">
                <span>ค่าธรรมเนียมกลาง Escrow (2%)</span>
                <span className="mono">{formatThb(fee)}</span>
              </div>
              <div
                className="listing-head"
                style={{
                  borderTop: '1px solid var(--color-border)',
                  paddingTop: '0.5rem',
                  fontWeight: 700,
                }}
              >
                <span>ยอดรวมชำระเข้าบัญชีกลาง</span>
                <span
                  className="mono"
                  style={{ color: 'var(--color-accent)', fontSize: '1.1rem' }}
                >
                  {formatThb(totalPayable)}
                </span>
              </div>
            </div>

            {createdOrder ? (
              <div className="alert alert--success" role="status">
                <CheckCircle2 size={20} aria-hidden="true" />
                <div>
                  <div>
                    <strong>สร้างคำสั่งซื้อ Escrow #{createdOrder.order_id} สำเร็จ</strong>
                  </div>
                  <div className="mono" style={{ marginTop: '0.35rem', fontSize: '0.8rem' }}>
                    สถานะ: {createdOrder.order_status} · Token:{' '}
                    {createdOrder.payment_token ?? 'tok_demo'}
                  </div>
                </div>
              </div>
            ) : (
              <form onSubmit={handleSubmit} className="stack-list">
                <div className="field">
                  <label htmlFor={buyerSelectId} className="field-label">
                    ผู้ซื้อ (Demo User Directory — ไม่เก็บข้อมูลส่วนตัว)
                  </label>
                  <select
                    id={buyerSelectId}
                    className="select"
                    value={buyerUserId}
                    onChange={(e) => setBuyerUserId(e.target.value)}
                    required
                  >
                    <option value="">-- เลือกบัญชีผู้ซื้อ --</option>
                    {users.map((u) => (
                      <option key={u.user_id} value={u.user_id}>
                        {u.display_name} ({u.role} · Trust {u.trust_score.toFixed(2)})
                      </option>
                    ))}
                  </select>
                </div>

                <div className="field">
                  <label htmlFor={gatewaySelectId} className="field-label">
                    ช่องทางชำระเงินจำลอง (Tokenized Demo Gateway)
                  </label>
                  <select
                    id={gatewaySelectId}
                    className="select"
                    value={gateway}
                    onChange={(e) => setGateway(e.target.value)}
                  >
                    <option value="promptpay_demo">PromptPay (Demo QR Token)</option>
                    <option value="card_token_demo">Card Token (Tokenized Only)</option>
                  </select>
                </div>

                <div className="alert">
                  <Lock size={16} aria-hidden="true" />
                  <span>
                    ระบบสร้างเฉพาะ Token จำลองฝั่งเซิร์ฟเวอร์ ไม่มีการรับหรือจัดเก็บหมายเลขบัตรเครดิต/CVV จริง
                  </span>
                </div>

                {errorMsg ? (
                  <div className="alert alert--error" role="alert">
                    <AlertTriangle size={18} aria-hidden="true" />
                    <span>{errorMsg}</span>
                  </div>
                ) : null}

                <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '0.5rem' }}>
                  <button
                    type="button"
                    className="btn"
                    onClick={() => dialogRef.current?.close()}
                  >
                    ยกเลิก
                  </button>
                  <button
                    type="submit"
                    className="btn btn-primary"
                    disabled={submitting || users.length === 0}
                  >
                    <ShieldCheck size={16} aria-hidden="true" />
                    {submitting ? 'กำลังล็อกรายการ...' : 'ยืนยันจองและชำระเข้า Escrow'}
                  </button>
                </div>
              </form>
            )}
          </>
        ) : null}
      </div>
    </dialog>
  );
}
