# Feasibility check: tax and totals on portal orders

**Date:** 2026-12-06 · **Site:** ERPNext TEST site (`ERPNEXT_BASE_URL` = test…) · **Token:** existing Users-scoped service token (`ERPNEXT_USER_API_KEY`, the one `orders_service` uses)
**Method:** GET requests only. No documents were created, updated, submitted, cancelled or deleted. Customer names, GSTINs and addresses are not reproduced here. The only real amounts shown are those of SO-UM-2526-02338.

## Headline finding

**The orders our portal creates have no tax.** We checked the last 200 Sales Orders. All 10 created by our token user have `taxes_and_charges` set by ERPNext (e.g. "Output GST Out-state - UMPL") but an **empty `taxes` child table**, so `total_taxes_and_charges = 0` and `grand_total = net_total`. This holds for drafts and for submitted orders. The Sales Invoices raised later are taxed (5% effective), so what the portal shows for an order is lower than what is invoiced.

SO-UM-2526-02338 does carry taxes (CGST 2.5% + SGST 2.5%), but our token did **not** create it: its `owner` is a different user. It cannot show what our API produces.

## Summary table

| Item | Result | Evidence | Action needed |
|---|---|---|---|
| Taxes auto-applied on API orders | **Problem** | Our 10 orders: `taxes_and_charges` filled in, `taxes` rows = 0, tax = 0. The 173 orders created by other users in the same sample are taxed. `erpnext.accounts.party.set_taxes` returns `null` for our customers, because neither customers nor addresses have a `tax_category` and no template is marked default. | Backend must choose the template (In-state or Out-state) and send the `taxes` rows itself in the create payload. |
| Invoice read | OK | Sales Invoice list (5 rows) and a single invoice read both returned 200. The single invoice has 1 taxes row. `has_permission` read = true. The old 403 in memory and in the `get_order_detail` comment is out of date. | Remove the stale "permission gap" comments. Optionally show invoice tax and net. |
| Draft delete | **Problem** | `has_permission(Sales Order, delete)` = **false**. This agrees with the earlier draft-delete 403. Reject (`PUT /portal/orders/{name}/reject` → `erpnext_delete_doc`) cannot succeed with this token. | Do not use throwaway drafts for cart preview. Either get Delete granted on Sales Order or change Reject to another method (see plan). |
| Address state | OK | First 10 customers with orders: 10 with billing state, 0 without, 10 with GSTIN. `Address.tax_category` is empty. | Use the billing state (or the GSTIN's first 2 digits) and compare it with the company state (24-Gujarat) to choose In-state or Out-state. |
| Item tax | Partly OK | The SO-02338 item has HSN `90211000` and 1 Item Tax row ("GST 5% - UMPL"). Of 5 other items, all have an HSN code and **0** Item Tax rows. 1 of 22 Item Groups has tax rows, so items probably inherit "GST 5%" from their group: every line on our orders has `item_tax_template = GST 5% - UMPL` and `item_tax_rate` IGST 5 / CGST 2.5 / SGST 2.5. | None for the 5% items. Items without a template would fall back to the 18% template rate, so confirm with Uteshiya that each item group has the right GST template. |
| Rounding | Unknown / mixed | Global Defaults: **403**. Our 10 orders have `disable_rounded_total = 0`, with `rounded_total` filled in. SO-02338 has `disable_rounded_total = 1`, so `rounded_total = 0`. Invoices have `rounded_total` filled in. Company `round_off_account` is set. Accounts Settings: `round_row_wise_tax = 0`. | Display `rounded_total` when it is non-zero, otherwise `grand_total`. |
| Default template | **Problem** | No Sales Taxes and Charges Template has `is_default = 1`. For company UMPL, "Output GST In-state - UMPL" (tax_category In-State: SGST 9 + CGST 9, On Net Total) and "Output GST Out-state - UMPL" (Out-State: IGST 18, On Net Total) both exist. Packing-charge variants and UMPLR (second company) and RCM templates also exist. | Choose the template in code by state. Do not rely on a default. |

Other data:
- Fetching one Sales Order took **1453 ms** (cold, first call). A 20-row Sales Order list took **132 ms**. Later single-method calls took 110–500 ms.
- `erpnext.controllers.accounts_controller.get_taxes_and_charges` (GET, read-only) returns a template's rows. For Out-state it returned `[IGST 18%, On Net Total]` in 500 ms.

## Permission errors (exact)

| DocType | Operation | Result |
|---|---|---|
| Global Defaults | read (GET `/api/resource/Global Defaults/Global Defaults`) | 403 PermissionError |
| System Settings | read (GET `/api/resource/System Settings/System Settings`) | 403 PermissionError |
| Sales Order | delete (from `frappe.client.has_permission`; not attempted) | has_permission = false. Matches the earlier 403 on draft delete. |

Readable with this token: Sales Order (read, create, write, submit, cancel = true), Sales Invoice read, Sales Taxes and Charges Template read, Tax Category, Item Tax Template, Item, Item Group, Address, Company, Accounts Settings.

## Part B1: SO-UM-2526-02338 (the only real figures in this report)

| Field | Value |
|---|---|
| taxes_and_charges | Output GST In-state - UMPL |
| total / net_total | 3400.00 / 3400.00 |
| total_taxes_and_charges | 170.00 |
| grand_total | 3570.00 |
| rounding_adjustment / rounded_total | 0.00 / 0.00 (disable_rounded_total = 1) |
| discount_amount | 0.00 (apply_discount_on "Grand Total", additional_discount_percentage 0) |
| currency | INR |
| docstatus | 1 |
| naming series | `SO-.company_series.-.fiscal.-.` → prefix `SO-UM-2526-` |
| taxes rows | SGST, Output Tax SGST - UMPL, rate 2.5, 85.00, On Net Total · CGST, Output Tax CGST - UMPL, rate 2.5, 85.00, On Net Total |

**Taxes applied automatically: no** (not for orders our API creates). SO-02338 has taxes, but our token user did not create it. Its `taxes_and_charges` is "Output GST In-state - UMPL". The template rate is 9 + 9, but the item's "GST 5%" Item Tax Template overrides it to 2.5 + 2.5.

B2 (10 most recent orders, anonymised as Customers 1–3): all use "Output GST Out-state - UMPL", all have 0% tax, all have `rounded_total` filled in, and all 10 were created by our token. None is taxed differently from the others: all are at 0.

## Part A: codebase answers

1. **Sales Order creation:** [backend/app/routers/portal.py:195](backend/app/routers/portal.py#L195) `create_sales_order` sends `{customer, branch: "CTM", transaction_date, delivery_date, items: [{item_code, qty, rate}], sales_team}` ([portal.py:254-262](backend/app/routers/portal.py#L254-L262)). It does **not** send `taxes_and_charges`, `taxes`, `discount_amount`, `apply_discount_on` or `additional_discount_percentage`. Rates come from the server-side Item Price lookup. A distributor's order is then submitted through `set_order_docstatus(…, 1)`. A Sales Person's order stays a draft.
2. **Where amounts are shown:**
   - Backend reads `grand_total` in: `orders_service._shape_order_rows`, `list_orders`, `list_orders_in_range`, `completed_orders_summary` (sums it into `total_value`), `distributor_performance_in_range`, `open_orders_summary` (`sum(grand_total)`), `list_invoices` (`grand_total`, `outstanding_amount`), `_find_linked_invoices_batch`, `outstanding_for_customer` (`outstanding_amount`); `analytics_service.revenue_trend`; `reports_service` (two reports); portal `/invoices` KPIs ([portal.py:635-637](backend/app/routers/portal.py#L635-L637)).
   - `get_order_detail` returns only line `rate`/`amount`. It returns **no** order-level total, net, tax or grand total.
   - `item_rollup_in_range` reads the line `amount` (pre-tax).
   - **Backend computes totals itself, pre-tax:** [portal.py:292](backend/app/routers/portal.py#L292) `grand_total = sum(qty*rate)` for the approval-request email. In `email_service.send_order_confirmation_email` ([email_service.py:1099](backend/app/email_service.py#L1099)), `total = sum(qty*rate)`, labelled "Total (before taxes)" in the text version. The HTML line totals use `qty*rate` ([email_service.py:260](backend/app/email_service.py#L260), [576](backend/app/email_service.py#L576)).
   - Frontend reads `grand_total` (mapped to `grandTotal`) in AdminDashboard, admin/Orders (list and invoice), DistActiveOrders, DistCompletedOrders, DistInvoices, DistributorDashboard, sales/OrderHistory, PendingApprovals, SalesPersonDashboard. It also reads `total_value`, `outstanding_amount` and `total_invoiced`.
   - **Frontend computes totals itself (every place):**
     - [CartContext.tsx:60](src/context/CartContext.tsx#L60) `subtotal = Σ price*qty`
     - [CartDrawer.tsx:133](src/components/distributor/CartDrawer.tsx#L133) line `price*qty`, [:151](src/components/distributor/CartDrawer.tsx#L151) "Subtotal"
     - [CreateOrder.tsx:249](src/components/sales/CreateOrder.tsx#L249), [:260](src/components/sales/CreateOrder.tsx#L260), [:395](src/components/sales/CreateOrder.tsx#L395), [:406](src/components/sales/CreateOrder.tsx#L406) (and hard-coded text "Final tax will be calculated by the system" at [:408](src/components/sales/CreateOrder.tsx#L408))
     - Order detail drawers that show **Σ line amount as "Grand Total"/"Value"**: [admin/Orders.tsx:157](src/components/admin/Orders.tsx#L157), [DistActiveOrders.tsx:101](src/components/distributor/DistActiveOrders.tsx#L101), [DistributorDashboard.tsx:231](src/components/distributor/DistributorDashboard.tsx#L231), [sales/OrderHistory.tsx:82](src/components/sales/OrderHistory.tsx#L82). Once orders carry tax, these will disagree with the list's `grand_total`.
   - **No code anywhere applies a GST rate**: no 0.05, 0.18 or 1.18 and no tax maths.
3. **Cancelled cart / drafts:**
   - The cart is React state in memory only (`CartContext`, no localStorage). Clearing or abandoning it makes no ERPNext call, and nothing is created until checkout.
   - Drafts can be left behind in two ways. (a) A Sales Person's order is a draft by design until the distributor approves it. (b) If the submit fails during a distributor checkout, the draft remains and the response reports "Draft" ([portal.py:268-271](backend/app/routers/portal.py#L268-L271)).
   - The only DELETE to ERPNext is `erpnext_delete_doc` ([erpnext_client.py:299](backend/app/erpnext_client.py#L299)), called from `orders_service.delete_draft_order` ([orders_service.py:393-413](backend/app/orders_service.py#L393-L413)) by Reject ([portal.py:719](backend/app/routers/portal.py#L719)). The token has no delete permission, so a rejected draft is never actually removed.
   - (The frontend's only `DELETE` is for offers, which are stored locally in SQLite.)
4. **Currency:** INR (₹) everywhere. The shared helper is `formatInr` in [src/utils/currency.ts](src/utils/currency.ts). It shows `₹` + `toLocaleString('en-IN')` with no fixed decimals, and abbreviates to `₹x.xL` at 1 lakh or more and `₹x.xCr` at 1 crore or more. 15 components import it. Two files define their own local copy with no abbreviation and no fixed decimals: [admin/Orders.tsx:21](src/components/admin/Orders.tsx#L21) and [admin/ProductCatalogue.tsx:19](src/components/admin/ProductCatalogue.tsx#L19). Emails use Python `₹{x:,.2f}`, which is Western grouping with 2 decimals, not Indian grouping.

## Recommended implementation plan

**1. Backend helper (new `tax_service.py`):**
- `resolve_sales_tax_template(customer, company) -> str`. Read the customer's billing Address (`state`, `gstin`) and compare its state code with the company's state (Gujarat, 24). Same state gives "Output GST In-state - UMPL"; a different state gives "Output GST Out-state - UMPL". If neither state nor GSTIN is available, raise a clear error rather than guess. Keep template names in `config.py`.
- `template_rows(name)`: call `erpnext.controllers.accounts_controller.get_taxes_and_charges` (verified working with GET) and cache the result for 10 minutes, like `distinct_statuses`.
- `estimate_totals(items, template_rows, item_tax_rates)`: for each line, use `item_tax_rate[account_head]` from the item's Item Tax Template when present (5% here), otherwise the template rate. Apply "On Net Total" only and return `{net_total, taxes:[{description, rate, amount}], total_taxes, grand_total, rounded_total}`, rounding to 2 decimals per row the way ERPNext does (`round_row_wise_tax = 0`). Read `item_tax_rate` from Item → Item Tax / Item Group taxes → Item Tax Template.
- **Unverified:** the Item Tax Template child rows for "GST 5% - UMPL" read back empty, while order lines show `item_tax_rate` 5. Test resolution through Item Group before relying on it.

**2. Endpoints:**
- `POST /portal/sales-orders` ([portal.py:195](backend/app/routers/portal.py#L195)): add `taxes_and_charges` and the `taxes` rows to the payload. ERPNext then calculates the authoritative amounts. Return `net_total`, `total_taxes_and_charges`, `grand_total` and `rounded_total` from the created doc in `SalesOrderCreateOut`. This needs one test write on the TEST site, approved separately, to confirm ERPNext keeps the rows and applies the 5% item override.
- New `POST /portal/cart/quote` (read-only for ERPNext): takes `[{item_code, qty}]`, resolves prices with the existing `_scoped_prices_by_item_code`, and returns `estimate_totals`.
- `get_order_detail` / `OrderDetailOut`: add `net_total`, `total_taxes_and_charges`, `taxes[]`, `grand_total`, `rounded_total`.
- Emails ([portal.py:292](backend/app/routers/portal.py#L292), `send_order_confirmation_email`): use the created doc's `grand_total` instead of `Σ qty*rate`.
- `list_invoices`: optionally add `net_total` and `total_taxes_and_charges`. Update the stale permission-gap comments.

**3. Components:**
- CartDrawer and sales/CreateOrder (both cart and review steps): call `/cart/quote` (debounced) and show Subtotal / CGST+SGST or IGST / Grand Total. Remove "Final tax will be calculated by the system." Keep `CartContext.subtotal` only as an optimistic placeholder.
- The four order-detail drawers (admin/Orders, DistActiveOrders, DistributorDashboard, sales/OrderHistory): stop summing line amounts and use the API's `grand_total` plus a tax breakdown.
- Replace the local `formatInr` copies in admin/Orders and ProductCatalogue with the shared helper. Add a precise `formatInrExact` (2 decimals, en-IN) for invoices, carts and totals, keeping the abbreviated form for KPIs.

**4. Cart-review total: use the backend estimate, not a draft.**
- Throwaway drafts are ruled out. The token cannot delete Sales Orders, so every abandoned preview would leave an orphan draft. Drafts also show up in distributors' Pending Approvals (docstatus 0 filter) and use up naming-series numbers.
- Use the backend `/cart/quote` estimate built from the same template and item-tax data ERPNext uses. After creation, show ERPNext's own figures from the create response.
- Label the cart figure "Estimated total incl. GST". Optionally log when the estimate and the created order's `grand_total` differ by more than ₹1.

**Questions for Uteshiya / ERPNext admin:**
- (a) Grant Delete on Sales Order to the portal role, or agree that Reject should do something else (for example add a "Rejected" tag/comment and leave the draft).
- (b) Set `tax_category` on customer addresses or customers, or mark a default template, so that ERPNext's own `set_taxes` resolves a template.
- (c) Confirm that every item group or item has the correct GST Item Tax Template.
- (d) Grant read on Global Defaults if rounding policy matters.
- (e) Decide whether the 10 existing untaxed test orders should be fixed in ERPNext. This report did not touch them.
