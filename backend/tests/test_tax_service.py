"""tax_service / money tests. ERPNext is mocked: no network calls.

Run from backend/: .venv/Scripts/python.exe -m pytest tests
"""

import asyncio
import sys
from decimal import Decimal
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import tax_service  # noqa: E402
from app.money import format_inr  # noqa: E402

D = Decimal
SGST, CGST, IGST = "Output Tax SGST - UMPL", "Output Tax CGST - UMPL", "Output Tax IGST - UMPL"
IN_STATE = "Output GST In-state - UMPL"
OUT_STATE = "Output GST Out-state - UMPL"

IN_ROWS = [
    {"charge_type": "On Net Total", "account_head": SGST, "description": "SGST", "rate": 9.0},
    {"charge_type": "On Net Total", "account_head": CGST, "description": "CGST", "rate": 9.0},
]
OUT_ROWS = [{"charge_type": "On Net Total", "account_head": IGST, "description": "IGST", "rate": 18.0}]
GST5 = {SGST: D("2.5"), CGST: D("2.5"), IGST: D("5")}


def line(qty, rate, item_tax_rate=GST5, code="ITEM"):
    return {"item_code": code, "qty": qty, "rate": D(str(rate)), "item_tax_rate": item_tax_rate}


@pytest.fixture(autouse=True)
def clear_caches():
    tax_service._template_cache.clear()
    tax_service._item_tax_cache.clear()
    yield
    tax_service._template_cache.clear()
    tax_service._item_tax_cache.clear()


# --- estimate maths ----------------------------------------------------------


def test_two_lines_5pct_in_state():
    r = tax_service.compute_totals(IN_STATE, IN_ROWS, [line(1, 200), line(1, 300)])
    assert r["net_total"] == D("500.00")
    assert [(t["description"], t["rate_label"], t["amount"]) for t in r["taxes"]] == [
        ("SGST", "2.5%", D("12.50")),
        ("CGST", "2.5%", D("12.50")),
    ]
    assert r["total_taxes"] == D("25.00")
    assert r["grand_total"] == D("525.00")
    assert r["rounded_total"] == D("525.00")
    assert r["rounding_adjustment"] == D("0.00")
    assert r["payable"] == D("525.00")


def test_two_lines_5pct_out_state():
    r = tax_service.compute_totals(OUT_STATE, OUT_ROWS, [line(1, 200), line(1, 300)])
    assert [(t["description"], t["rate_label"], t["amount"]) for t in r["taxes"]] == [("IGST", "5%", D("25.00"))]
    assert r["grand_total"] == D("525.00")


def test_line_without_item_template_uses_template_rate():
    r = tax_service.compute_totals(IN_STATE, IN_ROWS, [line(1, 200), line(1, 100, item_tax_rate=None)])
    # SGST: 200*2.5% + 100*9% = 5 + 9
    assert [(t["rate_label"], t["amount"]) for t in r["taxes"]] == [("2.5% / 9%", D("14.00")), ("2.5% / 9%", D("14.00"))]
    assert r["grand_total"] == D("328.00")


def test_so_02338_shape():
    r = tax_service.compute_totals(IN_STATE, IN_ROWS, [line(1, 3400)])
    assert (r["net_total"], r["total_taxes"], r["grand_total"]) == (D("3400.00"), D("170.00"), D("3570.00"))


def test_row_rounding_and_nearest_rupee():
    # 99.90 * 5% = 4.995 -> half-even at 2 places -> 5.00; 104.90 -> 105
    r = tax_service.compute_totals(OUT_STATE, OUT_ROWS, [line(1, "99.90")])
    assert r["taxes"][0]["amount"] == D("5.00")
    assert r["grand_total"] == D("104.90")
    assert r["rounded_total"] == D("105.00")
    assert r["rounding_adjustment"] == D("0.10")
    assert r["payable"] == D("105.00")


def test_row_sums_unrounded_per_line_then_rounds_once():
    # 3 lines of 0.10 at 5% IGST: per line 0.005 (each would round to 0.00/0.01),
    # summed unrounded = 0.015 -> 0.02 (half-even)
    r = tax_service.compute_totals(OUT_STATE, OUT_ROWS, [line(1, "0.10")] * 3)
    assert r["taxes"][0]["amount"] == D("0.02")


@pytest.mark.parametrize("net, expected", [("1010", "1060.00"), ("1030", "1082.00"), ("1001", "1051.00")])
def test_rupee_rounding_half_to_even(net, expected):
    # 1010*1.05 = 1060.50 -> 1060 (even); 1030*1.05 = 1081.50 -> 1082 (even)
    r = tax_service.compute_totals(OUT_STATE, OUT_ROWS, [line(1, net)])
    assert r["rounded_total"] == D(expected)


def test_fractional_qty():
    r = tax_service.compute_totals(OUT_STATE, OUT_ROWS, [line("2.5", "10.01")])
    assert r["net_total"] == D("25.02")  # 25.025 -> half-even -> 25.02


