"""GST on portal Sales Orders.

ERPNext stays the source of truth for final amounts. Orders created over
REST get `taxes_and_charges` filled in by ERPNext but an EMPTY taxes table
(verified on TEST, see FEASIBILITY_tax_and_totals.md), so the create path
sends the template's rows itself and ERPNext then computes the amounts.
`estimate_totals` is only for the cart screen ("Estimated").

How the estimate mirrors ERPNext (erpnext/controllers/taxes_and_totals.py):
- line net = round2(qty * rate); net_total = sum of line nets
- each "On Net Total" tax row: per line, rate = the line's item_tax_rate for
  that row's account_head if present, else the template row rate; the
  unrounded per-line amounts are summed, then rounded to 2 places per row
  (Accounts Settings round_row_wise_tax = 0)
- grand_total = net_total + sum(rows); rounded_total = grand_total rounded
  to the whole rupee (INR smallest_currency_fraction_value = 0)
- all rounding is half to even (frappe's default; see money.py)
"""

import asyncio
import json
import logging
import re
import time
from datetime import date
from decimal import Decimal
from typing import Any

from .config import settings
from .erpnext_client import erpnext_call_method_get, erpnext_get_list
from .money import ZERO, q0, q2, to_decimal

logger = logging.getLogger("tax")

_CACHE_TTL_SECONDS = 600
_template_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_item_tax_cache: dict[tuple[str, str, str], tuple[float, dict[str, Any]]] = {}


class TaxResolutionError(Exception):
    """The tax template cannot be chosen without guessing (no billing
    address, or one with neither a state nor a GSTIN)."""


# --- template choice ---------------------------------------------------------


def _norm_state(name: str) -> str:
    # "24-Gujarat" / " gujarat " -> "gujarat"
    return re.sub(r"\s+", " ", re.sub(r"^\d{1,2}\s*-\s*", "", name.strip())).casefold()


def choose_template(address: dict[str, Any] | None) -> str:
    """In-state or Out-state template for a billing address: compare the
    GSTIN's 2-digit state code with the company's, else the state name.
    Raises TaxResolutionError rather than guess."""
    if not address:
        raise TaxResolutionError("No billing address found for this customer in ERPNext.")
    gstin = (address.get("gstin") or "").strip()
    state = (address.get("state") or "").strip()
    if len(gstin) >= 2 and gstin[:2].isdigit():
        same_state = gstin[:2] == settings.company_gst_state_code
    elif state:
        same_state = _norm_state(state) == _norm_state(settings.company_gst_state)
    else:
        raise TaxResolutionError("The customer's billing address has neither a state nor a GSTIN in ERPNext.")
    return settings.tax_template_in_state if same_state else settings.tax_template_out_state


async def _billing_address(customer: str) -> dict[str, Any] | None:
    rows = await erpnext_get_list(
        "Address",
        filters=[
            ["Dynamic Link", "link_doctype", "=", "Customer"],
            ["Dynamic Link", "link_name", "=", customer],
            ["address_type", "=", "Billing"],
            ["disabled", "=", 0],
        ],
        fields=["name", "state", "gstin", "is_primary_address"],
        # Table-qualified: the Dynamic Link join makes a bare `modified` ambiguous (ERPNext 500).
        order_by="`tabAddress`.is_primary_address desc, `tabAddress`.modified desc",
        limit_page_length=20,
        use_user_token=True,
    )
    return rows[0] if rows else None


async def resolve_sales_tax_template(customer: str, company: str | None = None) -> str:
    """The Sales Taxes and Charges Template for `customer`'s orders under
    `company` (the configured portal company; the templates are per company)."""
    company = company or settings.erpnext_company
    if company != settings.erpnext_company:
        raise TaxResolutionError(f"No GST templates are configured for company {company}.")
    return choose_template(await _billing_address(customer))


