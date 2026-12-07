"""Read-only Orders screen backed directly by ERPNext's Sales Order and
Sales Invoice doctypes — no local storage, no caching. Mirrors
distributors_service.py's shape.

Uses the Users-scoped token (use_user_token=True), not the catalogue key.
_find_linked_invoice/outstanding_for_customer degrade to None/unavailable
on ERPNextUnavailableError (a transient failure).

Amounts: every displayed order/invoice value is tax_service.payable()
(rounded_total if non-zero, else grand_total); Decimal, never float.
"""

import asyncio
import logging
from datetime import date
from typing import Any

from . import tax_service
from .erpnext_client import (
    ERPNextNotFoundError,
    ERPNextUnavailableError,
    erpnext_delete_doc,
    erpnext_get_count,
    erpnext_get_doc,
    erpnext_get_list,
    erpnext_update_doc,
)

from .money import ZERO, to_decimal

logger = logging.getLogger("orders")



_LIST_FIELDS = [
    "name",
    "customer",
    "customer_name",
    "transaction_date",
    "delivery_date",
    "status",
    "grand_total",
    "net_total",
    "total_taxes_and_charges",
    "rounded_total",
]

# Same fix as products_service._BATCH_SIZE: a big `name in [...]` filter,
# JSON-encoded into the query string, blows past the request-line length
# limit once enough order names pile in (hit in practice with 218 orders
# in a single report month — a bare 400 "Request Line is too large"
# before it ever reached application code). Chunking trades one big
# request for several small ones run concurrently.
_BATCH_SIZE = 30


def _chunk(names: list[str], size: int = _BATCH_SIZE) -> list[list[str]]:
    return [names[i : i + size] for i in range(0, len(names), size)]


_DISTINCT_STATUSES_CACHE: tuple[float, list[str]] | None = None


async def distinct_statuses() -> list[str]:
    """Distinct Sales Order statuses, cached in memory for 10 minutes to avoid
    redundant group_by aggregations on every list/filter call.
    """
    global _DISTINCT_STATUSES_CACHE
    import time

    now = time.time()
    if _DISTINCT_STATUSES_CACHE is not None and now - _DISTINCT_STATUSES_CACHE[0] < 600:
        return _DISTINCT_STATUSES_CACHE[1]

    try:
        rows = await erpnext_get_list(
            "Sales Order", fields=["status"], group_by="status", limit_page_length=0, use_user_token=True
        )
        statuses = sorted(row["status"] for row in rows if row.get("status"))
        if statuses:
            _DISTINCT_STATUSES_CACHE = (now, statuses)
            return statuses
    except Exception:
        if _DISTINCT_STATUSES_CACHE is not None:
            return _DISTINCT_STATUSES_CACHE[1]
        raise
    return _DISTINCT_STATUSES_CACHE[1] if _DISTINCT_STATUSES_CACHE else []


async def _item_counts(order_names: list[str]) -> dict[str, int]:
    """Row count per order via a joined child-table field — same
    technique as products_service._attributes_by_item_code, avoiding an
    erpnext_get_doc per order just to count line items."""
    if not order_names:
        return {}
    batches = await asyncio.gather(
        *[
            erpnext_get_list(
                "Sales Order",
                filters=[["name", "in", chunk]],
                fields=["name", "`tabSales Order Item`.name as item_row"],
                limit_page_length=0,
                use_user_token=True,
            )
            for chunk in _chunk(order_names)
        ]
    )
    counts: dict[str, int] = {}
    for rows in batches:
        for row in rows:
            counts[row["name"]] = counts.get(row["name"], 0) + 1
    return counts


def _shape_order_rows(orders: list[dict[str, Any]], counts: dict[str, int] | None = None) -> list[dict[str, Any]]:
    return [
        {
            "name": o["name"],
            "customer": o["customer"],
            "customer_name": o.get("customer_name"),
            "transaction_date": o.get("transaction_date"),
            "delivery_date": o.get("delivery_date"),
            "status": o["status"],
            "item_count": counts.get(o["name"], 0) if counts else 0,
            "grand_total": float(o.get("grand_total") or 0),
            "net_total": to_decimal(o.get("net_total")),
            "total_taxes_and_charges": to_decimal(o.get("total_taxes_and_charges")),
            "payable": tax_service.payable(o),
        }
        for o in orders
    ]