def test_unsupported_charge_type_raises():
    rows = [{"charge_type": "Actual", "account_head": "Packing", "description": "P", "rate": 0}]
    with pytest.raises(tax_service.TaxResolutionError):
        tax_service.compute_totals("x", rows, [line(1, 100)])


# --- payable -----------------------------------------------------------------


def test_payable_prefers_rounded_total():
    assert tax_service.payable({"grand_total": 104.9, "rounded_total": 105.0}) == D("105.0")


def test_payable_falls_back_to_grand_total_when_rounded_zero():
    assert tax_service.payable({"grand_total": 3570.0, "rounded_total": 0.0}) == D("3570.0")
    assert tax_service.payable({"grand_total": 10}) == D("10")


def test_doc_totals_from_order():
    doc = {
        "net_total": 3400.0,
        "total_taxes_and_charges": 170.0,
        "grand_total": 3570.0,
        "rounded_total": 0.0,
        "taxes": [{"description": "SGST", "rate": 2.5, "tax_amount": 85.0}],
    }
    t = tax_service.doc_totals(doc)
    assert t["payable"] == D("3570.0")
    assert t["taxes"] == [{"description": "SGST", "rate": D("2.5"), "rate_label": "", "tax_amount": D("85.0")}]


@pytest.mark.parametrize(
    "detail, expected",
    [
        ('{"A": [5.0, 10.0], "B": [5.0, 2.5]}', "5%"),  # template row says 18%, items applied 5%
        ('{"A": [2.5, 1.0], "B": [6.0, 3.0]}', "2.5% / 6%"),
        ({"A": {"tax_rate": 12, "tax_amount": 1}}, "12%"),  # newer ERPNext shape
        ("", ""),
        ("not json", ""),
        (None, ""),
    ],
)
def test_effective_rate_label(detail, expected):
    assert tax_service.effective_rate_label({"rate": 18.0, "item_wise_tax_detail": detail}) == expected


# --- template resolution -----------------------------------------------------


@pytest.mark.parametrize(
    "address, expected",
    [
        ({"gstin": "24ABCDE1234F1Z5", "state": "Maharashtra"}, IN_STATE),  # GSTIN wins over state
        ({"gstin": "27ABCDE1234F1Z5", "state": "Gujarat"}, OUT_STATE),
        ({"gstin": "", "state": "Gujarat"}, IN_STATE),
        ({"gstin": None, "state": "24-Gujarat"}, IN_STATE),
        ({"state": "  gujarat "}, IN_STATE),
        ({"gstin": "", "state": "Rajasthan"}, OUT_STATE),
        ({"gstin": "URP", "state": "Rajasthan"}, OUT_STATE),  # unregistered: no code -> state name
    ],
)
def test_choose_template(address, expected):
    assert tax_service.choose_template(address) == expected


@pytest.mark.parametrize("address", [None, {}, {"gstin": "", "state": ""}, {"gstin": None, "state": None}])
def test_choose_template_missing_state_and_gstin_raises(address):
    with pytest.raises(tax_service.TaxResolutionError):
        tax_service.choose_template(address)


def test_resolve_uses_billing_address(monkeypatch):
    calls = {}

    async def fake_get_list(doctype, **kw):
        calls["doctype"] = doctype
        calls["filters"] = kw["filters"]
        return [{"name": "A1", "state": "Gujarat", "gstin": "27XXXXX0000X1Z1"}]

    monkeypatch.setattr(tax_service, "erpnext_get_list", fake_get_list)
    assert asyncio.run(tax_service.resolve_sales_tax_template("CUST-1")) == OUT_STATE
    assert calls["doctype"] == "Address"
    assert ["address_type", "=", "Billing"] in calls["filters"]
    assert ["Dynamic Link", "link_name", "=", "CUST-1"] in calls["filters"]


def test_resolve_without_address_raises(monkeypatch):
    async def fake_get_list(doctype, **kw):
        return []

    monkeypatch.setattr(tax_service, "erpnext_get_list", fake_get_list)
    with pytest.raises(tax_service.TaxResolutionError):
        asyncio.run(tax_service.resolve_sales_tax_template("CUST-1"))


# --- estimate_totals with mocked ERPNext -------------------------------------


def _mock_erpnext(monkeypatch, *, state="Gujarat", item_tax=None, fail_items=()):
    method_calls = []

    async def fake_get_list(doctype, **kw):
        assert doctype == "Address"
        return [{"name": "A1", "state": state, "gstin": ""}]

    async def fake_method(method, params=None, **kw):
        method_calls.append(method)
        if method.endswith("get_taxes_and_charges"):
            return IN_ROWS if params["master_name"] == IN_STATE else OUT_ROWS
        if method.endswith("get_item_details"):
            code = params["args"]["item_code"]
            assert params["args"]["doctype"] == "Sales Order"
            if code in fail_items:
                raise RuntimeError("boom")
            rate = (item_tax or {}).get(code, '{"Output Tax SGST - UMPL": 2.5, "Output Tax CGST - UMPL": 2.5, "Output Tax IGST - UMPL": 5.0}')
            return {"item_tax_template": "GST 5% - UMPL" if rate else None, "item_tax_rate": rate}
        raise AssertionError(method)

    monkeypatch.setattr(tax_service, "erpnext_get_list", fake_get_list)
    monkeypatch.setattr(tax_service, "erpnext_call_method_get", fake_method)
    return method_calls


