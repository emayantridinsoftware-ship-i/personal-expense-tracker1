"""Tests for prompt hints, step-back behavior, and cancellation safety."""

from contextlib import redirect_stdout
from datetime import date
import io
from pathlib import Path
import tempfile
import unittest

from expense_tracker import ExpenseTracker
from file_handler import FileHandler
from main import ConsoleApplication
from navigation import BackNavigation, InputNavigator, PromptField


PASSWORD = "navigation-test-password"


class InputNavigatorTests(unittest.TestCase):
    """Verify every field uses the same visible and hidden Back behavior."""

    def test_visible_hidden_and_menu_prompts_show_back_instruction(self) -> None:
        seen: list[str] = []
        navigator = InputNavigator(
            input_fn=lambda prompt: seen.append(prompt) or "0",
            password_fn=lambda prompt: seen.append(prompt) or "0",
            output_fn=lambda _message: None,
        )
        with self.assertRaises(BackNavigation):
            navigator.ask("Email address")
        with self.assertRaises(BackNavigation):
            navigator.ask("Password", hidden=True)
        self.assertEqual(navigator.ask("Choose an option", allow_back_choice=True), "0")
        self.assertEqual(len(seen), 3)
        self.assertTrue(all("(Press 0 to go back)" in prompt for prompt in seen))

    def test_back_moves_one_step_and_keeps_earlier_values(self) -> None:
        answers = iter(["Alex", "old@example.com", "first-password", "0",
                        "new-password", "new-password"])
        seen: list[str] = []
        navigator = InputNavigator(
            input_fn=lambda prompt: seen.append(prompt) or next(answers),
            password_fn=lambda prompt: seen.append(prompt) or next(answers),
            output_fn=lambda _message: None,
        )
        fields = [
            PromptField("Name"),
            PromptField("Email"),
            PromptField("Password", hidden=True),
            PromptField("Confirm password", hidden=True),
        ]
        values = navigator.collect(fields)
        self.assertEqual(values, ("Alex", "old@example.com", "new-password", "new-password"))
        self.assertTrue(all("(Press 0 to go back)" in prompt for prompt in seen))

    def test_back_at_every_form_step_cancels_without_returning_a_partial_form(self) -> None:
        field_count = 4
        for back_at in range(field_count):
            with self.subTest(back_at=back_at):
                answers = iter(
                    ["entered"] * back_at + ["0"] + ["0"] * back_at
                )
                navigator = InputNavigator(
                    input_fn=lambda _prompt: next(answers),
                    password_fn=lambda _prompt: next(answers),
                    output_fn=lambda _message: None,
                )
                with self.assertRaises(BackNavigation):
                    navigator.collect([PromptField(f"Field {index}") for index in range(field_count)])


