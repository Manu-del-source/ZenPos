import csv
from datetime import UTC, datetime
from decimal import Decimal
from io import StringIO

from modules.accounts.models import UserBranchAccess
from modules.branches.models import CashMovement, CashSession

URL = "/api/v2/cash-sessions/daily-closeout/"


def closed_session(till, cashier, *, closed_at, counted="95.00", expected="100.00"):
    return CashSession.objects.create(
        till=till,
        organization=till.organization,
        branch=till.branch,
        opened_by=cashier,
        status=CashSession.Status.CLOSED,
        opening_cash=Decimal("20.00"),
        expected_cash=Decimal(expected),
        counted_cash=Decimal(counted),
        cash_variance=Decimal(counted) - Decimal(expected),
        closed_at=closed_at,
        closed_by=cashier,
    )


def test_daily_closeout_uses_local_closing_date_and_exact_cash_totals(
    manager_client, organization, till, cashier
):
    organization.timezone = "Africa/Nairobi"
    organization.save(update_fields=["timezone"])
    # 21:00 UTC is midnight in Nairobi. A shift belongs to its closing date.
    session = closed_session(till, cashier, closed_at=datetime(2026, 12, 15, 21, 5, tzinfo=UTC))
    closed_session(till, cashier, closed_at=datetime(2026, 12, 15, 20, 59, tzinfo=UTC))
    CashSession.objects.create(
        till=till, organization=organization, branch=till.branch, opened_by=cashier
    )
    for movement_type, source, amount in (
        ("CASH_IN", "SALE", "90.00"),
        ("CASH_OUT", "REFUND", "10.00"),
    ):
        CashMovement.objects.create(
            session=session, organization=organization, branch=till.branch,
            movement_type=movement_type, source=source, amount=Decimal(amount),
            created_by=cashier, reason="Test ledger",
        )
    response = manager_client.get(URL, {"branch": str(till.branch_id), "date": "2026-12-16"})
    assert response.status_code == 200, response.data
    assert response.data["count"] == 1
    assert response.data["timezone"] == "Africa/Nairobi"
    assert response.data["results"][0]["session_id"] == str(session.pk)
    assert response.data["results"][0]["closed_at"].startswith("2026-12-16T00:05")
    totals = response.data["totals"]
    assert Decimal(totals["opening_cash"]) == Decimal("20.00")
    assert Decimal(totals["cash_sales"]) == Decimal("90.00")
    assert Decimal(totals["cash_refunds"]) == Decimal("10.00")
    assert Decimal(totals["expected_cash"]) == Decimal("100.00")
    assert Decimal(totals["counted_cash"]) == Decimal("95.00")
    assert Decimal(totals["cash_variance"]) == Decimal("-5.00")


def test_closeout_csv_exports_all_closed_shifts_and_escapes_formula_cells(
    manager_client, till, cashier
):
    till.name = "=1+1"
    till.save(update_fields=["name"])
    for hour in (8, 10):
        closed_session(till, cashier, closed_at=datetime(2026, 12, 16, hour, tzinfo=UTC))
    response = manager_client.get(
        URL, {"branch": str(till.branch_id), "date": "2026-12-16", "page_size": 1}
    )
    assert response.status_code == 200, response.data
    assert response.data["count"] == 2
    assert len(response.data["results"]) == 1
    assert Decimal(response.data["totals"]["cash_variance"]) == Decimal("-10")
    csv_response = manager_client.get(
        URL, {"branch": str(till.branch_id), "date": "2026-12-16", "download": "csv"}
    )
    assert csv_response.status_code == 200
    rows = list(csv.DictReader(StringIO(b"".join(csv_response.streaming_content).decode())))
    assert len(rows) == 2
    assert all(row["till"] == "'=1+1" for row in rows)
    assert all(Decimal(row["cash_variance"]) == Decimal("-5") for row in rows)


def test_closeout_requires_cash_review_and_branch_access(
    authenticated_client, manager, branch, other_branch, foreign_branch
):
    params = {"branch": str(branch.pk), "date": "2026-12-16"}
    assert authenticated_client.get(URL, params).status_code == 403
    authenticated_client.force_authenticate(user=manager)
    UserBranchAccess.objects.create(user=manager, branch=branch)
    assert authenticated_client.get(
        URL, {**params, "branch": str(other_branch.pk)}
    ).status_code == 403
    assert authenticated_client.get(
        URL, {**params, "branch": str(foreign_branch.pk)}
    ).status_code == 404
    assert authenticated_client.get(URL, {**params, "date": "invalid"}).status_code == 400


def test_cashier_can_export_only_own_closed_session(
    authenticated_client, cashier, other_cashier, till
):
    own = closed_session(till, cashier, closed_at=datetime(2026, 12, 16, 8, tzinfo=UTC))
    other = closed_session(till, other_cashier, closed_at=datetime(2026, 12, 16, 9, tzinfo=UTC))
    open_session = CashSession.objects.create(
        till=till, organization=till.organization, branch=till.branch, opened_by=cashier
    )
    response = authenticated_client.get(f"/api/v2/cash-sessions/{own.pk}/own-closeout/")
    assert response.status_code == 200
    rows = list(csv.DictReader(StringIO(b"".join(response.streaming_content).decode())))
    assert [row["session_id"] for row in rows] == [str(own.pk)]
    assert authenticated_client.get(
        f"/api/v2/cash-sessions/{other.pk}/own-closeout/"
    ).status_code == 404
    assert authenticated_client.get(
        f"/api/v2/cash-sessions/{open_session.pk}/own-closeout/"
    ).status_code == 404