async def template_rows(template_name: str) -> list[dict[str, Any]]:
    """The template's tax rows via erpnext.controllers.accounts_controller.
    get_taxes_and_charges (read-only GET), cached for 10 minutes."""
    hit = _template_cache.get(template_name)
    if hit and time.time() - hit[0] < _CACHE_TTL_SECONDS:
        return hit[1]
    message = await erpnext_call_method_get(
        "erpnext.controllers.accounts_controller.get_taxes_and_charges",
        {"master_doctype": "Sales Taxes and Charges Template", "master_name": template_name},
    )
    rows = [
        {
            "charge_type": r.get("charge_type"),
            "account_head": r.get("account_head"),
            "description": r.get("description") or r.get("account_head"),
            "rate": r.get("rate") or 0,
        }
        for r in (message or [])
    ]
    if not rows:
        raise TaxResolutionError(f"Tax template {template_name} has no tax rows in ERPNext.")
    _template_cache[template_name] = (time.time(), rows)
    return rows


# --- item tax ----------------------------------------------------------------


def _parse_item_tax_rate(raw: Any) -> dict[str, Decimal] | None:
    if not raw:
        return None
    data = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(data, dict) or not data:
        return None
    return {str(k): to_decimal(v) for k, v in data.items()}


async def item_tax_info(item_code: str, customer: str, company: str | None = None) -> dict[str, Any]:
    """{item_tax_template, item_tax_rate: {account_head: Decimal} | None,
    fallback: bool} from ERPNext's own get_item_details (read-only GET), the
    authoritative resolution of Item / Item Group tax inheritance. Cached per
    item for 10 minutes. On failure or a missing field, item_tax_rate is None
    (the template rates apply) and a warning is logged."""
    company = company or settings.erpnext_company
    key = (item_code, company, customer)
    hit = _item_tax_cache.get(key)
    if hit and time.time() - hit[0] < _CACHE_TTL_SECONDS:
        return hit[1]
    args = {
        "item_code": item_code,
        "company": company,
        "customer": customer,
        "doctype": "Sales Order",
        "transaction_date": date.today().isoformat(),
        "qty": 1,
        "currency": "INR",
        "conversion_rate": 1,
    }
    try:
        message = await erpnext_call_method_get("erpnext.stock.get_item_details.get_item_details", {"args": args})
        rates = _parse_item_tax_rate((message or {}).get("item_tax_rate"))
    except Exception as exc:  # noqa: BLE001 - any failure falls back to template rates
        logger.warning("item_tax_info(%s) failed, using template rates: %s", item_code, exc)
        return {"item_tax_template": None, "item_tax_rate": None, "fallback": True}
    info = {
        "item_tax_template": (message or {}).get("item_tax_template"),
        "item_tax_rate": rates,
        "fallback": rates is None,
    }
    if rates is None:
        logger.warning("item_tax_info(%s): no item_tax_rate from ERPNext, using template rates", item_code)
    _item_tax_cache[key] = (time.time(), info)
    return info


# --- totals ------------------------------------------------------------------


def _pct(rate: Decimal) -> str:
    text = format(rate.normalize(), "f")
    return f"{text}%"


def compute_totals(template: str, rows: list[dict[str, Any]], lines: list[dict[str, Any]]) -> dict[str, Any]:
    """Pure ERPNext-mirroring calculation. `lines`: [{item_code, qty, rate,
    item_tax_rate: {account_head: Decimal} | None}]."""
    nets = [q2(to_decimal(l["qty"]) * to_decimal(l["rate"])) for l in lines]
    net_total = sum(nets, ZERO)
    taxes = []
    for row in rows:
        if row.get("charge_type") != "On Net Total":
            raise TaxResolutionError(f"Unsupported tax charge type {row.get('charge_type')!r} in {template}.")
        head = row["account_head"]
        template_rate = to_decimal(row.get("rate"))
        raw = ZERO
        used: list[Decimal] = []
        for line, net in zip(lines, nets):
            item_rates = line.get("item_tax_rate")
            rate = item_rates[head] if item_rates and head in item_rates else template_rate
            if rate not in used:
                used.append(rate)
            raw += rate / Decimal(100) * net
        taxes.append(
            {
                "description": row.get("description") or head,
                "account_head": head,
                "rate_label": " / ".join(_pct(r) for r in used) if used else _pct(template_rate),
                "amount": q2(raw),
            }
        )
    total_taxes = sum((t["amount"] for t in taxes), ZERO)
    grand_total = net_total + total_taxes
    rounded_total = q0(grand_total)
    return {
        "template": template,
        "net_total": net_total,
        "taxes": taxes,
        "total_taxes": total_taxes,
        "grand_total": grand_total,
        "rounded_total": rounded_total,
        "rounding_adjustment": rounded_total - grand_total,
        "payable": rounded_total if rounded_total else grand_total,
    }


