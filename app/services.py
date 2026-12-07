from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation

from .auth import require_permission
from .errors import ValidationError
from .models import (
    Account,
    FinancialPoint,
    FinancialSeries,
    Session,
    Transaction,
    TransactionType,
)
from .store import Store


def get_account_for_session(
    store: Store,
    session: Session,
    account_id: str,
) -> Account:
    require_permission(session, "accounts.read")
    account = store.get_account(account_id)

    # TODO EXAMEN 1 — AISLAMIENTO ENTRE EMPRESAS
    # Inexistente, inactiva o de otra empresa reciben el mismo mensaje para
    # que la respuesta no revele cuál de los tres casos ocurrió.
    if (
        account is None
        or not account.is_active
        or account.company_id != session.company_id
    ):
        raise ValidationError("Cuenta no disponible")
    return account


def build_financial_series(
    store: Store,
    session: Session,
    account_id: str,
    from_date: date,
    to_date: date,
) -> FinancialSeries:
    require_permission(session, "transactions.read")
    if from_date > to_date:
        raise ValidationError("El período no es válido")

    account = get_account_for_session(store, session, account_id)
    transactions = store.list_transactions(account.id)

    # TODO EXAMEN 2 — INVARIANTES DE LA SERIE FINANCIERA
    # La implementación actual tiene tres defectos intencionales:
    #   - ignora movimientos activos anteriores al período;
    #   - incluye movimientos inactivos;
    #   - omite los días sin movimientos.
    # El último balance debe coincidir con:
    # openingBalance + suma de net del período.
    opening_balance = account.opening_balance
    by_day: dict[date, dict[str, Decimal]] = defaultdict(
        lambda: {"income": Decimal("0.00"), "expense": Decimal("0.00")}
    )

    for transaction in transactions:
        if from_date <= transaction.transaction_date <= to_date:
            bucket = by_day[transaction.transaction_date]
            if transaction.transaction_type == "INCOME":
                bucket["income"] += transaction.amount
            else:
                bucket["expense"] += transaction.amount

    balance = opening_balance
    points: list[FinancialPoint] = []
    for current_date in sorted(by_day):
        income = by_day[current_date]["income"]
        expense = by_day[current_date]["expense"]
        net = income - expense
        balance += net
        points.append(
            FinancialPoint(
                date=current_date,
                total_income=income,
                total_expense=expense,
                net=net,
                balance=balance,
            )
        )

    return FinancialSeries(
        account=account,
        from_date=from_date,
        to_date=to_date,
        opening_balance=opening_balance,
        closing_balance=balance,
        points=tuple(points),
    )


def create_transaction(
    store: Store,
    session: Session,
    *,
    account_id: str,
    transaction_date: date,
    transaction_type: str,
    amount_text: str,
    idempotency_key: str,
) -> Transaction:
    require_permission(session, "transactions.write")
    account = get_account_for_session(store, session, account_id)

    normalized_type = transaction_type.upper()
    if normalized_type not in {"INCOME", "EXPENSE"}:
        raise ValidationError("Tipo de movimiento inválido")

    try:
        amount = Decimal(amount_text)
    except InvalidOperation as error:
        raise ValidationError("Importe inválido") from error

    if amount <= 0 or amount.as_tuple().exponent < -2:
        raise ValidationError("El importe debe ser positivo y tener máximo dos decimales")
    if not idempotency_key.strip():
        raise ValidationError("La llave de idempotencia es obligatoria")

    return store.create_transaction(
        account_id=account.id,
        transaction_date=transaction_date,
        transaction_type=normalized_type,  # type: ignore[arg-type]
        amount=amount,
        idempotency_key=idempotency_key.strip(),
    )
