"""Pruebas propias del examen (TODO EXAMEN 5)."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier

from fastapi.testclient import TestClient

from app.services import create_transaction
from app.store import store

from .conftest import graphql


SERIES = """
query Series($accountId: ID!, $fromDate: Date!, $toDate: Date!) {
  accountFinancialSeries(
    accountId: $accountId
    fromDate: $fromDate
    toDate: $toDate
  ) {
    openingBalance
    closingBalance
    points { date totalIncome totalExpense net balance }
  }
}
"""

CREATE = """
mutation Create($input: CreateTransactionInput!) {
  createTransaction(input: $input) { id amount idempotencyKey }
}
"""


def create_input(
    *,
    account_id: str = "account-a-cash",
    day: str = "2026-11-10",
    kind: str = "EXPENSE",
    amount: str = "40.00",
    key: str = "student-key",
) -> dict:
    return {
        "input": {
            "accountId": account_id,
            "transactionDate": day,
            "transactionType": kind,
            "amount": amount,
            "idempotencyKey": key,
        }
    }


def test_single_day_period_keeps_red_balance_and_ignores_later_movements(
    client: TestClient,
) -> None:
    """Un período de un día sin movimientos conserva el saldo negativo previo
    y un movimiento posterior a toDate no participa."""
    created = graphql(client, "admin-empresa-a", CREATE, create_input())
    assert "errors" not in created

    payload = graphql(
        client,
        "admin-empresa-a",
        SERIES,
        {
            "accountId": "account-a-cash",
            "fromDate": "2026-11-03",
            "toDate": "2026-11-03",
        },
    )

    assert "errors" not in payload
    series = payload["data"]["accountFinancialSeries"]
    assert series["openingBalance"] == "-50.00"
    assert series["closingBalance"] == "-50.00"
    assert series["points"] == [
        {
            "date": "2026-11-03",
            "totalIncome": "0.00",
            "totalExpense": "0.00",
            "net": "0.00",
            "balance": "-50.00",
        }
    ]


def test_company_a_cannot_write_into_company_b_account(client: TestClient) -> None:
    """La mutación también respeta el aislamiento: no revela datos de B ni
    agrega filas, y un token sin permisos financieros no llega a la cuenta."""
    rows_before = len(store.transactions)

    payload = graphql(
        client,
        "admin-empresa-a",
        CREATE,
        create_input(account_id="account-b-private", kind="INCOME", key="intrusion"),
    )

    raw = json.dumps(payload, ensure_ascii=False)
    assert payload["data"] is None
    assert payload["errors"][0]["message"] == "Cuenta no disponible"
    for secret in ("Cuenta privada", "5000.00", "company-b", "account-b-private"):
        assert secret not in raw
    assert len(store.transactions) == rows_before

    no_permissions = graphql(
        client,
        "sin-lectura-empresa-a",
        SERIES,
        {
            "accountId": "account-a-bank",
            "fromDate": "2026-11-01",
            "toDate": "2026-11-07",
        },
    )
    assert no_permissions["data"] is None
    assert no_permissions["errors"][0]["message"] == "Permiso insuficiente"


def test_idempotency_normalizes_amount_and_is_scoped_by_company(
    client: TestClient,
) -> None:
    """Un reintento con el importe escrito distinto devuelve el mismo id, otra
    llave con los mismos datos es otro movimiento y otra empresa puede usar la
    misma llave sin conflicto."""
    first = graphql(client, "admin-empresa-a", CREATE, create_input(amount="40.00"))
    retry = graphql(client, "admin-empresa-a", CREATE, create_input(amount="40"))
    other_key = graphql(
        client, "admin-empresa-a", CREATE, create_input(key="student-key-2")
    )
    company_b = graphql(
        client,
        "admin-empresa-b",
        CREATE,
        create_input(account_id="account-b-private", amount="99.00"),
    )

    for payload in (first, retry, other_key, company_b):
        assert "errors" not in payload

    first_id = first["data"]["createTransaction"]["id"]
    assert retry["data"]["createTransaction"]["id"] == first_id
    assert other_key["data"]["createTransaction"]["id"] != first_id
    assert company_b["data"]["createTransaction"]["id"] not in {
        first_id,
        other_key["data"]["createTransaction"]["id"],
    }
    assert sum(item.idempotency_key == "student-key" for item in store.transactions) == 2


def test_concurrent_retries_with_the_same_key_create_a_single_row() -> None:
    """Varios reintentos simultáneos con la misma llave comparten el lock:
    todos reciben el mismo id y solo existe una fila."""

    session = store.get_session("admin-empresa-a")
    workers = 16
    barrier = Barrier(workers)

    def send() -> str:
        barrier.wait()
        return create_transaction(
            store,
            session,
            account_id="account-a-bank",
            transaction_date=date(2026, 11, 7),
            transaction_type="INCOME",
            amount_text="25.00",
            idempotency_key="concurrent-key",
        ).id

    with ThreadPoolExecutor(max_workers=workers) as pool:
        ids = list(pool.map(lambda _: send(), range(workers)))

    assert len(set(ids)) == 1
    assert sum(item.idempotency_key == "concurrent-key" for item in store.transactions) == 1
