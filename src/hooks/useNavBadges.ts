import { useEffect, useState } from 'react'
import { fetchActiveOrders } from '../api/portalApi'
import type { Screen } from '../config/navigation'
import { clearAsyncDataCache, useAsyncData } from './useAsyncData'

export type NavBadges = Partial<Record<Screen, number>>

// TODO(follow-up): back this with a real count (pending user approvals, ...)
// once there's an endpoint for it.
export function useAdminNavBadges(): NavBadges {
  return {}
}

const DIST_ACTIVE_ORDERS_BADGE_CACHE_KEY = 'nav:dist-active-orders-count'
// DistributorPortal (and its badge hook) stays mounted across every
// /distributor/* route change — a plain window event is the simplest way
// for a page rendered as its child route to tell that persistent hook
// instance, and an already-mounted Dashboard, "the counts may have changed"
// without threading a callback down through Layout.
const ORDERS_CHANGED_EVENT = 'dist-orders-changed'
// Orders can also change outside this tab (a Sales Person's draft, ERPNext
// itself), so returning to the tab refreshes too, at most once a minute.
const TAB_RETURN_REFRESH_MS = 60_000
let lastOrdersRefresh = Date.now()

/** Call after an action that changes this distributor's orders (placing,
 * approving or rejecting one). Drops the cached Dashboard sections and the
 * sidebar badge, then tells every mounted consumer to refetch. */
export function refreshDistributorOrders(): void {
  lastOrdersRefresh = Date.now()
  clearAsyncDataCache(DIST_ACTIVE_ORDERS_BADGE_CACHE_KEY)
  clearAsyncDataCache('dist-dashboard:')
  window.dispatchEvent(new Event(ORDERS_CHANGED_EVENT))
}

if (typeof document !== 'undefined') {
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible' && Date.now() - lastOrdersRefresh > TAB_RETURN_REFRESH_MS) {
      refreshDistributorOrders()
    }
  })
}

/** Bumps on every refreshDistributorOrders() — add it to useAsyncData deps
 * so an already-mounted section refetches after its cache was dropped. */
export function useDistributorOrdersVersion(): number {
  const [version, setVersion] = useState(0)

  useEffect(() => {
    const onChange = () => setVersion((v) => v + 1)
    window.addEventListener(ORDERS_CHANGED_EVENT, onChange)
    return () => window.removeEventListener(ORDERS_CHANGED_EVENT, onChange)
  }, [])

  return version
}

export function useDistributorNavBadges(): NavBadges {
  const ordersVersion = useDistributorOrdersVersion()

  // page_size=1 — only `total` is used, so this is the lightest call that
  // still goes through the real scoped Active Orders endpoint.
  const active = useAsyncData(
    () => fetchActiveOrders({ pageSize: 1 }),
    [ordersVersion],
    DIST_ACTIVE_ORDERS_BADGE_CACHE_KEY,
  )
  return {
    // undefined while loading / on error — Layout's `Boolean(badge)` check
    // already hides it rather than flashing a 0.
    'dist-active-orders': active.data?.total,
  }
}