class ConsoleBackNavigationTests(unittest.TestCase):
    """Check that cancelling real PETBMS workflows does not persist partial data."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.tracker = ExpenseTracker(Path(self.temp_dir.name))
        self.user = self.tracker.register_user("Casey Example", "casey@example.com", PASSWORD)

    def _app(self, answers: list[str]) -> ConsoleApplication:
        iterator = iter(answers)
        return ConsoleApplication(
            self.tracker,
            input_fn=lambda _prompt: next(iterator),
            password_fn=lambda _prompt: next(iterator),
        )

    def test_back_cancels_profile_creation_and_update(self) -> None:
        app = self._app(["0"])
        with redirect_stdout(io.StringIO()):
            with self.assertRaises(BackNavigation):
                app.create_profile()
        self.assertEqual(len(self.tracker.storage.read_records("users")), 1)

        app = self._app(["Changed Name", "0", "0"])
        with redirect_stdout(io.StringIO()):
            with self.assertRaises(BackNavigation):
                app.update_profile()
        self.assertEqual(self.tracker.user.name, "Casey Example")

    def test_back_at_each_transaction_field_never_saves_partial_records(self) -> None:
        valid_values = ["25.00", "Food", "Lunch", "2026-04-04"]
        for back_at in range(len(valid_values)):
            with self.subTest(back_at=back_at):
                answers = valid_values[:back_at] + ["0"] + ["0"] * back_at
                app = self._app(answers)
                with redirect_stdout(io.StringIO()):
                    with self.assertRaises(BackNavigation):
                        app.add_expense()
                self.assertEqual(self.tracker.expenses, [])
                self.assertEqual(self.tracker.incomes, [])

    def test_back_is_available_again_after_invalid_input(self) -> None:
        app = self._app(["not-an-amount", "0"])
        with redirect_stdout(io.StringIO()):
            with self.assertRaises(BackNavigation):
                app.add_income()
        self.assertEqual(self.tracker.incomes, [])

    def test_back_during_transaction_edit_and_delete_preserves_saved_record(self) -> None:
        self.tracker.add_income("100", "Gift", date(2026, 4, 1))
        existing = self.tracker.add_expense("55", "Food", date(2026, 4, 1), "Lunch")
        app = self._app([existing.transaction_id, "60", "0", "0", "0"])
        with redirect_stdout(io.StringIO()):
            with self.assertRaises(BackNavigation):
                app.update_transaction()
        self.assertEqual(self.tracker.find_transaction(existing.transaction_id), existing)

        app = self._app([existing.transaction_id, "0", "0"])
        with redirect_stdout(io.StringIO()):
            with self.assertRaises(BackNavigation):
                app.delete_transaction()
        self.assertEqual(self.tracker.find_transaction(existing.transaction_id), existing)

    def test_back_cancels_budget_and_report_without_writing(self) -> None:
        app = self._app(["4", "0", "0"])
        with redirect_stdout(io.StringIO()):
            with self.assertRaises(BackNavigation):
                app.set_budget()
        self.assertEqual(self.tracker.budgets, [])

        app = self._app(["4", "0", "0"])
        with redirect_stdout(io.StringIO()):
            with self.assertRaises(BackNavigation):
                app.generate_report()
        self.assertEqual(self.tracker.storage.read_records("reports"), [])

    def test_back_at_reset_confirmation_preserves_all_financial_records(self) -> None:
        self.tracker.add_income("50", "Gift", date(2026, 4, 1))
        transaction = self.tracker.add_expense("25", "Food", date(2026, 4, 1))
        before = {
            collection: self.tracker.storage.read_records(collection)
            for collection in ("income", "expenses", "budgets", "reports", "users")
        }
        app = self._app(["0"])
        with redirect_stdout(io.StringIO()):
            with self.assertRaises(BackNavigation):
                app._dispatch("18")
        self.assertEqual(
            {
                collection: self.tracker.storage.read_records(collection)
                for collection in before
            },
            before,
        )
        self.assertEqual(self.tracker.find_transaction(transaction.transaction_id), transaction)

    def test_back_in_transaction_filters_returns_to_previous_filter(self) -> None:
        app = self._app(["expense", "Food", "0", "0", "0"])
        with redirect_stdout(io.StringIO()):
            with self.assertRaises(BackNavigation):
                app.show_transactions()
        self.assertEqual(self.tracker.list_transactions(), [])

    def test_back_during_legacy_password_setup_does_not_change_profile(self) -> None:
        legacy_dir = Path(self.temp_dir.name) / "legacy"
        storage = FileHandler(legacy_dir)
        storage.write_records("users", [{
            "name": "Legacy Person",
            "email": "legacy@example.com",
        }])
        legacy_tracker = ExpenseTracker(legacy_dir)
        account = legacy_tracker.accounts_needing_password_setup()[0]
        app = ConsoleApplication(
            legacy_tracker,
            input_fn=lambda _prompt: "",
            password_fn=lambda _prompt: "0",
        )
        with redirect_stdout(io.StringIO()):
            with self.assertRaises(BackNavigation):
                app.setup_legacy_profile([account])
        self.assertEqual(
            legacy_tracker.accounts_needing_password_setup()[0].user_id,
            account.user_id,
        )

        passwords = iter(["first-password", "0", PASSWORD, PASSWORD])
        app = ConsoleApplication(
            legacy_tracker,
            input_fn=lambda _prompt: "",
            password_fn=lambda _prompt: next(passwords),
        )
        with redirect_stdout(io.StringIO()):
            app.setup_legacy_profile([account])
        self.assertEqual(legacy_tracker.accounts_needing_password_setup(), [])

    def test_zero_on_login_fields_does_not_authenticate(self) -> None:
        user_id = self.user.user_id
        self.tracker.logout()
        for answers in (["0"], [user_id, "0", "0"]):
            with self.subTest(answers=answers):
                app = self._app(answers)
                with redirect_stdout(io.StringIO()):
                    with self.assertRaises(BackNavigation):
                        app.login()
                self.assertIsNone(self.tracker.current_user)

    def test_every_input_prompt_in_complete_console_run_includes_back_hint(self) -> None:
        prompt_seen: list[str] = []

        def input_fn(prompt: str) -> str:
            prompt_seen.append(prompt)
            return "3" if prompt.startswith("Choose a welcome option") else "yes"

        app = ConsoleApplication(
            ExpenseTracker(Path(self.temp_dir.name) / "prompt-check"),
            input_fn=input_fn,
        )
        with redirect_stdout(io.StringIO()):
            app.run()
        self.assertTrue(prompt_seen)
        self.assertTrue(all("(Press 0 to go back)" in prompt for prompt in prompt_seen))

    def test_back_moves_between_account_menu_and_signed_in_home_without_logout(self) -> None:
        responses = iter(["0", "0", "17", "16", ""])
        account_menu_count = 0
        was_signed_in_at_home = False

        def input_fn(prompt: str) -> str:
            nonlocal account_menu_count, was_signed_in_at_home
            self.assertIn("(Press 0 to go back)", prompt)
            if prompt.startswith("Choose an account option"):
                account_menu_count += 1
            if prompt.startswith("Choose a home option"):
                was_signed_in_at_home = self.tracker.current_user is not None
            if prompt.startswith("Are you sure you want to exit"):
                return "0"
            return next(responses)

        app = ConsoleApplication(self.tracker, input_fn=input_fn)
        with redirect_stdout(io.StringIO()):
            app._account_loop()
        self.assertTrue(was_signed_in_at_home)
        self.assertEqual(account_menu_count, 3)
        self.assertTrue(app.running)
        self.assertIsNone(self.tracker.current_user)

    def test_welcome_back_and_exit_confirmation_back_are_distinct(self) -> None:
        answers = iter(["0", "3", "0", "3", "yes"])
        prompts: list[str] = []

        def input_fn(prompt: str) -> str:
            prompts.append(prompt)
            self.assertIn("(Press 0 to go back)", prompt)
            return next(answers)

        app = ConsoleApplication(
            ExpenseTracker(Path(self.temp_dir.name) / "welcome-navigation"),
            input_fn=input_fn,
        )
        output = io.StringIO()
        with redirect_stdout(output):
            app.run()
        self.assertIn("You're at the welcome screen", output.getvalue())
        self.assertIn("Operation cancelled. Returning to the welcome menu.", output.getvalue())
        self.assertFalse(app.running)
        self.assertTrue(all("(Press 0 to go back)" in prompt for prompt in prompts))
