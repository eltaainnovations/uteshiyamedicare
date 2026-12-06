import type { OrderTotals } from '../../api/ordersApi'
import type { CartQuote } from '../../api/portalApi'
import { formatInrExact } from '../../utils/currency'

// Display only: every figure here comes from the API (ERPNext's totals, or the
// backend's cart estimate). No tax maths in the frontend.

function Row({ label, value, strong = false }: { label: string; value: string; strong?: boolean }) {
  return (
    <div className="flex items-center justify-between gap-3">
      <span
        className={
          strong
            ? 'text-sm font-semibold text-gray-900 dark:text-[#E8EAF0]'
            : 'text-xs text-gray-500 dark:text-[#8892A4]'
        }
      >
        {label}
      </span>
      <span
        className={
          strong
            ? 'text-base font-bold text-gray-900 dark:text-[#E8EAF0]'
            : 'text-xs font-medium text-gray-700 dark:text-[#C4C9D6]'
        }
      >
        {value}
      </span>
    </div>
  )
}

/** Subtotal / tax lines / Total for an order, from ERPNext. Orders created
 * before GST was sent have no tax rows: the GST line shows "—". */
export function OrderTotalsSummary({ totals, totalLabel = 'Total' }: { totals: OrderTotals; totalLabel?: string }) {
  const hasTax = totals.taxes.length > 0 && totals.totalTaxes !== 0
  return (
    <div className="space-y-1.5">
      <Row label="Subtotal" value={formatInrExact(totals.netTotal)} />
      {hasTax ? (
        totals.taxes.map((t, i) => (
          <Row key={`${t.description}-${i}`} label={t.rateLabel ? `${t.description} @ ${t.rateLabel}` : t.description} value={formatInrExact(t.taxAmount)} />
        ))
      ) : (
        <Row label="GST" value="—" />
      )}
      {totals.roundingAdjustment !== 0 && <Row label="Rounded off" value={formatInrExact(totals.roundingAdjustment)} />}
      <div className="pt-1.5 border-t border-gray-100 dark:border-[#252836]">
        <Row label={totalLabel} value={formatInrExact(totals.payable)} strong />
      </div>
    </div>
  )
}

/** Cart totals: the backend's GST estimate. While it loads, the cart's own
 * subtotal is shown as an instant placeholder. On error, a visible message;
 * checkout stays available (ERPNext computes the real tax on create). */
export function CartTotalsSummary({
  placeholderSubtotal,
  quote,
  loading,
  error,
}: {
  placeholderSubtotal: number
  quote: CartQuote | null
  loading: boolean
  error: string | null
}) {
  if (quote && !loading) {
    return (
      <div className="space-y-1.5">
        <Row label="Subtotal" value={formatInrExact(quote.netTotal)} />
        {quote.taxes.map((t, i) => (
          <Row key={`${t.description}-${i}`} label={`${t.description} @ ${t.rateLabel}`} value={formatInrExact(t.amount)} />
        ))}
        {quote.roundingAdjustment !== 0 && <Row label="Rounded off" value={formatInrExact(quote.roundingAdjustment)} />}
        <div className="pt-1.5 border-t border-gray-100 dark:border-[#252836]">
          <Row label="Estimated total incl. GST" value={formatInrExact(quote.payable)} strong />
        </div>
      </div>
    )
  }
  return (
    <div className="space-y-1.5">
      <Row label="Subtotal" value={formatInrExact(placeholderSubtotal)} />
      {loading && <p className="text-[11px] text-gray-400 dark:text-[#5A6075]">Calculating GST…</p>}
      {error && !loading && (
        <p className="text-[11px] text-amber-700 dark:text-amber-400">
          Couldn't estimate GST ({error}). You can still place the order; GST is added when it's created.
        </p>
      )}
    </div>
  )
}
