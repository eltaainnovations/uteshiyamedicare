# GST test orders left on the TEST site

**Created:** 2026-12-06 · **Site:** ERPNext TEST · **Customer:** 01001 only (the customer linked to portal account heyday@uteshiya.com)
**How:** the portal's real create path (`POST /portal/sales-orders` code), run from a script. Draft orders used the Sales Person path, which leaves them as drafts. Submitted orders used the distributor checkout path, which submits on create. Each order's PO number (`po_no`) says `PORTAL TAX TEST <n> - <scenario> - do not process`.
**Left as they are:** none of these orders was edited, cancelled or deleted afterwards. No other order or customer was touched (SO-UM-2526-02338 and SO-UM-2627-00805 were not touched).

Every order was read back from ERPNext and compared with the portal's own estimate (`estimate_totals`, the figure shown in the cart). **All 8 matched exactly: largest difference 0.00, for net, tax, grand total and rounded total.**

| Scenario | Order | Final status | Net / tax / grand / rounded | What to look at in the portal | Mismatch |
|---|---|---|---|---|---|
| 1. Two 5% items, qty 1 each | SO-UM-2627-00806 | Draft | 5859.00 / 292.95 / 6151.95 / 6152.00 | Distributor **Pending Approvals** list and order detail: Subtotal, IGST @ 5%, Rounded off +0.05, Total ₹6,152.00 | None |
| 2. Two 5% items, mixed qty (1 + 3) | SO-UM-2627-00807 | Submitted (To Deliver and Bill) | 11529.00 / 576.45 / 12105.45 / 12105.00 | Distributor **Active Orders**: list amount and order detail (Rounded off −0.45) | None |
| 3a. Rounding tie, ends .50 | SO-UM-2627-00809 | Submitted | 8170.00 / 408.50 / 8578.50 / 8578.00 | Active Orders detail. Rounded off −0.50: ERPNext rounds ties to the **even** rupee (banker's rounding) | None |
| 3b. Ends .49 (5% + "12%" + fallback line) | SO-UM-2627-00810 | Submitted | 11032.00 / 688.49 / 11720.49 / 11720.00 | Active Orders detail: tax label "IGST @ 5% / 18%", rounded **down** (−0.49) | None |
| 3c. Ends .51 (5% + fallback line) | SO-UM-2627-00811 | Submitted | 1965.00 / 189.51 / 2154.51 / 2155.00 | Active Orders detail: "IGST @ 5% / 18%", rounded **up** (+0.49) | None |
| 4. Fallback: 1 × 0201C.00503 (no item tax rate) + one 5% item | SO-UM-2627-00808 | Draft | 3321.00 / 229.23 / 3550.23 / 3550.00 | Pending Approvals detail: "IGST @ 5% / 18%". The 0201C line is taxed at the template's 18%, the other at 5% | None. ERPNext and the estimate agree on the 18% fallback |
| 5. Large order, 7 lines | SO-UM-2627-00812 | Submitted | 14727.00 / 736.35 / 15463.35 / 15463.00 | Active Orders list and detail with 7 lines | None (see limits below) |
| 6. Sales Person draft for approval | SO-UM-2627-00813 | Draft | 9072.00 / 453.60 / 9525.60 / 9526.00 | Log in as **heyday@uteshiya.com** (distributor for 01001) → Dashboard / **Pending Approvals** → approve | None |

Draft orders 1, 4 and 6 all show in heyday@uteshiya.com's Pending Approvals, because that screen lists every draft (docstatus 0) order for customer 01001.

## Screens to check
- **Cart / Create Order (estimate):** log in as heyday@uteshiya.com and add the same items and quantities as any scenario. The cart's "Estimated total incl. GST" should equal the rounded total in the table.
- **Order detail:** Subtotal, one IGST line with the applied rate, "Rounded off" when it isn't zero, and Total, which is the rounded total.
- **Invoices:** nothing to see. The portal doesn't create Sales Invoices, so none of these orders has an invoice.
- **Older orders** (created before this change, for example SO-UM-2627-00794–00804) have no tax rows. They should show "GST —" and Total = grand total.

## Before you approve or reject in the portal
- **Approving sends real emails.** The running backend has no email stub, so approving a draft sends real order-approved emails.
- **Reject will fail.** Our ERPNext token can't delete Sales Orders, and that decision is still pending.

## What could not be done, or only partly
- **In-state (CGST + SGST): not testable.** Customer 01001's billing address is in another state, so every order uses "Output GST Out-state - UMPL" (IGST). The customer and its address were not changed.
- **Scenario 5, "different item groups": only partly done.** The portal sells only from the "Finish Goods" and "Instruments" groups. No "Instruments" item has a price for 01001 (209 checked), so all 7 lines are "Finish Goods". The order mixes items whose item tax template is "GST 5% - UMPL" with items on "GST 12% - UMPL".
- **No 12% tax actually exercised.** The Item Tax Template named "GST 12% - UMPL" holds 5% rates in ERPNext (its title is "GST 5%", gst_rate 5, last edited 2025-10-09). Those items are taxed at 5% by ERPNext and by the estimate alike. This is worth confirming with Uteshiya; the template name is misleading.

## Emails during creation
- **Zero emails sent.** All 8 order emails (3 approval requests, 5 confirmations) were caught by an in-process stub.
- **Zero SMTP connections** were attempted.
- **Settings unchanged.** The app settings in `portal.db` are byte-identical before and after, and the email functions were restored when the script ended.
- **No other writes:** no code, config or `portal.db` changes.
