"""Monthly budget model and budget status values."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from exceptions import InvalidBudgetError, InvalidTransactionError
from transaction import parse_amount


@dataclass(frozen=True)
class Budget:
    """A spending limit for one calendar month."""

    year: int
    month: int
    amount: Decimal
    user_id: str = ""

    def __post_init__(self) -> None:
        if (
            isinstance(self.month, bool)
            or not isinstance(self.month, int)
            or not 1 <= self.month <= 12
            or isinstance(self.year, bool)
            or not isinstance(self.year, int)
            or not 1 <= self.year <= 9999
        ):
            raise InvalidBudgetError("Budget month and year are invalid.")
        if not isinstance(self.user_id, str):
            raise InvalidBudgetError("Budget owner ID is invalid.")
        try:
            object.__setattr__(self, "amount", parse_amount(self.amount))
        except InvalidTransactionError as error:
            raise InvalidBudgetError(str(error)) from error

    def to_dict(self) -> dict[str, str | int]:
        """Serialize this budget."""
        return {
            "year": self.year,
            "month": self.month,
            "amount": str(self.amount),
            "user_id": self.user_id,
        }

    @classmethod
    def from_dict(cls, record: dict[str, str | int]) -> "Budget":
        """Load a budget from a stored mapping."""
        try:
            year = record["year"]
            month = record["month"]
            amount = record["amount"]
            user_id = record.get("user_id", "")
            if (
                isinstance(year, bool)
                or not isinstance(year, (int, str))
                or isinstance(month, bool)
                or not isinstance(month, (int, str))
                or isinstance(amount, bool)
                or not isinstance(amount, (str, int, float, Decimal))
                or not isinstance(user_id, str)
            ):
                raise TypeError("stored fields have unexpected types")
            return cls(
                year=int(year),
                month=int(month),
                amount=Decimal(str(amount)),
                user_id=user_id,
            )
        except (KeyError, ValueError, TypeError, InvalidOperation) as error:
            raise InvalidBudgetError("Stored budget fields are invalid.") from error
