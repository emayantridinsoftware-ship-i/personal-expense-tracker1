"""Income transaction model."""

from typing import ClassVar

from transaction import Transaction


class Income(Transaction):
    """A positive cash inflow."""

    KIND: ClassVar[str] = "income"
