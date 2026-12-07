/** Abbreviated INR (₹1.2L, ₹3.4Cr) — for KPI tiles only. */
export function formatInr(amount: number): string {
  if (amount >= 10000000) return `₹${(amount / 10000000).toFixed(1)}Cr`
  if (amount >= 100000) return `₹${(amount / 100000).toFixed(1)}L`
  return `₹${amount.toLocaleString('en-IN')}`
}

const EXACT = new Intl.NumberFormat('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

/** Exact INR with Indian grouping and 2 decimals: ₹1,23,456.00. Display only:
 * amounts come from the API, the frontend never does tax maths. */
export function formatInrExact(amount: number): string {
  const sign = amount < 0 ? '-' : ''
  return `${sign}₹${EXACT.format(Math.abs(amount))}`
}
