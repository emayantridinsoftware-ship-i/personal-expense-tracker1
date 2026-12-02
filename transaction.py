"""Base transaction model and shared validation."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import ClassVar

from exceptions import InvalidTransactionError


def parse_amount(value: Decimal | str | int | float) -> Decimal:
    """Convert a number to a positive amount with at most two decimal places."""
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise InvalidTransactionError("Amount must be a valid number.") from None
    if not amount.is_finite() or amount <= 0:
        raise InvalidTransactionError("Amount must be greater than zero.")
    if amount.as_tuple().exponent < -2:
        raise InvalidTransactionError("Amount cannot have more than two decimal places.")
    try:
        return amount.quantize(Decimal("0.01"))
    except InvalidOperation:
        raise InvalidTransactionError("Amount is outside the supported numeric range.") from None


@dataclass(frozen=True)
class Transaction:
    """Common data and behavior for income and expense transactions."""

    transaction_id: str
    amount: Decimal
    category: str
    transaction_date: date
    description: str = ""
    user_id: str = ""

    KIND: ClassVar[str] = "transaction"

    def __post_init__(self) -> None:
        if not isinstance(self.transaction_id, str) or not self.transaction_id.strip():
            raise InvalidTransactionError("Transaction ID is required.")
        if not isinstance(self.category, str) or not self.category.strip():
            raise InvalidTransactionError("Category is required.")
        if not isinstance(self.transaction_date, date):
            raise InvalidTransactionError("Transaction date must be a valid date.")
        if not isinstance(self.description, str) or not isinstance(self.user_id, str):
            raise InvalidTransactionError("Transaction text fields are invalid.")
        object.__setattr__(self, "amount", parse_amount(self.amount))
        object.__setattr__(self, "category", self.category.strip())
        object.__setattr__(self, "description", self.description.strip())

    @property
    def transaction_type(self) -> str:
        """Return the persisted transaction type."""
        return self.KIND

    def to_dict(self) -> dict[str, str]:
        """Serialize this transaction into a JSON-compatible mapping."""
        return {
            "id": self.transaction_id,
            "type": self.transaction_type,
            "amount": str(self.amount),
            "category": self.category,
            "date": self.transaction_date.isoformat(),
            "description": self.description,
            "user_id": self.user_id,
        }

    @classmethod
    def from_dict(cls, record: dict[str, str]) -> "Transaction":
        """Build the appropriate transaction subclass from a stored record."""
        from expense import Expense
        from income import Income

        transaction_type = record.get("type", "")
        model = (
            {"income": Income, "expense": Expense}.get(transaction_type)
            if isinstance(transaction_type, str)
            else None
        )
        if model is None:
            raise InvalidTransactionError("Stored transaction has an unknown type.")
        try:
            transaction_id = record["id"]
            amount = record["amount"]
            category = record["category"]
            stored_date = record["date"]
            description = record.get("description", "")
            user_id = record.get("user_id", "")
            if (
                not isinstance(transaction_id, str)
                or not isinstance(category, str)
                or not isinstance(stored_date, str)
                or not isinstance(description, str)
                or not isinstance(user_id, str)
                or isinstance(amount, bool)
                or not isinstance(amount, (str, int, float, Decimal))
            ):
                raise TypeError("stored fields have unexpected types")
            transaction_date = date.fromisoformat(stored_date)
            if transaction_date.isoformat() != stored_date:
                raise ValueError("date must use YYYY-MM-DD")
            return model(
                transaction_id=transaction_id,
                amount=Decimal(str(amount)),
                category=category,
                transaction_date=transaction_date,
                description=description,
                user_id=user_id,
            )
        except (KeyError, ValueError, TypeError, InvalidOperation) as error:
            raise InvalidTransactionError("Stored transaction fields are invalid.") from error