def test_estimate_totals_in_state(monkeypatch):
    _mock_erpnext(monkeypatch)
    lines = [{"item_code": "A", "qty": 1, "rate": D("200")}, {"item_code": "B", "qty": 1, "rate": D("300")}]
    r = asyncio.run(tax_service.estimate_totals("C", None, lines))
    assert r["template"] == IN_STATE
    assert r["grand_total"] == D("525.00")
    assert r["item_tax_fallbacks"] == []


def test_estimate_totals_out_state(monkeypatch):
    _mock_erpnext(monkeypatch, state="Rajasthan")
    lines = [{"item_code": "A", "qty": 1, "rate": D("200")}, {"item_code": "B", "qty": 1, "rate": D("300")}]
    r = asyncio.run(tax_service.estimate_totals("C", None, lines))
    assert r["template"] == OUT_STATE
    assert [t["amount"] for t in r["taxes"]] == [D("25.00")]


def test_estimate_falls_back_to_template_rate(monkeypatch):
    _mock_erpnext(monkeypatch, item_tax={"B": ""}, fail_items={"C"})
    lines = [
        {"item_code": "A", "qty": 1, "rate": D("200")},
        {"item_code": "B", "qty": 1, "rate": D("100")},  # no item_tax_rate -> 9 + 9
        {"item_code": "C", "qty": 1, "rate": D("100")},  # get_item_details fails -> 9 + 9
    ]
    r = asyncio.run(tax_service.estimate_totals("C", None, lines))
    assert r["item_tax_fallbacks"] == ["B", "C"]
    assert [t["amount"] for t in r["taxes"]] == [D("23.00"), D("23.00")]  # 5 + 9 + 9


def test_template_rows_and_item_tax_are_cached(monkeypatch):
    calls = _mock_erpnext(monkeypatch)
    lines = [{"item_code": "A", "qty": 1, "rate": D("200")}]
    asyncio.run(tax_service.estimate_totals("C", None, lines))
    asyncio.run(tax_service.estimate_totals("C", None, lines))
    assert calls.count("erpnext.controllers.accounts_controller.get_taxes_and_charges") == 1
    assert calls.count("erpnext.stock.get_item_details.get_item_details") == 1


# --- money formatting --------------------------------------------------------


@pytest.mark.parametrize(
    "value, expected",
    [
        (0, "₹0.00"),
        (999, "₹999.00"),
        (1000, "₹1,000.00"),
        (123456, "₹1,23,456.00"),
        (D("12345678.5"), "₹1,23,45,678.50"),
        (-1234.5, "-₹1,234.50"),
        (3570.0, "₹3,570.00"),
    ],
)
def test_format_inr(value, expected):
    assert format_inr(value) == expected


# --- wire format and emails --------------------------------------------------


def test_money_serialises_as_json_number():
    from app.schemas import CartQuoteOut

    r = tax_service.compute_totals(IN_STATE, IN_ROWS, [line(1, 3400)])
    body = CartQuoteOut(**r, item_tax_fallbacks=[]).model_dump(mode="json")
    assert body["estimate"] is True
    assert body["payable"] == 3570.0 and isinstance(body["payable"], float)
    assert body["taxes"][0]["amount"] == 85.0


def test_order_emails_show_tax_breakup():
    from app import email_service

    totals = tax_service.doc_totals(
        {"net_total": 123456.0, "total_taxes_and_charges": 6172.8, "grand_total": 129628.8, "rounded_total": 129629.0,
         "taxes": [{"description": "IGST", "rate": 18.0, "tax_amount": 6172.8,
                    "item_wise_tax_detail": '{"X1": [5.0, 6172.8]}'}]}
    )
    items = [{"item_code": "X1", "qty": D("2"), "rate": D("61728"), "amount": D("123456")}]
    text = email_service.generate_order_confirmation_email_text("SO-1", "Dist", items, totals, "2026-12-06", "http://x")
    assert "Subtotal: ₹1,23,456.00" in text
    assert "IGST @ 5%: ₹6,172.80" in text
    assert "Total (incl. GST): ₹1,29,629.00" in text
    assert "before taxes" not in text
    html_body = email_service.generate_order_approval_email_html(
        "SO-1", "Dist", "SP", items, totals, "2026-12-07", "http://x", logo_url="cid:x"
    )
    assert "₹1,29,629.00" in html_body and "IGST @ 5%" in html_body


def test_order_email_untaxed_order_shows_dash():
    from app import email_service

    totals = tax_service.doc_totals({"net_total": 500.0, "grand_total": 500.0, "rounded_total": 500.0, "taxes": []})
    text = email_service.generate_order_approval_email_text("SO-1", "D", "SP", [], totals, "2026-12-07", "u")
    assert "GST: —" in text and "Total (incl. GST): ₹500.00" in text
