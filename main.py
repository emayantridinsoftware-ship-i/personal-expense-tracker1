"""Console entry point for the multi-user Personal Expense Tracker."""

from datetime import date
from decimal import Decimal
import getpass
import os
from pathlib import Path
import sys
from typing import Any, Callable

from exceptions import ExpenseTrackerError, StorageError, ValidationError
from expense_tracker import ExpenseTracker
from navigation import BackNavigation, InputNavigator, PromptField
from reports import ReportGenerator
from transaction import Transaction, parse_amount
from user import User


class ConsoleApplication:
    """Friendly interactive console interface with consistent back navigation."""

    WELCOME = """
PERSONAL EXPENSE TRACKER
Manage Your Money Easily
========================

1. Create New Profile
2. Login to Existing Profile
0. Back to Previous Menu
"""

    MENU = """
PERSONAL EXPENSE TRACKER
Manage Your Money Easily
========================

YOUR ACCOUNT
 1. Create New Profile (switch to the new account)
 2. View My Profile
 3. Update My Profile

INCOME & EXPENSES
 4. Add Income
 5. Add Expense
 6. View Income
 7. View Expenses
 8. View All Transactions

MANAGE TRANSACTIONS
 9. Find a Transaction
10. Edit a Transaction
11. Delete a Transaction

BUDGET & REPORTS
12. Set Monthly Spending Limit
13. Check My Budget
14. View Financial Summary
15. Generate Monthly Report

16. Logout
17. Exit
18. Reset Financial History (all users)
 0. Back to Previous Menu
"""

    def __init__(
        self,
        tracker: ExpenseTracker | None = None,
        input_fn: Callable[[str], str] = input,
        password_fn: Callable[[str], str] = getpass.getpass,
    ) -> None:
        """Create console services with optional injectable input for tests."""
        self.tracker = tracker or ExpenseTracker(
            Path(os.environ["PETBMS_DATA_DIR"])
            if os.environ.get("PETBMS_DATA_DIR")
            else None
        )
        self.reports = ReportGenerator(self.tracker)
        self.navigator = InputNavigator(input_fn, password_fn)
        self.running = True

    def run(self) -> None:
        """Alternate the welcome and signed-in menus until the user exits."""
        while self.running:
            if self.tracker.current_user is None:
                self._welcome_loop()
            else:
                self._account_loop()
        print("Thank you for using Personal Expense Tracker.")

    def _welcome_loop(self) -> None:
        while self.running and self.tracker.current_user is None:
            self._clear_screen()
            legacy_accounts = self.tracker.accounts_needing_password_setup()
            print(self.WELCOME)
            if legacy_accounts:
                print("3. Set Up a Saved Profile")
                print("4. Exit")
            else:
                print("3. Exit")
            choice = self.navigator.ask(
                "Choose a welcome option", allow_back_choice=True
            ).strip()
            if choice == "0":
                print("You're at the welcome screen; there isn't an earlier menu.")
                continue
            try:
                if choice == "1":
                    self.create_profile()
                elif choice == "2":
                    self.login()
                elif legacy_accounts and choice == "3":
                    self.setup_legacy_profile(legacy_accounts)
                elif choice == ("4" if legacy_accounts else "3"):
                    self._request_exit()
                else:
                    print("Please choose one of the options shown.")
                    self._pause()
            except BackNavigation:
                print("Operation cancelled. Returning to the welcome menu.")
                continue
            except StorageError:
                print("We couldn't save or load your information. Please check the data folder.")
                self._pause()
            except (ExpenseTrackerError, ValueError) as error:
                print(f"Sorry, {error}")
                self._pause()

    def _account_loop(self) -> None:
        while self.running and self.tracker.current_user is not None:
            self._clear_screen()
            print(f"Signed in as {self.tracker.user.name}")
            print(self.MENU)
            choice = self.navigator.ask(
                "Choose an account option", allow_back_choice=True
            ).strip()
            if choice == "0":
                self._signed_in_home()
                continue
            if choice == "16":
                self.tracker.logout()
                print("You have been signed out.")
                self._pause()
                continue
            if choice == "17":
                try:
                    self._request_exit()
                except BackNavigation:
                    print("Returning to your account menu.")
                continue
            try:
                self._dispatch(choice)
            except BackNavigation:
                print("Operation cancelled. Returning to your account menu.")
                continue
            except StorageError:
                print("We couldn't save or load that information. Please check the data folder.")
            except (ExpenseTrackerError, ValueError) as error:
                print(f"Sorry, {error}")
            self._pause()

    def _signed_in_home(self) -> None:
        """Provide a real previous screen without treating Back as Logout."""
        while self.running and self.tracker.current_user is not None:
            self._clear_screen()
            print(f"\nPERSONAL EXPENSE TRACKER\nSigned in as {self.tracker.user.name}")
            print("\n1. Return to My Account Menu\n2. Logout\n3. Exit\n0. Back to Previous Menu")
            choice = self.navigator.ask(
                "Choose a home option", allow_back_choice=True
            ).strip()
            if choice in ("0", "1"):
                return
            if choice == "2":
                self.tracker.logout()
                print("You have been signed out.")
                self._pause()
                return
            if choice == "3":
                try:
                    self._request_exit()
                except BackNavigation:
                    print("Returning to the previous screen.")
                    continue
                if not self.running or self.tracker.current_user is None:
                    return
                continue
            print("Please choose one of the options shown.")
            self._pause()

    def _request_exit(self) -> None:
        confirmed, = self.navigator.collect([
            PromptField("Are you sure you want to exit? (yes/no)", self._parse_yes_no)
        ])
        if confirmed:
            self.tracker.logout()
            self.running = False
        else:
            print("Exit cancelled.")

    def _dispatch(self, choice: str) -> None:
        """Route one signed-in menu selection to its workflow."""
        actions: dict[str, Callable[[], None]] = {
            "1": self.create_profile,
            "2": self.view_profile,
            "3": self.update_profile,
            "4": self.add_income,
            "5": self.add_expense,
            "6": lambda: self.show_transactions("income"),
            "7": lambda: self.show_transactions(
                "expense", include_financial_summary=True
            ),
            "8": lambda: self.show_transactions(),
            "9": self.search_transaction,
            "10": self.update_transaction,
            "11": self.delete_transaction,
            "12": self.set_budget,
            "13": self.view_budget_status,
            "14": self.view_financial_summary,
            "15": self.generate_report,
            "18": self.reset_financial_history,
        }
        action = actions.get(choice)
        if action is None:
            print("Please choose a number from 1 to 18, or 0 to go back.")
            return
        action()

    def reset_financial_history(self) -> None:
        """Clear all users' financial records only after explicit confirmation."""
        print(
            "\nWARNING: This permanently removes income, expenses, monthly budgets, "
            "and saved reports for every user."
        )
        print("User profiles, sign-in IDs, and passwords will not be changed.")
        confirmation = self.navigator.ask(
            "Type YES exactly to clear all users' financial history"
        )
        if confirmation.strip() != "YES":
            print("Reset cancelled. No financial records were changed.")
            return
        try:
            self.tracker.reset_financial_history()
        except StorageError as error:
            print(f"Reset could not be completed. {error}")
            return
        print(
            "Financial history for all users has been cleared. "
            "Your profiles and sign-in details are unchanged."
        )

    def create_profile(self) -> None:
        """Register a profile only after all required details are complete."""
        print("\nLet's create your personal profile.")
        name, email, password, _confirmation = self.navigator.collect([
            PromptField("Full name", self._required),
            PromptField(
                "Email address",
                lambda value, values: User(name=str(values[0]), email=value).email,
            ),
            PromptField("Create a password (at least 8 characters)", self._password, True),
            PromptField(
                "Enter the password again to confirm",
                self._matching_password,
                True,
            ),
        ])
        user = self.tracker.register_user(name, email, password)
        print(f"Your profile is ready, {user.name}.")
        print(f"Your sign-in ID is {user.user_id}. Keep it somewhere safe.")

    def setup_legacy_profile(self, accounts: list[User]) -> None:
        """Set a password for a migrated profile without exposing its finances."""
        print("\nSet a password for a saved profile.")
        if len(accounts) > 1:
            print("Saved profile IDs: " + ", ".join(user.user_id for user in accounts))

            def choose_legacy(value: str, _values: list[Any]) -> User:
                user = next(
                    (item for item in accounts if item.user_id.casefold() == value.strip().casefold()),
                    None,
                )
                if user is None:
                    raise ValidationError("That saved profile ID was not found.")
                return user

            account, password, _confirmation = self.navigator.collect([
                PromptField("Saved profile ID", choose_legacy),
                PromptField("Create a password (at least 8 characters)", self._password, True),
                PromptField(
                    "Enter the password again to confirm",
                    self._matching_password,
                    True,
                ),
            ])
        else:
            account = accounts[0]
            print(f"Saved profile ID: {account.user_id}")
            password, _confirmation = self.navigator.collect([
                PromptField("Create a password (at least 8 characters)", self._password, True),
                PromptField(
                    "Enter the password again to confirm",
                    self._matching_password,
                    True,
                ),
            ])
        self.tracker.set_legacy_password(account.user_id, password)
        print("Password saved. Sign in with the saved profile ID and your new password.")

    def login(self) -> None:
        """Sign in only after collecting both credentials."""
        user_id, password = self.navigator.collect([
            PromptField("Your sign-in ID", self._required),
            PromptField("Your password", self._required_password, True),
        ])
        user = self.tracker.login(user_id, password)
        print(f"Welcome back, {user.name}.")

    def view_profile(self) -> None:
        user = self.tracker.user
        print(
            "\nMY PROFILE\n"
            "----------\n"
            f"Name: {user.name}\n"
            f"Email: {user.email}\n"
            f"Sign-in ID: {user.user_id}"
        )

    def update_profile(self) -> None:
        user = self.tracker.user
        print("Leave a detail blank to keep it as it is.")
        name, email = self.navigator.collect([
            PromptField(
                f"Full name [{user.name}]",
                lambda value, _values: value.strip() or user.name,
            ),
            PromptField(
                f"Email address [{user.email}]",
                lambda value, values: User(name=str(values[0]), email=value.strip() or user.email).email,
            ),
        ])
        updated = self.tracker.update_profile(name, email)
        print(f"Your profile has been updated, {updated.name}.")

    def add_income(self) -> None:
        amount, category, description, transaction_date = self.navigator.collect(
            self._transaction_fields("received", "Salary")
        )
        period = (transaction_date.month, transaction_date.year)
        previous_balance = self.tracker.available_balance(*period)
        transaction = self.tracker.add_income(
            amount, category, transaction_date, description
        )
        self._show_balance_change(
            "Income recorded successfully!",
            transaction,
            {period: previous_balance},
            "Income Added",
        )

    def add_expense(self) -> None:
        amount, category, description, transaction_date = self.navigator.collect(
            self._transaction_fields("spent", "Food")
        )
        period = (transaction_date.month, transaction_date.year)
        previous_balance = self.tracker.available_balance(*period)
        transaction = self.tracker.add_expense(
            amount, category, transaction_date, description
        )
        self._show_balance_change(
            "Expense recorded successfully!",
            transaction,
            {period: previous_balance},
            "Expense Deducted",
        )

    def _show_balance_change(
        self,
        message: str,
        transaction: Transaction,
        previous_balances: dict[tuple[int, int], Decimal],
        amount_label: str,
    ) -> None:
        """Show each affected month’s balance, recalculated from saved transactions."""
        print(f"\n{message}")
        print(f"{transaction.transaction_type.title()} Category: {transaction.category}")
        print(f"{amount_label}: {self._money(transaction.amount)}")
        for (month, year), previous_balance in previous_balances.items():
            period = date(year, month, 1).strftime("%B %Y")
            print(f"\n{period} Available Balance:")
            print(f"Previous Balance: {self._money(previous_balance)}")
            print(
                "Updated Available Balance: "
                f"{self._money(self.tracker.available_balance(month, year))}"
            )
        print(f"Transaction ID: {transaction.transaction_id}")

    def _transaction_fields(self, action: str, example_category: str) -> list[PromptField]:
        return [
            PromptField(f"How much money was {action}? ₹", self._parse_amount),
            PromptField(
                f"What was it for? (for example, {example_category})",
                self._required,
            ),
            PromptField("Add a note if you like (optional)", lambda value, _values: value.strip()),
            PromptField("Date (YYYY-MM-DD, or leave blank for today)", self._date_or_today),
        ]

    def show_transactions(
        self,
        transaction_type: str | None = None,
        include_financial_summary: bool = False,
    ) -> None:
        category = None
        month = year = None
        if transaction_type is None:
            selected_type, category, month, year = self.navigator.collect([
                PromptField("Show all, income, or expense? [all]", self._parse_type_filter),
                PromptField("Only this category? (optional)", self._optional_text),
                PromptField("Month? (optional)", self._optional_month),
                PromptField(
                    "Year? (optional)",
                    lambda value, values: self._optional_year(value, values[2]),
                ),
            ])
            transaction_type = selected_type
        records = self.tracker.list_transactions(
            transaction_type=transaction_type, category=category, month=month, year=year
        )
        if not records:
            print("There are no matching records yet.")
            if include_financial_summary:
                self._print_financial_summary(month, year)
            return
        self._print_transactions(records)
        print("Keep a transaction ID to find, edit, or remove that record later.")
        if include_financial_summary:
            self._print_financial_summary(month, year)

    def _print_financial_summary(
        self, month: int | None, year: int | None
    ) -> None:
        total_income = self.tracker.total_income(month, year)
        total_expenses = self.tracker.total_expenses(month, year)
        available_balance = total_income - total_expenses
        print("\nFINANCIAL SUMMARY")
        print(f"Total Income      : {self._money(total_income)}")
        print(f"Total Expenses    : {self._money(total_expenses)}")
        print(f"Available Balance : {self._money(available_balance)}")

    def search_transaction(self) -> None:
        transaction, = self.navigator.collect([
            PromptField("Enter the transaction ID shown in your records", self._find_transaction)
        ])
        self._print_transactions([transaction])

    def update_transaction(self) -> None:
        transaction_id, amount, category, description, transaction_date = (
            self.navigator.collect([
                PromptField(
                    "Enter the transaction ID you want to edit",
                    self._find_transaction,
                ),
                PromptField(
                    lambda values: f"Amount in rupees [{values[0].amount:.2f}]",
                    lambda value, values: (
                        values[0].amount if not value.strip() else self._parse_amount(value, values)
                    ),
                ),
                PromptField(
                    lambda values: f"Category [{values[0].category}]",
                    lambda value, values: value.strip() or values[0].category,
                ),
                PromptField(
                    lambda values: f"Note [{values[0].description}]",
                    lambda value, values: value.strip() or values[0].description,
                ),
                PromptField(
                    lambda values: f"Date YYYY-MM-DD [{values[0].transaction_date.isoformat()}]",
                    lambda value, values: (
                        values[0].transaction_date
                        if not value.strip()
                        else self._parse_date(value, values)
                    ),
                ),
            ])
        )
        old_period = (
            transaction_id.transaction_date.month,
            transaction_id.transaction_date.year,
        )
        new_period = (transaction_date.month, transaction_date.year)
        affected_periods = [old_period]
        if new_period != old_period:
            affected_periods.append(new_period)
        previous_balances = {
            period: self.tracker.available_balance(*period)
            for period in affected_periods
        }
        updated = self.tracker.update_transaction(
            transaction_id.transaction_id,
            amount=amount,
            category=category,
            description=description,
            transaction_date=transaction_date,
        )
        self._show_balance_change(
            "Transaction updated successfully!",
            updated,
            previous_balances,
            "Updated Transaction Amount",
        )

    def delete_transaction(self) -> None:
        transaction, confirmed = self.navigator.collect([
            PromptField(
                "Enter the transaction ID you want to remove",
                self._find_transaction,
            ),
            PromptField(
                lambda values: f"Remove transaction {values[0].transaction_id}? (yes/no)",
                self._parse_yes_no,
            ),
        ])
        if not confirmed:
            print("No changes made.")
            return
        period = (transaction.transaction_date.month, transaction.transaction_date.year)
        previous_balance = self.tracker.available_balance(*period)
        deleted = self.tracker.delete_transaction(transaction.transaction_id)
        self._show_balance_change(
            "Transaction deleted successfully!",
            deleted,
            {period: previous_balance},
            f"{deleted.transaction_type.title()} Removed",
        )

    def set_budget(self) -> None:
        month, year, amount = self.navigator.collect([
            PromptField("Which month? (1-12)", self._parse_month),
            PromptField(
                "Which year?",
                lambda value, values: self._parse_year(value, values[0]),
            ),
            PromptField("Monthly spending limit in rupees ₹", self._parse_amount),
        ])
        budget = self.tracker.set_budget(year, month, amount)
        print(
            f"Your spending limit for {date(year, month, 1):%B %Y} is "
            f"{self._money(budget.amount)}."
        )

    def view_budget_status(self) -> None:
        month, year = self.navigator.collect(self._period_fields())
        status = self.tracker.budget_status(year, month)
        print(f"\nYOUR SPENDING LIMIT - {date(year, month, 1):%B %Y}")
        if status["budget"] is None:
            print(f"No monthly limit has been set. Money spent: {self._money(status['spent'])}")
            return
        print(f"Monthly limit: {self._money(status['budget'])}")
        print(f"Money spent:   {self._money(status['spent'])}")
        print(f"Left to spend: {self._money(status['remaining'])}")
        print(f"Limit used:    {status['utilization']:.1f}%")
        if status["status"] == "warning":
            print("You're getting close to your limit (80% or more has been used).")
        elif status["status"] == "exceeded":
            print("Your spending is over this month's limit.")
        else:
            print("You're within your monthly limit.")

    def view_financial_summary(self) -> None:
        month, year = self.navigator.collect(self._period_fields())
        summary = self.tracker.financial_summary(year, month)
        print(f"\nPERSONAL FINANCIAL SUMMARY\n{date(year, month, 1):%B %Y}")
        print("-" * 48)
        print(f"Money Received:     {self._money(summary['income'])}")
        print(f"Money Spent:        {self._money(summary['expenses'])}")
        print(f"Available Balance:  {self._money(summary['balance'])}")
        print("\nWHERE YOUR MONEY WENT")
        if summary["categories"]:
            for category, amount in summary["categories"].items():
                print(f"{category}: {self._money(amount)}")
        else:
            print("No spending recorded for this month.")
        highest = summary["highest_expense"]
        lowest = summary["lowest_expense"]
        print(f"\nHighest Expense: {self._money(highest.amount) if highest else 'Not available'}")
        print(f"Lowest Expense: {self._money(lowest.amount) if lowest else 'Not available'}")
        print(f"Top Spending Category: {summary['highest_category'] or 'Not available'}")
        budget = summary["budget"]
        if budget["budget"] is None:
            print("\nMonthly Budget: Not Set")
        else:
            print(f"\nMonthly Budget: {self._money(budget['budget'])}")
            print(f"Remaining Budget: {self._money(budget['remaining'])}")
            print(f"Budget Used: {budget['utilization']:.1f}% ({budget['status']})")

    def generate_report(self) -> None:
        month, year = self.navigator.collect(self._period_fields())
        print(self.reports.generate_monthly_report(year, month))
        print("\nYour monthly report has been saved.")

    @staticmethod
    def _period_fields() -> list[PromptField]:
        return [
            PromptField("Which month? (1-12)", ConsoleApplication._parse_month),
            PromptField(
                "Which year?",
                lambda value, values: ConsoleApplication._parse_year(value, values[0]),
            ),
        ]

    @staticmethod
    def _required(value: str, _values: list[Any]) -> str:
        result = value.strip()
        if not result:
            raise ValidationError("Please enter a value before continuing.")
        return result

    @staticmethod
    def _required_password(value: str, _values: list[Any]) -> str:
        if not value:
            raise ValidationError("Please enter a value before continuing.")
        return value

    @staticmethod
    def _password(value: str, _values: list[Any]) -> str:
        User.validate_password(value)
        return value

    @staticmethod
    def _matching_password(value: str, values: list[Any]) -> str:
        if value != values[-2]:
            raise ValidationError("The passwords did not match.")
        return value

    @staticmethod
    def _parse_amount(value: str, _values: list[Any]) -> Decimal:
        try:
            return parse_amount(value.strip())
        except ExpenseTrackerError as error:
            raise ValidationError(str(error)) from error

    @classmethod
    def _date_or_today(cls, value: str, _values: list[Any]) -> date:
        return date.today() if not value.strip() else cls._parse_date(value, _values)

    @staticmethod
    def _parse_date(value: str, _values: list[Any]) -> date:
        try:
            parsed = date.fromisoformat(value.strip())
            if parsed.isoformat() != value.strip():
                raise ValueError
            return parsed
        except ValueError:
            raise ValidationError("Please enter a real date in YYYY-MM-DD format.") from None

    @staticmethod
    def _optional_text(value: str, _values: list[Any]) -> str | None:
        return value.strip() or None

    @staticmethod
    def _parse_type_filter(value: str, _values: list[Any]) -> str | None:
        selected = value.strip().lower()
        if not selected or selected == "all":
            return None
        if selected not in ("income", "expense"):
            raise ValidationError("Choose all, income, or expense.")
        return selected

    @staticmethod
    def _optional_month(value: str, _values: list[Any]) -> int | None:
        if not value.strip():
            return None
        return ConsoleApplication._parse_month(value, [])

    @staticmethod
    def _optional_year(value: str, month: int | None) -> int | None:
        if not value.strip():
            if month is not None:
                raise ValidationError("Enter a year when you choose a month.")
            return None
        if month is None:
            raise ValidationError("Choose a month as well as a year.")
        return ConsoleApplication._parse_year(value, month)

    @staticmethod
    def _parse_month(value: str, _values: list[Any]) -> int:
        try:
            month = int(value.strip())
        except ValueError:
            raise ValidationError("Enter a whole-number month from 1 to 12.") from None
        if not 1 <= month <= 12:
            raise ValidationError("Month must be between 1 and 12.")
        return month

    @staticmethod
    def _parse_year(value: str, _month: int | None) -> int:
        try:
            year = int(value.strip())
        except ValueError:
            raise ValidationError("Enter a whole-number year.") from None
        if not 1 <= year <= 9999:
            raise ValidationError("Enter a year between 1 and 9999.")
        return year

    @staticmethod
    def _parse_yes_no(value: str, _values: list[Any]) -> bool:
        response = value.strip().casefold()
        if response not in ("yes", "y", "no", "n"):
            raise ValidationError("Please answer yes or no.")
        return response in ("yes", "y")

    def _find_transaction(self, value: str, _values: list[Any]) -> Transaction:
        transaction = self.tracker.find_transaction(value.strip())
        if transaction is None:
            raise ValidationError("That transaction could not be found in your account.")
        return transaction

    @staticmethod
    def _money(amount: Decimal) -> str:
        return f"₹{amount:,.2f}"

    @staticmethod
    def _print_transactions(records: list[Transaction]) -> None:
        print("\nYOUR TRANSACTIONS")
        print(
            "{:<17} {:<9} {:>15}  {:<17} {:<10} {}".format(
                "TRANSACTION ID", "KIND", "AMOUNT", "CATEGORY", "DATE", "NOTE"
            )
        )
        print("-" * 100)
        for item in records:
            print(
                "{:<17} {:<9} {:>15}  {:<17.17} {:<10} {}".format(
                    item.transaction_id,
                    "Received" if item.transaction_type == "income" else "Spent",
                    ConsoleApplication._money(item.amount),
                    item.category,
                    item.transaction_date.isoformat(),
                    item.description,
                )
            )

    def _pause(self) -> None:
        response = self.navigator.ask(
            "Press Enter to return to the menu", allow_back_choice=True
        )
        if response.strip() == "0":
            print("Returning to the previous menu.")

    @staticmethod
    def _clear_screen() -> None:
        if sys.stdout.isatty():
            os.system("cls")


def main() -> None:
    """Start PETBMS and show friendly messages for storage/startup failures."""
    try:
        ConsoleApplication().run()
    except StorageError:
        print("We couldn't open your saved data. Please check the data folder.")
    except KeyboardInterrupt:
        print("\nThe application has closed.")


if __name__ == "__main__":
    main()