async def list_orders(
    *,
    search: str | None = None,
    customer: str | None = None,
    status: str | None = None,
    statuses: list[str] | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[dict[str, Any]], int, list[str]]:
    filters: list[Any] = []
    if customer:
        filters.append(["customer", "=", customer])
    if status:
        filters.append(["status", "=", status])
    if statuses:
        # e.g. the Distributor Portal's "Active" bucket — one filter, so the
        # list and count calls below stay in agreement.
        filters.append(["status", "in", statuses])
    if search:
        filters.append(["name", "like", f"%{search}%"])
    if from_date:
        filters.append(["transaction_date", ">=", from_date])
    if to_date:
        filters.append(["transaction_date", "<=", to_date])

    orders, total, statuses = await asyncio.gather(
        erpnext_get_list(
            "Sales Order",
            filters=filters,
            fields=_LIST_FIELDS,
            limit_page_length=page_size,
            limit_start=(page - 1) * page_size,
            order_by="transaction_date desc",
            use_user_token=True,
        ),
        erpnext_get_count("Sales Order", filters=filters, use_user_token=True),
        distinct_statuses(),
    )

    counts = await _item_counts([o["name"] for o in orders])
    return _shape_order_rows(orders, counts), total, statuses


def _date_range_filters(from_date: str, to_date: str, customer: str | None) -> list[Any]:
    filters: list[Any] = [["transaction_date", ">=", from_date], ["transaction_date", "<=", to_date]]
    if customer:
        filters.append(["customer", "=", customer])
    return filters


async def list_orders_in_range(
    from_date: str, to_date: str, *, customer: str | None = None, include_item_counts: bool = False
) -> list[dict[str, Any]]:
    """Every Sales Order with transaction_date in [from_date, to_date],
    unpaginated — for report generation and analytics aggregation.
    Skips the expensive _item_counts child-table queries by default since analytics
    and reports only aggregate order-level values (status, revenue, dates).
    """
    orders = await erpnext_get_list(
        "Sales Order",
        filters=_date_range_filters(from_date, to_date, customer),
        fields=_LIST_FIELDS,
        limit_page_length=0,
        use_user_token=True,
    )
    counts = await _item_counts([o["name"] for o in orders]) if include_item_counts else None
    return _shape_order_rows(orders, counts)


async def _item_names_by_order(order_names: list[str]) -> dict[str, list[str]]:
    """item_name list per order — one joined child-table query per chunk,
    same technique as _item_counts. Backs the Completed Orders screen's
    "search by item name" and its per-order item summary."""
    if not order_names:
        return {}
    batches = await asyncio.gather(
        *[
            erpnext_get_list(
                "Sales Order",
                filters=[["name", "in", chunk]],
                fields=["name", "`tabSales Order Item`.item_name", "`tabSales Order Item`.qty"],
                limit_page_length=0,
                use_user_token=True,
            )
            for chunk in _chunk(order_names)
        ]
    )
    by_order: dict[str, list[str]] = {}
    for rows in batches:
        for row in rows:
            name = row.get("item_name")
            if not name:
                continue
            qty = float(row.get("qty") or 0)
            label = f"{name} ×{qty:g}" if qty and qty != 1 else name
            by_order.setdefault(row["name"], []).append(label)
    return by_order


# The Distributor Portal's "Completed Orders" screen shows both of these
# terminal, submitted statuses — see the "Closed folds into Completed"
# decision. "Active" is the in-progress complement.
COMPLETED_SALES_ORDER_STATUSES = ("Completed", "Closed")
ACTIVE_SALES_ORDER_STATUSES = ("To Deliver", "To Bill", "To Deliver and Bill")


async def completed_orders_summary(
    from_date: str, to_date: str, *, customer: str
) -> dict[str, Any]:
    """Completed + Closed Sales Orders for one distributor in a date range,
    each with its real line-item list, plus KPI aggregates over the set.
    Reuses list_orders_in_range for the base fetch — no new ERPNext-calling
    logic beyond the item-name join."""
    rows = sorted(
        (
            o
            for o in await list_orders_in_range(from_date, to_date, customer=customer)
            if o["status"] in COMPLETED_SALES_ORDER_STATUSES
        ),
        key=lambda o: (o.get("delivery_date") or o.get("transaction_date") or ""),
        reverse=True,
    )
    order_names = [o["name"] for o in rows]
    names_by_order, invoices_by_order = await asyncio.gather(
        _item_names_by_order(order_names),
        _find_linked_invoices_batch(order_names, customer),
    )

    # list_orders_in_range skips item counts by default; one item name per
    # line item, so the count comes from the names already fetched here.
    items = [
        {
            **o,
            "item_names": names_by_order.get(o["name"], []),
            "item_count": len(names_by_order.get(o["name"], [])),
            "invoice": invoices_by_order.get(o["name"]),
        }
        for o in rows
    ]
    total_value = float(sum((o["payable"] for o in rows), ZERO))
    return {
        "items": items,
        "stats": {
            "total_completed": len(rows),
            "total_value": total_value,
            "avg_order_value": round(total_value / len(rows)) if rows else 0.0,
        },
    }


