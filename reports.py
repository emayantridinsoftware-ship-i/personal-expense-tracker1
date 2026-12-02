"""Monthly financial report generation and persistence."""

from datetime import date
from decimal import Decimal

from expense_tracker import ExpenseTracker


class ReportGenerator:
    """Format and persist human-readable monthly reports."""

    def __init__(self, tracker: ExpenseTracker) -> None:
        """Create a report generator for a tracker instance."""
        self.tracker = tracker

    def generate_monthly_report(self, year: int, month: int) -> str:
        """Generate a month-specific report and save it to reports.txt."""
        summary = self.tracker.financial_summary(year, month)
        budget = summary["budget"]
        lines = [
            f"PERSONAL FINANCIAL SUMMARY",
            f"{date(year, month, 1):%B %Y}",
            "=" * 48,
            f"Money Received:    {self._money(summary['income'])}",
            f"Money Spent:       {self._money(summary['expenses'])}",
            f"Available Balance: {self._money(summary['balance'])}",
            "",
            "WHERE YOUR MONEY WENT",
        ]
        if summary["categories"]:
            lines.extend(
                f"{category}: {self._money(amount)}"
                for category, amount in summary["categories"].items()
            )
        else:
            lines.append("No spending recorded for this month.")
        highest = summary["highest_expense"]
        lowest = summary["lowest_expense"]
        lines.extend([
            "",
            f"Highest Expense: {self._money(highest.amount) if highest else 'Not available'}",
            f"Lowest Expense: {self._money(lowest.amount) if lowest else 'Not available'}",
            f"Top Spending Category: {summary['highest_category'] or 'Not available'}",
            "",
        ])
        if budget["budget"] is None:
            lines.append("Monthly Budget: Not Set")
        else:
            lines.extend([
                f"Monthly Budget: {self._money(budget['budget'])}",
                f"Remaining Budget: {self._money(budget['remaining'])}",
                f"Budget Used: {budget['utilization']:.1f}% ({budget['status']})",
            ])
        report = "\n".join(lines)
        self.tracker.storage.append_record(
            "reports",
            {"year": year, "month": month, "generated_at": date.today().isoformat(),
             "user_id": self.tracker.user.user_id, "content": report},
        )
        return report

    @staticmethod
    def _money(amount: Decimal) -> str:
        return f"₹{amount:,.2f}"
