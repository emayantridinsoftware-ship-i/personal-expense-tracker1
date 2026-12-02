"""Multi-user financial business logic with per-account data isolation."""

from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

from budget import Budget
from exceptions import InvalidBudgetError, InvalidTransactionError, StorageError, ValidationError
from expense import Expense
from file_handler import FileHandler
from income import Income
from transaction import Transaction, parse_amount
from user import User


class ExpenseTracker:
    """Manage accounts while exposing financial records only to the signed-in user."""

    def __init__(self, data_dir: str | Path | None = None) -> None:
        """Load and validate data, migrating the previous single-user format safely."""
        self.storage = FileHandler(data_dir)
        try:
            user_records = self.storage.read_records("users")
            raw_incomes = self.storage.read_records("income")
            raw_expenses = self.storage.read_records("expenses")
            raw_budgets = self.storage.read_records("budgets")
            raw_reports = self.storage.read_records("reports")
            user_records, raw_incomes, raw_expenses, raw_budgets, raw_reports = (
                self._migrate_legacy_data(
                    user_records, raw_incomes, raw_expenses, raw_budgets, raw_reports
                )
            )
            self._users = [User.from_dict(record) for record in user_records]
            self._all_incomes = [
                Transaction.from_dict(record) for record in raw_incomes
            ]
            self._all_expenses = [
                Transaction.from_dict(record) for record in raw_expenses
            ]
            self._all_budgets = [Budget.from_dict(record) for record in raw_budgets]
        except (ValidationError, InvalidBudgetError) as error:
            raise StorageError(f"Saved application data is invalid: {error}") from error
        self._validate_saved_data(raw_reports)
        self.current_user: User | None = None

    def _migrate_legacy_data(
        self,
        users: list[dict[str, Any]],
        incomes: list[dict[str, Any]],
        expenses: list[dict[str, Any]],
        budgets: list[dict[str, Any]],
        reports: list[dict[str, Any]],
    ) -> tuple[
        list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]],
        list[dict[str, Any]], list[dict[str, Any]],
    ]:
        """Assign old unowned records to the sole previous profile without discarding data."""
        migrated_users = [User.from_dict(record).to_dict() for record in users]
        collections = (incomes, expenses, budgets, reports)
        has_unowned_records = any(
            not record.get("user_id")
            for collection in collections
            for record in collection
        )
        has_legacy_users = any(not record.get("user_id") for record in users)
        if has_unowned_records and len(migrated_users) != 1:
            raise StorageError(
                "Older saved records need exactly one existing profile to safely "
                "assign ownership. No financial files were changed."
            )
        if has_unowned_records or has_legacy_users:
            owner_id = migrated_users[0]["user_id"] if has_unowned_records else ""
            migrated_collections: list[list[dict[str, Any]]] = []
            for collection in collections:
                migrated_collections.append([
                    dict(record, user_id=record.get("user_id") or owner_id)
                    if owner_id else record
                    for record in collection
                ])
            migrated_incomes, migrated_expenses, migrated_budgets, migrated_reports = (
                migrated_collections
            )
            if has_legacy_users:
                self.storage.write_records("users", migrated_users)
            for key, before, after in zip(
                ("income", "expenses", "budgets", "reports"),
                collections,
                migrated_collections,
            ):
                if before != after:
                    self.storage.write_records(key, after)
            return (
                migrated_users, migrated_incomes, migrated_expenses,
                migrated_budgets, migrated_reports,
            )
        return users, incomes, expenses, budgets, reports

    def _validate_saved_data(self, reports: list[dict[str, Any]]) -> None:
        user_ids = [user.user_id.strip().casefold() for user in self._users]
        emails = [user.email.casefold() for user in self._users]
        if len(user_ids) != len(set(user_ids)) or len(emails) != len(set(emails)):
            raise StorageError("Saved profiles contain duplicate IDs or email addresses.")
        known_ids = {user.user_id for user in self._users}
        for collection in (
            self._all_incomes, self._all_expenses, self._all_budgets
        ):
            if any(item.user_id not in known_ids for item in collection):
                raise StorageError("A saved financial record has no matching user profile.")
        budget_keys = [
            (item.user_id, item.year, item.month) for item in self._all_budgets
        ]
        if len(budget_keys) != len(set(budget_keys)):
            raise StorageError("Saved budgets contain duplicate user/month entries.")
        transaction_ids = [
            item.transaction_id.strip().casefold()
            for item in self._all_incomes + self._all_expenses
        ]
        if len(transaction_ids) != len(set(transaction_ids)):
            raise StorageError("Saved transactions contain duplicate IDs.")
        if any(
            not isinstance(record.get("user_id"), str)
            or record["user_id"] not in known_ids
            for record in reports
        ):
            raise StorageError("A saved report has no matching user profile.")
        if any(not isinstance(item, Income) for item in self._all_incomes):
            raise StorageError("Income storage contains a non-income record.")
        if any(not isinstance(item, Expense) for item in self._all_expenses):
            raise StorageError("Expense storage contains a non-expense record.")

    @property
    def user(self) -> User:
        """Return the signed-in profile or deny access when no account is active."""
        return self._require_user()

    @property
    def incomes(self) -> list[Income]:
        """Return income records belonging only to the signed-in account."""
        user_id = self._require_user().user_id
        return [item for item in self._all_incomes if item.user_id == user_id]

    @property
    def expenses(self) -> list[Expense]:
        """Return expense records belonging only to the signed-in account."""
        user_id = self._require_user().user_id
        return [item for item in self._all_expenses if item.user_id == user_id]

    @property
    def budgets(self) -> list[Budget]:
        """Return budgets belonging only to the signed-in account."""
        user_id = self._require_user().user_id
        return [item for item in self._all_budgets if item.user_id == user_id]

    def accounts_needing_password_setup(self) -> list[User]:
        """Return legacy accounts requiring the one-time secure login setup."""
        return [user for user in self._users if not user.password_hash]

    def register_user(self, name: str, email: str, password: str) -> User:
        """Create a unique account and sign into it."""
        normalized_email = email.strip().casefold()
        if any(user.email.casefold() == normalized_email for user in self._users):
            raise ValidationError("An account already uses that email address.")
        user = User(name=name, email=email)
        existing_ids = {item.user_id.strip().casefold() for item in self._users}
        while user.user_id.strip().casefold() in existing_ids:
            user = User(name=name, email=email)
        user = user.with_password(password)
        updated_users = self._users + [user]
        self.storage.write_records("users", [item.to_dict() for item in updated_users])
        self._users = updated_users
        self.current_user = user
        return user

    def login(self, user_id: str, password: str) -> User:
        """Authenticate an account; never reveal whether its ID or password was wrong."""
        normalized_id = user_id.strip().casefold()
        user = next(
            (
                item for item in self._users
                if item.user_id.strip().casefold() == normalized_id
            ),
            None,
        )
        if user is None or not user.verify_password(password):
            raise ValidationError("User ID or password was not recognized.")
        self.current_user = user
        return user

    def set_legacy_password(self, user_id: str, password: str) -> User:
        """Set a password once for a migrated profile with no previous credentials."""
        normalized_id = user_id.strip().casefold()
        user = next(
            (
                item for item in self._users
                if item.user_id.strip().casefold() == normalized_id
            ),
            None,
        )
        if user is None or user.password_hash:
            raise ValidationError("This profile does not need password setup.")
        secured_user = user.with_password(password)
        index = self._users.index(user)
        updated_users = self._users.copy()
        updated_users[index] = secured_user
        self.storage.write_records("users", [item.to_dict() for item in updated_users])
        self._users = updated_users
        return secured_user

    def logout(self) -> None:
        """End the active session and clear access to its financial records."""
        self.current_user = None

    def reset_financial_history(self) -> None:
        """Clear financial history for every account without changing user profiles."""
        self._require_user()
        self.storage.clear_financial_records()
        self._all_incomes.clear()
        self._all_expenses.clear()
        self._all_budgets.clear()

    def update_profile(self, name: str, email: str) -> User:
        """Update the active profile while enforcing unique email addresses."""
        current = self._require_user()
        normalized_email = email.strip().casefold()
        if any(
            item.user_id != current.user_id and item.email.casefold() == normalized_email
            for item in self._users
        ):
            raise ValidationError("An account already uses that email address.")
        updated = replace(current, name=name, email=email)
        replacement = [
            updated if item.user_id == current.user_id else item for item in self._users
        ]
        self.storage.write_records("users", [item.to_dict() for item in replacement])
        self._users = replacement
        self.current_user = updated
        return updated

    def _require_user(self) -> User:
        if self.current_user is None:
            raise ValidationError("Please sign in to access your financial information.")
        return self.current_user

    def add_income(
        self, amount: Decimal | str | int | float, category: str,
        transaction_date: date | None = None, description: str = "",
    ) -> Income:
        """Validate, persist, and return a new income transaction."""
        transaction = Income(
            transaction_id=self._new_transaction_id(),
            amount=parse_amount(amount),
            category=category,
            transaction_date=transaction_date or date.today(),
            description=description,
            user_id=self._require_user().user_id,
        )
        self._add_transaction(transaction)
        return transaction

    def add_expense(
        self, amount: Decimal | str | int | float, category: str,
        transaction_date: date | None = None, description: str = "",
    ) -> Expense:
        """Add an expense only when the active user's saved balance can cover it."""
        transaction = Expense(
            transaction_id=self._new_transaction_id(),
            amount=parse_amount(amount),
            category=category,
            transaction_date=transaction_date or date.today(),
            description=description,
            user_id=self._require_user().user_id,
        )
        available = self.available_balance(
            transaction.transaction_date.month, transaction.transaction_date.year
        )
        if transaction.amount > available:
            raise InvalidTransactionError(
                "That expense is greater than your available balance of "
                f"₹{available:,.2f}."
            )
        self._add_transaction(transaction)
        return transaction

    def _new_transaction_id(self) -> str:
        existing_ids = {
            item.transaction_id.strip().casefold()
            for item in self._all_incomes + self._all_expenses
        }
        while True:
            transaction_id = f"TXN-{uuid4().hex[:12].upper()}"
            if transaction_id.strip().casefold() not in existing_ids:
                return transaction_id

    def _add_transaction(self, transaction: Transaction) -> None:
        if any(
            item.transaction_id.strip().casefold()
            == transaction.transaction_id.strip().casefold()
            for item in self._all_incomes + self._all_expenses
        ):
            raise InvalidTransactionError("Transaction ID already exists.")
        collection = "income" if isinstance(transaction, Income) else "expenses"
        self.storage.append_record(collection, transaction.to_dict())
        if isinstance(transaction, Income):
            self._all_incomes.append(transaction)
        else:
            self._all_expenses.append(transaction)

    def list_transactions(
        self, transaction_type: str | None = None, category: str | None = None,
        month: int | None = None, year: int | None = None,
    ) -> list[Transaction]:
        """List only the active user's records, with optional type/category/date filters."""
        self._validate_period(month, year)
        if transaction_type and transaction_type.lower() not in ("income", "expense"):
            raise ValidationError("Type must be income or expense.")
        items: list[Transaction] = self.incomes + self.expenses
        if transaction_type:
            items = [item for item in items if item.transaction_type == transaction_type.lower()]
        if category:
            items = [item for item in items if item.category.casefold() == category.casefold()]
        if month is not None and year is not None:
            items = [
                item for item in items
                if item.transaction_date.month == month and item.transaction_date.year == year
            ]
        return sorted(items, key=lambda item: (item.transaction_date, item.transaction_id))

    def find_transaction(self, transaction_id: str) -> Transaction | None:
        """Find a transaction within the active user's data only."""
        normalized = transaction_id.strip().casefold()
        return next(
            (
                item for item in self.incomes + self.expenses
                if item.transaction_id.strip().casefold() == normalized
            ),
            None,
        )

    def update_transaction(
        self, transaction_id: str, *, amount: Decimal | str | int | float | None = None,
        category: str | None = None, transaction_date: date | None = None,
        description: str | None = None,
    ) -> Transaction:
        """Update supplied transaction fields and atomically persist its collection."""
        existing = self.find_transaction(transaction_id)
        if existing is None:
            raise InvalidTransactionError("That transaction could not be found.")
        updates: dict[str, Any] = {}
        if amount is not None:
            updates["amount"] = parse_amount(amount)
        if category is not None:
            updates["category"] = category
        if transaction_date is not None:
            updates["transaction_date"] = transaction_date
        if description is not None:
            updates["description"] = description
        updated = replace(existing, **updates)
        affected_periods: dict[tuple[int, int], Decimal] = {}
        old_period = (existing.transaction_date.month, existing.transaction_date.year)
        new_period = (updated.transaction_date.month, updated.transaction_date.year)
        old_delta = existing.amount if isinstance(existing, Expense) else -existing.amount
        new_delta = -updated.amount if isinstance(updated, Expense) else updated.amount
        affected_periods[old_period] = old_delta
        affected_periods[new_period] = affected_periods.get(new_period, Decimal("0.00")) + new_delta
        for (month, year), balance_delta in affected_periods.items():
            balance_before = self.available_balance(month, year)
            balance_after = balance_before + balance_delta
            if balance_after < 0 and balance_after < balance_before:
                raise InvalidTransactionError(
                    "This change would reduce a month's available balance below zero."
                )
        if isinstance(updated, Income):
            collection, records = "income", self._all_incomes
        else:
            collection, records = "expenses", self._all_expenses
        replacement = [
            updated if item.transaction_id == existing.transaction_id else item
            for item in records
        ]
        self.storage.write_records(collection, [item.to_dict() for item in replacement])
        records[records.index(existing)] = updated
        return updated

    def delete_transaction(self, transaction_id: str) -> Transaction:
        """Delete a record belonging to the active user and preserve other accounts."""
        existing = self.find_transaction(transaction_id)
        if existing is None:
            raise InvalidTransactionError("That transaction could not be found.")
        if isinstance(existing, Income):
            balance_before = self.available_balance(
                existing.transaction_date.month, existing.transaction_date.year
            )
            balance_after = balance_before - existing.amount
            if balance_after < 0 and balance_after < balance_before:
                raise InvalidTransactionError(
                    "This income cannot be removed because expenses already depend on it."
                )
            collection, records = "income", self._all_incomes
        else:
            collection, records = "expenses", self._all_expenses
        replacement = [
            item for item in records if item.transaction_id != existing.transaction_id
        ]
        self.storage.write_records(collection, [item.to_dict() for item in replacement])
        records.remove(existing)
        return existing

    def set_budget(self, year: int, month: int, amount: Decimal | str | int | float) -> Budget:
        """Create or update a budget for the active account and selected month."""
        user_id = self._require_user().user_id
        budget = Budget(year=year, month=month, amount=amount, user_id=user_id)
        replacement = [
            item for item in self._all_budgets
            if not (item.user_id == user_id and item.year == year and item.month == month)
        ]
        replacement.append(budget)
        self.storage.write_records("budgets", [item.to_dict() for item in replacement])
        self._all_budgets = replacement
        return budget

    def get_budget(self, year: int, month: int) -> Budget | None:
        """Return a budget for the active account and month, if set."""
        self._validate_period(month, year)
        return next(
            (item for item in self.budgets if item.year == year and item.month == month),
            None,
        )

    def total_income(self, month: int | None = None, year: int | None = None) -> Decimal:
        """Calculate active-account income for all time or a selected month."""
        return self._total(self.incomes, month, year)

    def total_expenses(self, month: int | None = None, year: int | None = None) -> Decimal:
        """Calculate active-account expenses for all time or a selected month."""
        return self._total(self.expenses, month, year)

    @staticmethod
    def _total(items: list[Transaction], month: int | None, year: int | None) -> Decimal:
        ExpenseTracker._validate_period(month, year)
        return sum(
            (
                item.amount for item in items
                if month is None or (
                    item.transaction_date.month == month
                    and item.transaction_date.year == year
                )
            ),
            Decimal("0.00"),
        )

    @staticmethod
    def _validate_period(month: int | None, year: int | None) -> None:
        """Validate an optional month/year pair consistently across calculations."""
        if (month is None) != (year is None):
            raise ValidationError("Month and year must be supplied together.")
        if month is None:
            return
        if isinstance(month, bool) or not isinstance(month, int) or not 1 <= month <= 12:
            raise ValidationError("Month must be between 1 and 12.")
        if isinstance(year, bool) or not isinstance(year, int) or not 1 <= year <= 9999:
            raise ValidationError("Year must be between 1 and 9999.")

    def available_balance(self, month: int, year: int) -> Decimal:
        """Calculate the active user's income less expenses in one calendar month."""
        return self.total_income(month, year) - self.total_expenses(month, year)

    def budget_status(self, year: int, month: int) -> dict[str, Decimal | str | None]:
        """Calculate remaining budget, utilization, and threshold status."""
        budget = self.get_budget(year, month)
        spent = self.total_expenses(month, year)
        if budget is None:
            return {
                "budget": None, "spent": spent, "remaining": None,
                "utilization": None, "status": "not set",
            }
        utilization = (spent / budget.amount) * Decimal("100")
        if utilization >= 100:
            status = "exceeded"
        elif utilization >= 80:
            status = "warning"
        else:
            status = "within budget"
        return {
            "budget": budget.amount,
            "spent": spent,
            "remaining": budget.amount - spent,
            "utilization": utilization,
            "status": status,
        }

    def category_summary(self, year: int, month: int) -> dict[str, Decimal]:
        """Return the active user's expenses grouped by category for one month."""
        summary: dict[str, Decimal] = {}
        labels: dict[str, str] = {}
        for item in self.list_transactions("expense", month=month, year=year):
            category_key = item.category.casefold()
            label = labels.setdefault(category_key, item.category)
            summary[label] = summary.get(label, Decimal("0.00")) + item.amount
        return dict(sorted(summary.items(), key=lambda entry: entry[0].casefold()))

    def financial_summary(self, year: int, month: int) -> dict[str, Any]:
        """Calculate monthly totals, expense extremes, categories, and budget status."""
        expenses = self.list_transactions("expense", month=month, year=year)
        categories = self.category_summary(year, month)
        highest = max(expenses, key=lambda item: item.amount, default=None)
        lowest = min(expenses, key=lambda item: item.amount, default=None)
        highest_category = max(categories, key=categories.get) if categories else None
        return {
            "income": self.total_income(month, year),
            "expenses": self.total_expenses(month, year),
            "balance": self.available_balance(month, year),
            "highest_expense": highest,
            "lowest_expense": lowest,
            "categories": categories,
            "highest_category": highest_category,
            "budget": self.budget_status(year, month),
        }