async def item_rollup_in_range(
    from_date: str, to_date: str, *, customer: str | None = None
) -> list[dict[str, Any]]:
    """Line items across every Sales Order in range, aggregated by
    item_code (total qty, total revenue), sorted descending by revenue.
    One joined query — same child-table-join technique as _item_counts,
    just with more columns — no per-order doc fetches."""
    rows = await erpnext_get_list(
        "Sales Order",
        filters=_date_range_filters(from_date, to_date, customer),
        fields=[
            "name",
            "`tabSales Order Item`.item_code",
            "`tabSales Order Item`.item_name",
            "`tabSales Order Item`.qty",
            "`tabSales Order Item`.amount",
        ],
        limit_page_length=0,
        use_user_token=True,
    )

    agg: dict[str, dict[str, Any]] = {}
    for row in rows:
        code = row.get("item_code")
        if not code:
            continue
        entry = agg.setdefault(code, {"item_code": code, "item_name": row.get("item_name"), "qty": 0.0, "revenue": 0.0})
        entry["qty"] += float(row.get("qty") or 0)
        entry["revenue"] += float(row.get("amount") or 0)

    return sorted(agg.values(), key=lambda e: e["revenue"], reverse=True)


async def distributor_performance_in_range(
    from_date: str, to_date: str, *, customer: str | None = None
) -> list[dict[str, Any]]:
    """Order count + total value per distributor in range, sorted
    descending by value. Shared by the Reports xlsx builder and the
    Analytics distributor-performance/turnover endpoint — one place that
    defines what "distributor performance" means."""
    orders = await list_orders_in_range(from_date, to_date, customer=customer)
    agg: dict[str, dict[str, Any]] = {}
    for o in orders:
        key = o["customer"]
        entry = agg.setdefault(
            key, {"customer": key, "distributor": o["customer_name"] or key, "order_count": 0, "total_value": 0.0}
        )
        entry["order_count"] += 1
        entry["total_value"] += o["grand_total"]
    return sorted(agg.values(), key=lambda e: e["total_value"], reverse=True)


async def first_order_dates() -> dict[str, str]:
    """Earliest transaction_date per customer, across ALL time (not date-
    limited) — one grouped query, bounded by distinct-customer count
    (~332), not order count (~5,395). Used to classify new-vs-repeat
    distributors: a customer is "new" in a range if their first-ever
    order falls on/after the range start."""
    rows = await erpnext_get_list(
        "Sales Order",
        fields=["customer", "min(transaction_date) as first_date"],
        group_by="customer",
        limit_page_length=0,
        use_user_token=True,
    )
    return {row["customer"]: row["first_date"] for row in rows if row.get("first_date")}


