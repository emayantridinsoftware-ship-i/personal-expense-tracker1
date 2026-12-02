"""Application-specific exceptions for PETBMS."""


class ExpenseTrackerError(Exception):
    """Base exception for expected application errors."""


class ValidationError(ExpenseTrackerError):
    """Raised when user-provided data is invalid."""


class InvalidTransactionError(ValidationError):
    """Raised when a transaction does not meet its invariants."""


class InvalidBudgetError(ValidationError):
    """Raised when a budget does not meet its invariants."""


class StorageError(ExpenseTrackerError):
    """Raised when persisted data cannot be read or safely written."""
