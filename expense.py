"""Expense transaction model."""

from typing import ClassVar

from transaction import Transaction


class Expense(Transaction):
    """A positive cash outflow."""

    KIND: ClassVar[str] = "expense"