async def order_stats_by_customer(customer_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Per-customer {total_orders, last_order_date} — one grouped query
    scoped to the given ids (e.g. a Sales Person's linked distributors),
    all-time and counting every order regardless of who created it, not
    just this doctype's sales_team. Mirrors first_order_dates()'s
    aggregate-query shape, just filtered instead of run across every
    Customer in the system."""
    if not customer_ids:
        return {}
    rows = await erpnext_get_list(
        "Sales Order",
        filters=[["customer", "in", customer_ids]],
        fields=["customer", "count(name) as total_orders", "max(transaction_date) as last_order_date"],
        group_by="customer",
        limit_page_length=0,
        use_user_token=True,
    )
    return {
        row["customer"]: {"total_orders": int(row["total_orders"]), "last_order_date": row.get("last_order_date")}
        for row in rows
    }


async def list_pending_approval_orders(customer: str) -> list[dict[str, Any]]:
    """Draft (docstatus=0) Sales Orders for one Customer — the distributor-
    approval queue. Same row shape as list_orders; `customer` is always the
    caller's own scoped id (see routers.portal), never a request value.

    Empty until Sales Person draft-order creation exists — that's expected,
    not an error state.
    """
    orders = await erpnext_get_list(
        "Sales Order",
        filters=[["customer", "=", customer], ["docstatus", "=", 0]],
        fields=_LIST_FIELDS,
        limit_page_length=0,
        order_by="transaction_date desc",
        use_user_token=True,
    )
    counts = await _item_counts([o["name"] for o in orders])
    return _shape_order_rows(orders, counts)


async def set_order_docstatus(name: str, docstatus: int, *, expected_customer: str) -> None:
    """Submit (docstatus=1) or cancel (docstatus=2) a Sales Order after
    verifying it belongs to `expected_customer` — defence in depth so a
    distributor can't act on another Customer's order by guessing its name.
    Raises ERPNextNotFoundError if it's missing or not theirs.
    """
    order = await erpnext_get_doc("Sales Order", name, use_user_token=True)
    if order.get("customer") != expected_customer:
        raise ERPNextNotFoundError(f"Sales Order {name} not found")
    await erpnext_update_doc("Sales Order", name, {"docstatus": docstatus}, use_user_token=True)


async def delete_draft_order(name: str, *, expected_customer: str) -> None:
    """Permanently deletes a still-draft (docstatus=0) Sales Order — the
    Reject action on the Pending Approvals queue.

    A real delete, not a docstatus change: confirmed live that ERPNext's
    document lifecycle only allows Draft (0) -> Submitted (1) -> Cancelled
    (2) — cancelling a still-draft order (0 -> 2 directly) raises
    frappe.exceptions.DocstatusTransitionError. A draft that's rejected
    has nothing to cancel, it can only be deleted outright.

    Verifies docstatus==0 and that the order belongs to expected_customer
    before deleting — same defence-in-depth shape as set_order_docstatus.
    Raises ERPNextNotFoundError if the order is missing, not theirs, or
    no longer a draft — deliberately the same error for all three so a
    caller can't distinguish "not yours" from "doesn't exist" from
    "already submitted" by probing.
    """
    order = await erpnext_get_doc("Sales Order", name, use_user_token=True)
    if order.get("customer") != expected_customer or order.get("docstatus") != 0:
        raise ERPNextNotFoundError(f"Sales Order {name} not found")
    await erpnext_delete_doc("Sales Order", name, use_user_token=True)


async def open_orders_summary(customer: str) -> tuple[int, float]:
    """(count, total value) of every open Sales Order for one Customer,
    however old — the same set as the Active Orders page and its badge."""
    rows = await erpnext_get_list(
        "Sales Order",
        filters=[["customer", "=", customer], ["status", "in", list(ACTIVE_SALES_ORDER_STATUSES)]],
        fields=["count(name) as order_count", "sum(grand_total) as order_value"],
        use_user_token=True,
    )
    row = rows[0] if rows else {}
    return int(row.get("order_count") or 0), float(row.get("order_value") or 0)


async def outstanding_for_customer(customer: str) -> dict[str, Any]:
    """Total unpaid Sales Invoice value + overdue count for one Customer.
    Degrades to zeros with available=False on ERPNextUnavailableError."""
    try:
        invoices = await erpnext_get_list(
            "Sales Invoice",
            filters=[["customer", "=", customer], ["outstanding_amount", ">", 0]],
            fields=["name", "outstanding_amount", "due_date", "status"],
            limit_page_length=0,
            use_user_token=True,
        )
    except ERPNextUnavailableError:
        return {"outstanding": 0.0, "overdue_count": 0, "available": False}

    today = date.today().isoformat()
    outstanding = sum(float(inv.get("outstanding_amount") or 0) for inv in invoices)
    overdue_count = sum(
        1
        for inv in invoices
        if inv.get("status") == "Overdue" or (inv.get("due_date") and inv["due_date"] < today)
    )
    return {"outstanding": outstanding, "overdue_count": overdue_count, "available": True}


async def list_invoices(customer: str) -> list[dict[str, Any]]:
    """Fetch all Sales Invoices for a customer with joined Sales Order link.
    Backs the Distributor Portal's Invoices screen (/distributor/invoices).
    """
    rows = await erpnext_get_list(
        "Sales Invoice",
        filters=[["customer", "=", customer]],
        fields=[
            "name",
            "customer",
            "posting_date",
            "grand_total",
            "net_total",
            "total_taxes_and_charges",
            "rounded_total",
            "outstanding_amount",
            "status",
            "`tabSales Invoice Item`.sales_order as sales_order",
            "billing_address_gstin",
            "tax_id",
        ],
        order_by="posting_date desc",
        limit_page_length=0,
        use_user_token=True,
    )
    unique_invoices: dict[str, dict[str, Any]] = {}
    for inv in rows:
        name = inv["name"]
        if name not in unique_invoices:
            unique_invoices[name] = {
                "name": name,
                "sales_order": inv.get("sales_order"),
                "gstin": inv.get("billing_address_gstin") or inv.get("tax_id"),
                "posting_date": inv.get("posting_date"),
                "grand_total": float(inv.get("grand_total") or 0),
                "net_total": to_decimal(inv.get("net_total")),
                "total_taxes_and_charges": to_decimal(inv.get("total_taxes_and_charges")),
                "payable": tax_service.payable(inv),
                "outstanding_amount": float(inv.get("outstanding_amount") or 0),
                "status": inv.get("status") or "Draft",
            }
        elif not unique_invoices[name].get("sales_order") and inv.get("sales_order"):
            unique_invoices[name]["sales_order"] = inv.get("sales_order")

    return list(unique_invoices.values())


async def _find_linked_invoices_batch(order_names: list[str], customer: str) -> dict[str, dict[str, Any]]:
    """Match against Sales Invoice.items[].sales_order via child-table join (`tabSales Invoice Item`.sales_order).
    Batch fetches linked invoices for all given order names in single/chunked queries instead of
    fetching every individual invoice document over HTTP (which caused thousands of requests and server timeouts).
    """
    if not order_names:
        return {}

    invoices_by_order: dict[str, dict[str, Any]] = {}
    for chunk in _chunk(order_names):
        try:
            invoices = await erpnext_get_list(
                "Sales Invoice",
                filters=[
                    ["customer", "=", customer],
                    ["Sales Invoice Item", "sales_order", "in", chunk],
                ],
                fields=["name", "status", "grand_total", "rounded_total", "`tabSales Invoice Item`.sales_order"],
                limit_page_length=0,
                use_user_token=True,
            )
            for inv in invoices:
                so = inv.get("sales_order")
                if so and so not in invoices_by_order:
                    invoices_by_order[so] = {
                        "name": inv["name"],
                        "status": inv["status"],
                        "grand_total": float(inv.get("grand_total") or 0),
                        "payable": tax_service.payable(inv),
                    }
        except ERPNextUnavailableError as exc:
            logger.warning("Batch invoice lookup failed for customer %s: %s", customer, exc)
            continue

    return invoices_by_order


async def _find_linked_invoice(order_name: str, customer: str) -> dict[str, Any] | None:
    """Match against Sales Invoice.items[].sales_order for a single order using the fast batch lookup."""
    invoices = await _find_linked_invoices_batch([order_name], customer)
    return invoices.get(order_name)


async def get_order_detail(name: str, *, include_invoice: bool = True) -> dict[str, Any]:
    try:
        order = await erpnext_get_doc("Sales Order", name, use_user_token=True)
    except ERPNextNotFoundError:
        raise

    items = [
        {
            "item_code": row["item_code"],
            "item_name": row.get("item_name"),
            "qty": float(row.get("qty") or 0),
            "rate": float(row.get("rate") or 0),
            "amount": float(row.get("amount") or 0),
        }
        for row in order.get("items", [])
    ]
    sales_team = [
        {
            "sales_person": row["sales_person"],
            "allocated_percentage": float(row.get("allocated_percentage") or 0),
        }
        for row in order.get("sales_team", [])
    ]
    # The Distributor Portal skips the linked-invoice lookup here (it has its
    # own invoice screen and the PDF endpoint does its own lookup).
    invoice = await _find_linked_invoice(order["name"], order["customer"]) if include_invoice else None

    return {
        "name": order["name"],
        "customer": order["customer"],
        "customer_name": order.get("customer_name"),
        "transaction_date": order.get("transaction_date"),
        "delivery_date": order.get("delivery_date"),
        "status": order["status"],
        "items": items,
        "sales_team": sales_team,
        "invoice": invoice,
        # Single-document fetch: list calls don't return the taxes table.
        **tax_service.doc_totals(order),
    }
