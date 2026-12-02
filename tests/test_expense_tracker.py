"""Tests for account isolation, financial workflows, and text-file migration."""

from contextlib import redirect_stdout
from datetime import date
from decimal import Decimal
import io
import json
from collections import deque
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from exceptions import (
    InvalidBudgetError,
    InvalidTransactionError,
    StorageError,
    ValidationError,
)
from expense_tracker import ExpenseTracker
from file_handler import FileHandler
from main import ConsoleApplication
from reports import ReportGenerator


PASSWORD = "safe-example-password"


class ExpenseTrackerTests(unittest.TestCase):
    """Exercise the domain service using isolated temporary storage."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.data_dir = Path(self.temp_dir.name)
        self.tracker = ExpenseTracker(self.data_dir)
        self.user = self.tracker.register_user("Alex Example", "alex@example.com", PASSWORD)

    def test_profile_update_and_reload(self) -> None:
        self.tracker.update_profile("Alex Updated", "updated@example.com")
        reloaded = ExpenseTracker(self.data_dir)
        reloaded.login(self.user.user_id, PASSWORD)
        self.assertEqual(reloaded.user.name, "Alex Updated")
        self.assertEqual(reloaded.user.email, "updated@example.com")

    def test_registration_login_and_duplicate_account_protection(self) -> None:
        self.tracker.logout()
        with self.assertRaises(ValidationError):
            self.tracker.register_user("Another Alex", "ALEX@example.com", PASSWORD)
        with self.assertRaises(ValidationError):
            self.tracker.login(self.user.user_id, "incorrect-password")
        with self.assertRaises(ValidationError):
            self.tracker.login("USR-NOT-REAL", PASSWORD)
        self.assertIsNone(self.tracker.current_user)
        self.assertEqual(self.tracker.login(self.user.user_id, PASSWORD), self.user)
        stored_profile = self.tracker.storage.read_records("users")[0]
        self.assertNotIn(PASSWORD, json.dumps(stored_profile))
        self.assertTrue(stored_profile["password_hash"])

    def test_registration_write_failure_does_not_leave_an_unsaved_account(self) -> None:
        original_profiles = self.tracker.storage.read_records("users")
        with patch.object(
            self.tracker.storage,
            "write_records",
            side_effect=StorageError("simulated write failure"),
        ):
            with self.assertRaises(StorageError):
                self.tracker.register_user(
                    "Unpersisted User", "unpersisted@example.com", PASSWORD
                )

        self.assertEqual(self.tracker.storage.read_records("users"), original_profiles)
        self.assertEqual(self.tracker.current_user, self.user)
        self.assertEqual(self.tracker._users, [self.user])

        registered = self.tracker.register_user(
            "Unpersisted User", "unpersisted@example.com", PASSWORD
        )
        self.assertEqual(self.tracker.current_user, registered)

    def test_failed_transaction_append_keeps_disk_and_memory_consistent(self) -> None:
        with patch(
            "file_handler.os.fsync", side_effect=OSError("simulated sync failure")
        ):
            with self.assertRaises(StorageError):
                self.tracker.add_income("100", "Salary", date(2026, 4, 1))

        self.assertEqual(self.tracker.storage.read_records("income"), [])
        self.assertEqual(self.tracker.incomes, [])
        transaction = self.tracker.add_income("100", "Salary", date(2026, 4, 1))
        self.assertEqual(self.tracker.incomes, [transaction])

    def test_console_login_preserves_password_whitespace_and_normalizes_user_id(self) -> None:
        password = "  padded-test-password  "
        user = self.tracker.register_user(
            "Whitespace Example", "whitespace@example.com", password
        )
        self.tracker.logout()
        reloaded = ExpenseTracker(self.data_dir)
        answers = iter([f"  {user.user_id.lower()}  ", password])
        app = ConsoleApplication(
            reloaded,
            input_fn=lambda _prompt: next(answers),
            password_fn=lambda _prompt: next(answers),
        )
        with redirect_stdout(io.StringIO()):
            app.login()
        self.assertEqual(reloaded.current_user, user)

    def test_multiple_users_cannot_view_or_change_each_others_records(self) -> None:
        alice_income = self.tracker.add_income("500", "Salary", date(2026, 4, 1))
        alice_expense = self.tracker.add_expense("120", "Food", date(2026, 4, 2))
        self.tracker.set_budget(2026, 4, "500")
        self.tracker.logout()

        bob = self.tracker.register_user("Jordan Example", "jordan@example.com", PASSWORD)
        self.assertEqual(self.tracker.list_transactions(), [])
        self.assertEqual(self.tracker.total_expenses(4, 2026), Decimal("0.00"))
        self.assertIsNone(self.tracker.find_transaction(alice_expense.transaction_id))
        self.assertIsNone(self.tracker.get_budget(2026, 4))
        self.assertEqual(self.tracker.budget_status(2026, 4)["spent"], Decimal("0.00"))
        with self.assertRaises(InvalidTransactionError):
            self.tracker.delete_transaction(alice_expense.transaction_id)

        self.tracker.add_income("50", "Gift", date(2026, 4, 2))
        bob_expense = self.tracker.add_expense("25", "Travel", date(2026, 4, 3))
        self.assertEqual(self.tracker.available_balance(4, 2026), Decimal("25.00"))
        self.tracker.logout()
        self.tracker.login(self.user.user_id, PASSWORD)
        self.assertEqual(self.tracker.list_transactions(), [alice_income, alice_expense])
        self.assertEqual(self.tracker.available_balance(4, 2026), Decimal("380.00"))
        self.assertNotIn(bob_expense, self.tracker.list_transactions())
        self.assertEqual(self.tracker.get_budget(2026, 4).amount, Decimal("500.00"))
        self.assertNotEqual(bob.user_id, self.user.user_id)

    def test_monthly_balances_are_separate_across_users_and_months(self) -> None:
        self.tracker.add_income("1000", "Salary", date(2026, 11, 1))
        self.tracker.add_expense("100", "Food", date(2026, 11, 2))
        self.tracker.add_income("500", "Salary", date(2026, 12, 1))
        self.tracker.add_expense("50", "Travel", date(2026, 12, 2))
        self.assertEqual(self.tracker.available_balance(11, 2026), Decimal("900.00"))
        self.assertEqual(self.tracker.available_balance(12, 2026), Decimal("450.00"))
        self.tracker.logout()

        other_user = self.tracker.register_user(
            "Jordan Example", "jordan@example.com", PASSWORD
        )
        self.tracker.add_income("200", "Contract", date(2026, 11, 1))
        self.tracker.add_expense("25", "Food", date(2026, 11, 2))
        self.tracker.add_income("100", "Contract", date(2026, 12, 1))
        self.tracker.add_expense("90", "Travel", date(2026, 12, 2))
        self.assertEqual(self.tracker.available_balance(11, 2026), Decimal("175.00"))
        self.assertEqual(self.tracker.available_balance(12, 2026), Decimal("10.00"))

        self.tracker.logout()
        self.tracker.login(self.user.user_id, PASSWORD)
        self.assertEqual(self.tracker.available_balance(11, 2026), Decimal("900.00"))
        self.assertEqual(self.tracker.available_balance(12, 2026), Decimal("450.00"))
        self.assertNotEqual(other_user.user_id, self.user.user_id)

    def test_sign_out_denies_access_to_financial_data(self) -> None:
        self.tracker.add_income("250", "Gift")
        self.tracker.logout()
        with self.assertRaises(ValidationError):
            self.tracker.list_transactions()
        with self.assertRaises(ValidationError):
            self.tracker.total_income()
        with self.assertRaises(ValidationError):
            _ = self.tracker.user

    def test_multiple_transactions_have_unique_ids_and_persist(self) -> None:
        self.tracker.add_income("2500", "Salary", date(2026, 4, 1))
        self.tracker.add_income("120", "Interest", date(2026, 4, 2))
        self.tracker.add_expense("35.50", "Food", date(2026, 4, 3))
        self.assertEqual(len({t.transaction_id for t in self.tracker.list_transactions()}), 3)
        reloaded = ExpenseTracker(self.data_dir)
        reloaded.login(self.user.user_id, PASSWORD)
        self.assertEqual(len(reloaded.incomes), 2)
        self.assertEqual(len(reloaded.expenses), 1)

    def test_rejects_invalid_transaction_amounts_without_writing(self) -> None:
        for amount in ("0", "-1", "abc", "1.001"):
            with self.subTest(amount=amount), self.assertRaises(InvalidTransactionError):
                self.tracker.add_expense(amount, "Food")
        self.assertEqual(self.tracker.expenses, [])

    def test_invalid_budget_values_do_not_replace_existing_budget(self) -> None:
        self.tracker.set_budget(2026, 4, "500")
        for amount in ("0", "-1"):
            with self.subTest(amount=amount), self.assertRaises(InvalidBudgetError):
                self.tracker.set_budget(2026, 4, amount)
        self.assertEqual(self.tracker.get_budget(2026, 4).amount, Decimal("500.00"))

    def test_search_filter_update_and_delete(self) -> None:
        self.tracker.add_income("100", "Gift", date(2026, 4, 1))
        transaction = self.tracker.add_expense("20", "Food", date(2026, 4, 2), "Lunch")
        self.assertEqual(self.tracker.find_transaction(transaction.transaction_id), transaction)
        self.assertEqual(self.tracker.list_transactions("expense", "food", 4, 2026), [transaction])
        updated = self.tracker.update_transaction(
            transaction.transaction_id, amount="25.50", category="Dining",
            transaction_date=date(2026, 4, 3), description="Dinner",
        )
        self.assertEqual(updated.amount, Decimal("25.50"))
        self.assertEqual(updated.category, "Dining")
        self.assertEqual(self.tracker.available_balance(4, 2026), Decimal("74.50"))
        reloaded = ExpenseTracker(self.data_dir)
        reloaded.login(self.user.user_id, PASSWORD)
        self.assertEqual(reloaded.find_transaction(transaction.transaction_id), updated)
        self.tracker.delete_transaction(transaction.transaction_id)
        self.assertIsNone(self.tracker.find_transaction(transaction.transaction_id))
        self.assertEqual(self.tracker.available_balance(4, 2026), Decimal("100.00"))
        with self.assertRaises(InvalidTransactionError):
            self.tracker.delete_transaction(transaction.transaction_id)

    def test_balance_recalculates_for_income_and_expenses_without_overdraft(self) -> None:
        salary = self.tracker.add_income("50000", "Salary", date(2026, 4, 1))
        self.assertEqual(self.tracker.available_balance(4, 2026), Decimal("50000.00"))
        food = self.tracker.add_expense("2000", "Food", date(2026, 4, 2))
        travel = self.tracker.add_expense("1500", "Travel", date(2026, 4, 3))
        shopping = self.tracker.add_expense("3000", "Shopping", date(2026, 4, 4))
        self.assertEqual(self.tracker.available_balance(4, 2026), Decimal("43500.00"))

        with self.assertRaisesRegex(InvalidTransactionError, "available balance"):
            self.tracker.add_expense("43500.01", "Rent")
        with self.assertRaisesRegex(InvalidTransactionError, "below zero"):
            self.tracker.update_transaction(shopping.transaction_id, amount="50000")
        with self.assertRaisesRegex(InvalidTransactionError, "below zero"):
            self.tracker.update_transaction(salary.transaction_id, amount="6000")
        with self.assertRaisesRegex(InvalidTransactionError, "depend on it"):
            self.tracker.delete_transaction(salary.transaction_id)
        self.assertEqual(self.tracker.available_balance(4, 2026), Decimal("43500.00"))

        updated_salary = self.tracker.update_transaction(
            salary.transaction_id, amount="51000"
        )
        self.assertEqual(updated_salary.amount, Decimal("51000.00"))
        self.assertEqual(self.tracker.available_balance(4, 2026), Decimal("44500.00"))
        self.tracker.delete_transaction(travel.transaction_id)
        self.assertEqual(self.tracker.available_balance(4, 2026), Decimal("46000.00"))
        self.tracker.delete_transaction(food.transaction_id)
        self.tracker.delete_transaction(shopping.transaction_id)
        self.assertEqual(self.tracker.available_balance(4, 2026), Decimal("51000.00"))
        self.tracker.delete_transaction(salary.transaction_id)
        self.assertEqual(self.tracker.available_balance(4, 2026), Decimal("0.00"))

    def test_console_income_expense_update_and_delete_show_recalculated_balance(self) -> None:
        answers = iter([
            "50000", "Salary", "Monthly salary", "2026-04-01",
            "500", "Food", "Lunch", "2026-04-02",
        ])
        app = ConsoleApplication(self.tracker, input_fn=lambda _prompt: next(answers))
        output = io.StringIO()
        with redirect_stdout(output):
            app.add_income()
            app.add_expense()
        self.assertIn("Income Added: ₹50,000.00", output.getvalue())
        self.assertIn("Expense Deducted: ₹500.00", output.getvalue())
        self.assertIn("Updated Available Balance: ₹50,000.00", output.getvalue())
        self.assertIn("Previous Balance: ₹50,000.00", output.getvalue())
        self.assertIn("Updated Available Balance: ₹49,500.00", output.getvalue())

        expense = self.tracker.expenses[0]
        answers = iter([expense.transaction_id, "600", "", "", ""])
        app = ConsoleApplication(self.tracker, input_fn=lambda _prompt: next(answers))
        output = io.StringIO()
        with redirect_stdout(output):
            app.update_transaction()
        self.assertIn("Previous Balance: ₹49,500.00", output.getvalue())
        self.assertIn("Updated Available Balance: ₹49,400.00", output.getvalue())

        answers = iter([expense.transaction_id, "yes"])
        app = ConsoleApplication(self.tracker, input_fn=lambda _prompt: next(answers))
        output = io.StringIO()
        with redirect_stdout(output):
            app.delete_transaction()
        self.assertIn("Previous Balance: ₹49,400.00", output.getvalue())
        self.assertIn("Updated Available Balance: ₹50,000.00", output.getvalue())

    def test_option_7_displays_current_users_expense_table_and_all_time_summary(self) -> None:
        self.tracker.add_income("50000", "Salary", date(2026, 12, 1))
        self.tracker.add_expense("12000", "Food", date(2026, 12, 2))
        self.tracker.add_income("5000", "Gift", date(2026, 11, 1))
        self.tracker.add_expense("500", "Travel", date(2026, 11, 2))
        self.tracker.logout()

        self.tracker.register_user("Other User", "other@example.com", PASSWORD)
        self.tracker.add_income("1000", "Other income", date(2026, 12, 1))
        self.tracker.add_expense("100", "Other user's expense", date(2026, 12, 2))
        self.tracker.logout()
        self.tracker.login(self.user.user_id, PASSWORD)

        app = ConsoleApplication(self.tracker)
        output = io.StringIO()
        with redirect_stdout(output):
            app._dispatch("7")
        result = output.getvalue()
        self.assertIn("YOUR TRANSACTIONS", result)
        self.assertIn("TRANSACTION ID", result)
        self.assertIn("Food", result)
        self.assertIn("Travel", result)
        self.assertNotIn("Other user's expense", result)
        self.assertIn("Total Income      : ₹55,000.00", result)
        self.assertIn("Total Expenses    : ₹12,500.00", result)
        self.assertIn("Available Balance : ₹42,500.00", result)

    def test_option_7_shows_zero_summary_when_no_expenses_exist(self) -> None:
        self.tracker.add_income("5000", "Salary", date(2026, 12, 1))
        output = io.StringIO()
        with redirect_stdout(output):
            ConsoleApplication(self.tracker)._dispatch("7")
        result = output.getvalue()
        self.assertIn("There are no matching records yet.", result)
        self.assertIn("Total Income      : ₹5,000.00", result)
        self.assertIn("Total Expenses    : ₹0.00", result)
        self.assertIn("Available Balance : ₹5,000.00", result)

    def test_option_8_expense_filter_does_not_show_option_7_summary(self) -> None:
        self.tracker.add_income("100", "Gift", date(2026, 4, 1))
        self.tracker.add_expense("25", "Food", date(2026, 4, 2))
        answers = iter(["expense", "", "", ""])
        app = ConsoleApplication(
            self.tracker, input_fn=lambda _prompt: next(answers)
        )
        output = io.StringIO()
        with redirect_stdout(output):
            app._dispatch("8")
        self.assertNotIn("FINANCIAL SUMMARY", output.getvalue())

    def test_monthly_calculations_and_categories_do_not_mix_periods(self) -> None:
        self.tracker.add_income("1000", "Salary", date(2026, 4, 1))
        self.tracker.add_income("1000", "Salary", date(2026, 5, 1))
        self.tracker.add_expense("100", "Rent", date(2026, 4, 2))
        self.tracker.add_expense("50", "Food", date(2026, 4, 3))
        self.tracker.add_expense("999", "Travel", date(2026, 5, 3))
        summary = self.tracker.financial_summary(2026, 4)
        self.assertEqual(summary["income"], Decimal("1000.00"))
        self.assertEqual(summary["expenses"], Decimal("150.00"))
        self.assertEqual(summary["balance"], Decimal("850.00"))
        self.assertNotIn("current_balance", summary)
        self.assertEqual(self.tracker.available_balance(4, 2026), Decimal("850.00"))
        self.assertEqual(self.tracker.available_balance(5, 2026), Decimal("1.00"))
        self.assertEqual(summary["categories"], {
            "Food": Decimal("50.00"), "Rent": Decimal("100.00")
        })
        self.assertEqual(summary["highest_expense"].amount, Decimal("100.00"))
        self.assertEqual(summary["lowest_expense"].amount, Decimal("50.00"))
        april_report = ReportGenerator(self.tracker).generate_monthly_report(2026, 4)
        may_report = ReportGenerator(self.tracker).generate_monthly_report(2026, 5)
        self.assertIn("Available Balance: ₹850.00", april_report)
        self.assertIn("Available Balance: ₹1.00", may_report)

    def test_december_2026_financial_scenario_and_budget_calculations(self) -> None:
        self.tracker.update_profile("Emayan R M", "emayan@example.com")
        salary = self.tracker.add_income("50000", "Salary", date(2026, 12, 1))
        expense = self.tracker.add_expense("12000", "Housing", date(2026, 12, 2))
        self.tracker.set_budget(2026, 12, "20000")

        summary = self.tracker.financial_summary(2026, 12)
        self.assertEqual(summary["income"], Decimal("50000.00"))
        self.assertEqual(summary["expenses"], Decimal("12000.00"))
        self.assertEqual(summary["balance"], Decimal("38000.00"))
        self.assertEqual(summary["budget"]["remaining"], Decimal("8000.00"))
        self.assertEqual(summary["budget"]["utilization"], Decimal("60.0"))

        self.tracker.add_income("5000", "Bonus", date(2026, 12, 15))
        self.assertEqual(self.tracker.available_balance(12, 2026), Decimal("43000.00"))
        self.tracker.update_transaction(expense.transaction_id, amount="10000")
        self.assertEqual(self.tracker.available_balance(12, 2026), Decimal("45000.00"))
        self.tracker.delete_transaction(expense.transaction_id)
        self.assertEqual(self.tracker.available_balance(12, 2026), Decimal("55000.00"))
        self.assertEqual(self.tracker.find_transaction(salary.transaction_id), salary)

    def test_category_summary_groups_case_insensitive_filter_matches(self) -> None:
        self.tracker.add_income("100", "Salary", date(2026, 4, 1))
        self.tracker.add_expense("10", "Food", date(2026, 4, 2))
        self.tracker.add_expense("5", "food", date(2026, 4, 3))

        self.assertEqual(
            self.tracker.category_summary(2026, 4),
            {"Food": Decimal("15.00")},
        )
        self.assertEqual(
            len(self.tracker.list_transactions("expense", category="FOOD")), 2
        )

    def test_editing_transaction_date_recalculates_both_months(self) -> None:
        self.tracker.add_income("1000", "Salary", date(2026, 4, 1))
        self.tracker.add_income("200", "Gift", date(2026, 5, 1))
        expense = self.tracker.add_expense("100", "Food", date(2026, 4, 2))
        self.tracker.add_expense("50", "Travel", date(2026, 5, 2))
        answers = iter([expense.transaction_id, "120", "", "", "2026-05-03"])
        app = ConsoleApplication(
            self.tracker,
            input_fn=lambda _prompt: next(answers),
        )
        output = io.StringIO()
        with redirect_stdout(output):
            app.update_transaction()
        self.assertIn("April 2026 Available Balance:", output.getvalue())
        self.assertIn("Previous Balance: ₹900.00", output.getvalue())
        self.assertIn("Updated Available Balance: ₹1,000.00", output.getvalue())
        self.assertIn("May 2026 Available Balance:", output.getvalue())
        self.assertIn("Previous Balance: ₹150.00", output.getvalue())
        self.assertIn("Updated Available Balance: ₹30.00", output.getvalue())
        self.assertEqual(self.tracker.available_balance(4, 2026), Decimal("1000.00"))
        self.assertEqual(self.tracker.available_balance(5, 2026), Decimal("30.00"))

        answers = iter([expense.transaction_id, "yes"])
        app = ConsoleApplication(self.tracker, input_fn=lambda _prompt: next(answers))
        output = io.StringIO()
        with redirect_stdout(output):
            app.delete_transaction()
        self.assertIn("May 2026 Available Balance:", output.getvalue())
        self.assertIn("Previous Balance: ₹30.00", output.getvalue())
        self.assertIn("Updated Available Balance: ₹150.00", output.getvalue())
        self.assertEqual(self.tracker.available_balance(5, 2026), Decimal("150.00"))

    def test_budget_warning_and_exceeded_conditions(self) -> None:
        self.tracker.add_income("200", "Salary", date(2026, 4, 1))
        self.tracker.set_budget(2026, 4, "100")
        self.tracker.add_expense("79.99", "Food", date(2026, 4, 1))
        self.assertEqual(self.tracker.budget_status(2026, 4)["status"], "within budget")
        self.tracker.add_expense("0.01", "Food", date(2026, 4, 2))
        self.assertEqual(self.tracker.budget_status(2026, 4)["status"], "warning")
        self.tracker.add_expense("30", "Food", date(2026, 4, 3))
        status = self.tracker.budget_status(2026, 4)
        self.assertEqual(status["status"], "exceeded")
        self.assertEqual(status["remaining"], Decimal("-10.00"))

    def test_empty_month_is_zero_and_report_handles_no_transactions(self) -> None:
        summary = self.tracker.financial_summary(2026, 4)
        self.assertEqual(summary["income"], Decimal("0.00"))
        self.assertEqual(summary["expenses"], Decimal("0.00"))
        self.assertIsNone(summary["highest_expense"])
        self.assertEqual(summary["categories"], {})
        report = ReportGenerator(self.tracker).generate_monthly_report(2026, 4)
        self.assertIn("No spending recorded", report)
        self.assertIn("₹0.00", report)
        saved_reports = self.tracker.storage.read_records("reports")
        self.assertEqual(len(saved_reports), 1)
        self.assertEqual(saved_reports[0]["user_id"], self.user.user_id)

    def test_budget_update_and_persistence(self) -> None:
        self.tracker.set_budget(2026, 4, "500")
        self.tracker.set_budget(2026, 4, "750")
        reloaded = ExpenseTracker(self.data_dir)
        reloaded.login(self.user.user_id, PASSWORD)
        self.assertEqual(len(reloaded.budgets), 1)
        self.assertEqual(reloaded.get_budget(2026, 4).amount, Decimal("750.00"))

    def test_confirmed_financial_reset_preserves_accounts_and_allows_fresh_records(self) -> None:
        self.tracker.add_income("3200", "Salary", date(2026, 4, 1))
        self.tracker.add_expense("120", "Food", date(2026, 4, 2))
        self.tracker.set_budget(2026, 4, "600")
        ReportGenerator(self.tracker).generate_monthly_report(2026, 4)
        self.tracker.logout()

        other_user = self.tracker.register_user(
            "Jordan Example", "jordan@example.com", PASSWORD
        )
        self.tracker.add_income("900", "Contract", date(2026, 4, 3))
        self.tracker.add_expense("80", "Travel", date(2026, 4, 4))
        self.tracker.set_budget(2026, 4, "300")
        ReportGenerator(self.tracker).generate_monthly_report(2026, 4)
        accounts_before = self.tracker.storage.read_records("users")

        decline_app = ConsoleApplication(
            self.tracker, input_fn=lambda _prompt: "NO"
        )
        with redirect_stdout(io.StringIO()):
            decline_app._dispatch("18")
        self.assertEqual(self.tracker.storage.read_records("users"), accounts_before)
        self.assertEqual(len(self.tracker.storage.read_records("income")), 2)

        confirm_app = ConsoleApplication(
            self.tracker, input_fn=lambda _prompt: "YES"
        )
        with redirect_stdout(io.StringIO()):
            confirm_app._dispatch("18")

        self.assertEqual(self.tracker.storage.read_records("users"), accounts_before)
        for collection in ("income", "expenses", "budgets", "reports"):
            with self.subTest(collection=collection):
                self.assertEqual(self.tracker.storage.read_records(collection), [])
        self.assertEqual(self.tracker.list_transactions(), [])
        self.assertEqual(self.tracker.budgets, [])

        reloaded = ExpenseTracker(self.data_dir)
        reloaded.login(self.user.user_id, PASSWORD)
        self.assertEqual(reloaded.list_transactions(), [])
        self.assertIsNone(reloaded.get_budget(2026, 4))
        new_income = reloaded.add_income("100", "Gift", date(2026, 5, 1))
        reloaded.logout()
        reloaded.login(other_user.user_id, PASSWORD)
        self.assertEqual(reloaded.list_transactions(), [])
        self.assertNotIn(new_income, reloaded.list_transactions())

    def test_failed_financial_reset_restores_collections_already_cleared(self) -> None:
        self.tracker.add_income("3200", "Salary", date(2026, 4, 1))
        self.tracker.add_expense("120", "Food", date(2026, 4, 2))
        self.tracker.set_budget(2026, 4, "600")
        ReportGenerator(self.tracker).generate_monthly_report(2026, 4)
        collections = ("income", "expenses", "budgets", "reports")
        before = {
            collection: self.tracker.storage.read_records(collection)
            for collection in collections
        }
        write_records = self.tracker.storage.write_records

        def fail_on_expense_clear(
            collection: str, records: list[dict[str, object]]
        ) -> None:
            if collection == "expenses" and not records:
                raise StorageError("simulated storage failure")
            write_records(collection, records)

        with patch.object(
            self.tracker.storage, "write_records", side_effect=fail_on_expense_clear
        ):
            with self.assertRaisesRegex(StorageError, "previous records were restored"):
                self.tracker.reset_financial_history()

        self.assertEqual(
            {
                collection: self.tracker.storage.read_records(collection)
                for collection in collections
            },
            before,
        )
        self.assertEqual(len(self.tracker.list_transactions()), 2)

    def test_legacy_single_user_records_are_migrated_without_data_loss(self) -> None:
        storage = FileHandler(self.data_dir)
        storage.write_records("users", [{"name": "Legacy Person", "email": "legacy@example.com"}])
        storage.write_records("income", [{
            "id": "TXN-LEGACY-IN", "type": "income", "amount": "900.00",
            "category": "Salary", "date": "2026-04-01", "description": "",
        }])
        storage.write_records("expenses", [{
            "id": "TXN-LEGACY-OUT", "type": "expense", "amount": "25.00",
            "category": "Food", "date": "2026-04-02", "description": "",
        }])
        storage.write_records("budgets", [{"year": 2026, "month": 4, "amount": "300"}])
        storage.write_records("reports", [{
            "year": 2026, "month": 4, "generated_at": "2026-04-30", "content": "Old report",
        }])

        migrated = ExpenseTracker(self.data_dir)
        legacy_user = migrated.accounts_needing_password_setup()[0]
        self.assertTrue(legacy_user.user_id.startswith("USR-"))
        self.assertEqual(len(migrated.storage.read_records("income")), 1)
        self.assertEqual(
            migrated.storage.read_records("income")[0]["user_id"], legacy_user.user_id
        )
        migrated.set_legacy_password(legacy_user.user_id, PASSWORD)
        migrated.login(legacy_user.user_id, PASSWORD)
        self.assertEqual(migrated.total_income(), Decimal("900.00"))
        self.assertEqual(migrated.total_expenses(), Decimal("25.00"))
        self.assertEqual(migrated.get_budget(2026, 4).amount, Decimal("300.00"))
        self.assertEqual(
            migrated.storage.read_records("reports")[0]["user_id"], legacy_user.user_id
        )

    def test_ambiguous_legacy_ownership_stops_without_changing_records(self) -> None:
        storage = FileHandler(self.data_dir)
        old_users = [
            {"name": "First Person", "email": "first@example.com"},
            {"name": "Second Person", "email": "second@example.com"},
        ]
        old_income = [{
            "id": "TXN-UNASSIGNED", "type": "income", "amount": "40",
            "category": "Gift", "date": "2026-04-01", "description": "",
        }]
        storage.write_records("users", old_users)
        storage.write_records("income", old_income)
        with self.assertRaises(StorageError):
            ExpenseTracker(self.data_dir)
        self.assertEqual(storage.read_records("users"), old_users)
        self.assertEqual(storage.read_records("income"), old_income)

    def test_invalid_filter_period_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            self.tracker.list_transactions(month=4)

    def test_invalid_calculation_years_and_months_are_rejected(self) -> None:
        for year in (0, -1, 10000):
            with self.subTest(year=year):
                with self.assertRaises(ValidationError):
                    self.tracker.available_balance(4, year)
                with self.assertRaises(ValidationError):
                    self.tracker.total_income(4, year)
                with self.assertRaises(ValidationError):
                    self.tracker.list_transactions(month=4, year=year)
                with self.assertRaises(ValidationError):
                    self.tracker.financial_summary(year, 4)
                with self.assertRaises(ValidationError):
                    self.tracker.get_budget(year, 4)
        for month in (0, 13):
            with self.subTest(month=month):
                with self.assertRaises(ValidationError):
                    self.tracker.available_balance(month, 2026)
                with self.assertRaises(ValidationError):
                    self.tracker.total_expenses(month, 2026)

    def test_case_variant_duplicate_transaction_ids_are_rejected(self) -> None:
        record = {
            "id": "TXN-aBc123",
            "type": "income",
            "amount": "1.00",
            "category": "Gift",
            "date": "2026-04-01",
            "description": "",
            "user_id": self.user.user_id,
        }
        self.tracker.storage.write_records(
            "income", [record, dict(record, id="txn-ABC123")]
        )
        with self.assertRaisesRegex(StorageError, "duplicate IDs"):
            ExpenseTracker(self.data_dir)

    def test_duplicate_saved_budget_periods_are_rejected(self) -> None:
        budget = {
            "year": 2026,
            "month": 4,
            "amount": "100.00",
            "user_id": self.user.user_id,
        }
        self.tracker.storage.write_records(
            "budgets", [budget, dict(budget, amount="200.00")]
        )
        with self.assertRaisesRegex(StorageError, "duplicate user/month"):
            ExpenseTracker(self.data_dir)

    def test_malformed_saved_fields_and_encoding_raise_storage_errors(self) -> None:
        invalid_profiles = [{"name": None, "email": "invalid@example.com"}]
        with tempfile.TemporaryDirectory() as root:
            storage = FileHandler(root)
            storage.write_records("users", invalid_profiles)
            with self.assertRaises(StorageError):
                ExpenseTracker(root)

        invalid_transaction = {
            "id": "TXN-INVALID",
            "type": "income",
            "amount": [],
            "category": "Gift",
            "date": "2026-04-01",
            "description": "",
            "user_id": self.user.user_id,
        }
        with tempfile.TemporaryDirectory() as root:
            storage = FileHandler(root)
            storage.write_records("users", [self.user.to_dict()])
            storage.write_records("income", [invalid_transaction])
            with self.assertRaises(StorageError):
                ExpenseTracker(root)

        noncanonical_date = dict(invalid_transaction, amount="1.00", date="20260401")
        with tempfile.TemporaryDirectory() as root:
            storage = FileHandler(root)
            storage.write_records("users", [self.user.to_dict()])
            storage.write_records("income", [noncanonical_date])
            with self.assertRaises(StorageError):
                ExpenseTracker(root)

        with tempfile.TemporaryDirectory() as root:
            storage = FileHandler(root)
            storage.write_records("users", [self.user.to_dict()])
            storage.write_records("reports", [{"user_id": ["invalid-owner"]}])
            with self.assertRaises(StorageError):
                ExpenseTracker(root)

        with tempfile.TemporaryDirectory() as root:
            storage = FileHandler(root)
            (Path(root) / "users.txt").write_bytes(b"\xff")
            with self.assertRaises(StorageError):
                storage.read_records("users")

    def test_console_search_update_and_confirmed_delete(self) -> None:
        self.tracker.add_income("100", "Gift", date(2026, 4, 1))
        transaction = self.tracker.add_expense("20", "Food", date(2026, 4, 2), "Lunch")
        answers = iter([
            transaction.transaction_id,
            transaction.transaction_id, "22", "Dining", "Dinner", "2026-04-03",
            transaction.transaction_id, "yes",
        ])
        app = ConsoleApplication(self.tracker, input_fn=lambda _prompt: next(answers))
        with redirect_stdout(io.StringIO()):
            app._dispatch("9")
            app._dispatch("10")
            updated = self.tracker.find_transaction(transaction.transaction_id)
            self.assertEqual(updated.amount, Decimal("22.00"))
            self.assertEqual(updated.category, "Dining")
            app._dispatch("11")
        self.assertIsNone(self.tracker.find_transaction(transaction.transaction_id))

    def test_create_profile_from_account_menu_switches_without_copying_records(self) -> None:
        original_transaction = self.tracker.add_income("300", "Gift")
        answers = iter(["Second User", "second@example.com"])
        app = ConsoleApplication(
            self.tracker,
            input_fn=lambda _prompt: next(answers),
            password_fn=lambda _prompt: PASSWORD,
        )
        with redirect_stdout(io.StringIO()):
            app._dispatch("1")
        second_user_id = self.tracker.user.user_id
        self.assertNotEqual(second_user_id, self.user.user_id)
        self.assertEqual(self.tracker.list_transactions(), [])
        self.tracker.logout()
        self.tracker.login(self.user.user_id, PASSWORD)
        self.assertEqual(self.tracker.list_transactions(), [original_transaction])

    def test_console_registration_logout_and_existing_user_login(self) -> None:
        fresh_tracker = ExpenseTracker(self.data_dir / "console")
        generated: dict[str, str] = {}
        menu_count = 0

        def answer(prompt: str) -> str:
            nonlocal menu_count
            self.assertIn("Press 0 to go back", prompt)
            if prompt.startswith("Choose a welcome option"):
                return "1" if "user_id" not in generated else "2"
            if prompt.startswith("Full name"):
                return "New Console User"
            if prompt.startswith("Email address"):
                return "console@example.com"
            if prompt.startswith("Your sign-in ID"):
                return generated["user_id"]
            if prompt.startswith("Choose an account option"):
                menu_count += 1
                if menu_count == 1:
                    generated["user_id"] = fresh_tracker.current_user.user_id
                    return "16"
                if menu_count == 2:
                    return "2"
                if menu_count == 3:
                    return "17"
                return "yes"
            if prompt.startswith("Press Enter to return"):
                return ""
            if prompt.startswith("Are you sure you want to exit"):
                return "yes"
            self.fail(f"Unexpected console prompt: {prompt}")

        app = ConsoleApplication(
            fresh_tracker,
            input_fn=answer,
            password_fn=lambda prompt: self._password_with_back_hint(prompt),
        )
        output = io.StringIO()
        with redirect_stdout(output):
            app.run()
        self.assertIn("You have been signed out.", output.getvalue())
        self.assertIn("Welcome back, New Console User.", output.getvalue())
        self.assertIn("Sign-in ID:", output.getvalue())
        self.assertIsNone(fresh_tracker.current_user)

    def test_console_completes_every_financial_menu_action(self) -> None:
        fresh_tracker = ExpenseTracker(self.data_dir / "full-console")
        responses = deque([
            "1", "Console Person", "full-console@example.com",
            "2", "",
            "3", "Updated Console Person", "", "",
            "4", "1200", "Salary", "April salary", "2026-04-01", "",
            "5", "25.50", "Food", "Lunch", "2026-04-02", "",
            "6", "",
            "7", "",
            "8", "expense", "Food", "4", "2026", "",
            "9", "",
            "10", "30.00", "Dining", "Dinner", "2026-04-04", "",
            "11", "y", "",
            "12", "4", "2026", "500", "",
            "13", "4", "2026", "",
            "14", "4", "2026", "",
            "15", "4", "2026", "",
            "16", "",
            "2", "2", "",
            "17",
        ])
        generated: dict[str, str] = {}
        account_menu_count = 0
        seen_prompts: list[str] = []

        def answer(prompt: str) -> str:
            nonlocal account_menu_count
            self.assertIn("Press 0 to go back", prompt)
            seen_prompts.append(prompt)
            if prompt.startswith("Choose an account option"):
                account_menu_count += 1
                if account_menu_count == 1:
                    generated["user_id"] = fresh_tracker.current_user.user_id
            if prompt.startswith("Enter the transaction ID shown") or (
                prompt.startswith("Enter the transaction ID you want to")
            ):
                return generated["transaction_id"]
            if prompt.startswith("Your sign-in ID"):
                return generated["user_id"]
            if prompt.startswith("Press Enter to return"):
                if fresh_tracker.current_user is not None:
                    expenses = fresh_tracker.expenses
                    if expenses and "transaction_id" not in generated:
                        generated["transaction_id"] = expenses[-1].transaction_id
            if prompt.startswith("Are you sure you want to exit"):
                return "yes"
            if not responses:
                self.fail(
                    f"Unexpected console prompt: {prompt}; recent prompts: "
                    f"{seen_prompts[-16:]}"
                )
            return responses.popleft()

        app = ConsoleApplication(
            fresh_tracker,
            input_fn=answer,
            password_fn=lambda prompt: self._password_with_back_hint(prompt),
        )
        output = io.StringIO()
        with redirect_stdout(output):
            app.run()
        result = output.getvalue()
        self.assertIn("MY PROFILE", result)
        self.assertIn("Income recorded successfully!", result)
        self.assertIn("Expense recorded successfully!", result)
        self.assertIn("Income Added: ₹1,200.00", result)
        self.assertIn("Expense Deducted: ₹25.50", result)
        self.assertIn("Updated Available Balance: ₹1,200.00", result)
        self.assertIn("PERSONAL FINANCIAL SUMMARY", result)
        self.assertIn("Available Balance:  ₹1,200.00", result)
        self.assertIn("Your monthly report has been saved.", result)
        self.assertIn("₹1,200.00", result)
        self.assertFalse(responses)

        reloaded = ExpenseTracker(self.data_dir / "full-console")
        reloaded.login(generated["user_id"], PASSWORD)
        self.assertEqual(reloaded.total_income(4, 2026), Decimal("1200.00"))
        self.assertEqual(reloaded.total_expenses(4, 2026), Decimal("0.00"))
        self.assertEqual(reloaded.get_budget(2026, 4).amount, Decimal("500.00"))

    def _password_with_back_hint(self, prompt: str) -> str:
        self.assertIn("Press 0 to go back", prompt)
        return PASSWORD

if __name__ == "__main__":
    unittest.main()
