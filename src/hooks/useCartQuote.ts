import { useEffect, useMemo, useState } from 'react'
import { fetchCartQuote, type CartQuote } from '../api/portalApi'
import { ApiError } from '../types/auth'

const DEBOUNCE_MS = 400

/** Estimated GST/total for the cart from POST /portal/cart/quote.
 * Debounced ~400 ms; every new cart state aborts the previous request so a
 * stale answer can never overwrite a newer one. The figures are an
 * ESTIMATE — ERPNext computes the real totals when the order is created. */
export function useCartQuote(
  items: { itemCode: string; qty: number }[],
  options: { enabled?: boolean; customer?: string } = {},
): { quote: CartQuote | null; loading: boolean; error: string | null } {
  const enabled = options.enabled ?? true
  const key = useMemo(
    () => JSON.stringify(items.filter((i) => i.qty > 0).map((i) => [i.itemCode, i.qty])),
    [items],
  )
  const [quote, setQuote] = useState<CartQuote | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const lines = (JSON.parse(key) as [string, number][]).map(([itemCode, qty]) => ({ itemCode, qty }))
    if (!enabled || lines.length === 0) {
      setQuote(null)
      setLoading(false)
      setError(null)
      return
    }
    const controller = new AbortController()
    setLoading(true)
    setError(null)
    const timer = window.setTimeout(() => {
      fetchCartQuote(lines, { customer: options.customer, signal: controller.signal })
        .then((q) => {
          if (controller.signal.aborted) return
          setQuote(q)
          setLoading(false)
        })
        .catch((err: unknown) => {
          if (controller.signal.aborted) return
          setQuote(null)
          setError(err instanceof ApiError ? err.message : 'Could not estimate GST.')
          setLoading(false)
        })
    }, DEBOUNCE_MS)
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [key, enabled, options.customer])

  return { quote, loading, error }
}