async def estimate_totals(customer: str, company: str | None, lines: list[dict[str, Any]]) -> dict[str, Any]:
    """Cart estimate. `lines`: [{item_code, qty, rate}]. Read-only toward
    ERPNext. Adds `item_tax_fallbacks`: item codes priced at template rates
    because ERPNext gave no item_tax_rate."""
    company = company or settings.erpnext_company
    template = await resolve_sales_tax_template(customer, company)
    rows, infos = await asyncio.gather(
        template_rows(template),
        asyncio.gather(*[item_tax_info(l["item_code"], customer, company) for l in lines]),
    )
    enriched = [{**l, "item_tax_rate": info["item_tax_rate"]} for l, info in zip(lines, infos)]
    result = compute_totals(template, rows, enriched)
    result["item_tax_fallbacks"] = sorted({l["item_code"] for l, info in zip(lines, infos) if info["fallback"]})
    return result


def payable(doc: dict[str, Any]) -> Decimal:
    """What the customer pays: rounded_total if non-zero, else grand_total."""
    rounded = to_decimal(doc.get("rounded_total"))
    return rounded if rounded else to_decimal(doc.get("grand_total"))


def effective_rate_label(tax_row: dict[str, Any]) -> str:
    """The rate(s) ERPNext actually applied on a document tax row, from its
    item_wise_tax_detail ({item: [rate, amount]} or {item: {"tax_rate": ..}}).
    The row's own `rate` is the TEMPLATE rate (e.g. 18%) even when an item tax
    template overrides it (e.g. 5%), so it must not be shown as the rate.
    Returns "" when the detail is missing or unreadable."""
    raw = tax_row.get("item_wise_tax_detail")
    try:
        detail = json.loads(raw) if isinstance(raw, str) and raw else raw
    except ValueError:
        return ""
    if not isinstance(detail, dict) or not detail:
        return ""
    rates: list[Decimal] = []
    for value in detail.values():
        if isinstance(value, (list, tuple)) and value:
            rate = to_decimal(value[0])
        elif isinstance(value, dict) and "tax_rate" in value:
            rate = to_decimal(value["tax_rate"])
        else:
            return ""
        if rate not in rates:
            rates.append(rate)
    return " / ".join(_pct(r) for r in sorted(rates))


def doc_totals(doc: dict[str, Any]) -> dict[str, Any]:
    """Totals block of an ERPNext Sales Order / Sales Invoice (single-doc
    fetch: list calls don't return the taxes child table)."""
    return {
        "net_total": to_decimal(doc.get("net_total")),
        "total_taxes_and_charges": to_decimal(doc.get("total_taxes_and_charges")),
        "taxes": [
            {
                "description": t.get("description") or t.get("account_head") or "",
                "rate": to_decimal(t.get("rate")),  # template rate; display rate_label instead
                "rate_label": effective_rate_label(t),
                "tax_amount": to_decimal(t.get("tax_amount")),
            }
            for t in doc.get("taxes") or []
        ],
        "grand_total": to_decimal(doc.get("grand_total")),
        "rounded_total": to_decimal(doc.get("rounded_total")),
        "rounding_adjustment": to_decimal(doc.get("rounding_adjustment")),
        "payable": payable(doc),
    }
