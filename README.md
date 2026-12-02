# Personal Expense Tracker & Budget Management System

PETBMS is a local, multi-user console application for managing personal income, expenses, monthly spending limits, and financial reports. It uses Core Python only and stores records in readable text files.

## What it helps you do

- Create an account with a unique sign-in ID and password; sign in, sign out, or switch accounts.
- Keep each account's profile, transactions, budgets, and reports separate.
- Add, view, search, edit, and confirm deletion of income and expenses.
- Recalculate each user's available balance from saved income and expense records after every change.
- Prevent recording or editing transactions in a way that would create a new overdraft.
- Filter transactions by type, category, month, and year.
- Set a monthly spending limit and see remaining funds and utilization.
- Get a warning at 80% utilization and an alert when spending goes over the limit.
- Review monthly totals, available balance, category spending, and highest/lowest expenses.
- Save readable monthly reports.

All amounts are shown in Indian rupees (₹) with two decimal places.

## Requirements

- Python 3.10 or later
- No third-party packages

## Run the application

From the project directory:

```powershell
python main.py
```

The welcome screen lets you create a profile, sign in, or exit. New profiles are signed in immediately. Choose **16. Logout** to return to the welcome screen or **17. Exit** to close the application. Password entry is hidden where the terminal supports it.

Every prompt shows **(Press 0 to go back)**. In a multi-step form, `0` returns to the previous field and keeps earlier entries where possible; `0` at the first field cancels without saving. Menus also show **0. Back to Previous Menu**. Back is separate from Logout and Exit; Exit asks for confirmation. The welcome screen is the starting screen, so choosing `0` there keeps you at the welcome screen.

The first time you open a workspace containing data from the earlier single-profile version, PETBMS preserves those records, assigns them to the existing profile, creates a sign-in ID, and asks you to set a password. Keep the displayed sign-in ID for future logins.

To keep data in a different folder, set the environment variable before launching:

```powershell
$env:PETBMS_DATA_DIR = "C:\Users\me\PETBMS-data"
python main.py
```

## Using the menus

After signing in, choose **4. Add Income** to record salary or another source and **5. Add Expense** to record spending. **7. View Expenses** retains the expense table and then shows the signed-in user's all-time income, expense, and available-balance totals when no period filter is applied. Confirmations show the previous and recalculated balance for the transaction's calendar month. Editing or deleting a transaction recalculates its affected month; moving a transaction to another month shows both months. Previous months never contribute to a selected month's balance. Income cannot be reduced or removed if doing so would leave that month's expenses uncovered, and expenses cannot exceed that month's available balance. Option **8** offers optional transaction type, category, month, and year filters. The financial summary and monthly reports show only the selected month's totals and available balance; monthly budgets remain separate. Option **18** resets financial history for every user; it requires typing `YES` exactly. `NO`, any other response, or `0` cancels without changing records. Dates use `YYYY-MM-DD`; blank dates use today. Month/year prompts default to the current period.

Transaction IDs identify a specific record. Save an ID from the confirmation message or transaction list to find, edit, or remove that record later.

## Project layout

| File or folder | Responsibility |
| --- | --- |
| `main.py` | Welcome/sign-in screens, account menu, prompts, tables, and friendly messages |
| `user.py` | Profile validation, unique user IDs, and salted password hashing |
| `transaction.py` | Shared transaction model and money validation |
| `income.py`, `expense.py` | Income and expense transaction types |
| `budget.py` | Monthly spending-limit model |
| `expense_tracker.py` | Account management, ownership checks, business rules, and calculations |
| `reports.py` | Monthly report generation and storage |
| `file_handler.py` | JSON Lines text-file storage and safe atomic rewrites |
| `navigation.py` | Shared prompt formatting, input validation retries, and step-back handling |
| `exceptions.py` | Application-specific errors |
| `data/` | User, income, expense, budget, and report text files |
| `tests/` | Automated tests for accounts, isolation, migration, and finance workflows |

## Data, privacy, and recovery

The files in `data/` use JSON Lines: one JSON record per line. Each financial record includes its owning user ID, and the application only loads a signed-in user's records into the user-facing financial views. Passwords are stored as salted PBKDF2 hashes, not plain text. Additions, edits, and deletions use temporary files and atomic replacement to reduce the chance of corrupting existing records. The reset clears only income, expense, budget, and report files; it leaves user profiles and sign-in credentials intact. Any signed-in user can initiate this all-user reset, which requires typing `YES` exactly. If a reset write fails, collections already cleared are restored where possible and the error is reported; a reset across multiple files cannot be atomic in the event of a process or power failure. Runtime `data/*.txt` files are ignored by Git so personal financial records are not accidentally committed; missing files are created automatically when the application starts.

These are local text files and are **not encrypted**. Protect the data folder with appropriate operating-system file permissions, especially on a shared computer, and make backups before manually editing or moving it. The application does not send records to an external service.

The upgrade from the earlier single-profile version assigns unowned existing records only when there is exactly one saved profile. If ownership is ambiguous, startup stops with a clear storage message and leaves the financial files unchanged rather than assigning records to the wrong person.

## Input and error handling

Amounts must be positive, finite, and have no more than two decimal places. Dates, months, years, profile details, duplicate email addresses, and passwords are validated. Stored dates must use `YYYY-MM-DD`; invalid saved-data types and text encodings are reported as storage errors instead of raw Python exceptions. Sign-in IDs are matched case-insensitively with surrounding whitespace ignored; passwords are checked exactly as entered, including intentional spaces. Expenses must fit within the user's available balance, and balance is recalculated from saved transactions rather than maintained as a separate value. Registration updates in-memory account state only after the profile has been persisted. Invalid sign-in details use a generic message. File and saved-data problems are reported without silently discarding records.

## Tests

Run the automated suite:

```powershell
python -m unittest discover -s tests -v
```

Validate syntax:

```powershell
python -m compileall -q .
```

See [TEST_CASES.md](TEST_CASES.md) for individual scenarios and the latest recorded results.
