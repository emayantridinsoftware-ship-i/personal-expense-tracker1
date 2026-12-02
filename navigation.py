"""Reusable console input helpers with consistent back navigation."""

from dataclasses import dataclass
from typing import Any, Callable

from exceptions import ValidationError


class BackNavigation(Exception):
    """Signal that the user wants to leave the current input flow."""


def _identity(value: str, _values: list[Any]) -> str:
    return value


@dataclass(frozen=True)
class PromptField:
    """One field in a back-navigable input form."""

    prompt: str | Callable[[list[Any]], str]
    parse: Callable[[str, list[Any]], Any] = _identity
    hidden: bool = False


class InputNavigator:
    """Add the Back hint to prompts and preserve values while moving between fields."""

    BACK_HINT = "(Press 0 to go back)"

    def __init__(
        self,
        input_fn: Callable[[str], str],
        password_fn: Callable[[str], str],
        output_fn: Callable[[str], None] = print,
    ) -> None:
        """Create a navigator using the application's input and output functions."""
        self.input_fn = input_fn
        self.password_fn = password_fn
        self.output = output_fn

    def ask(
        self, prompt: str, *, hidden: bool = False, allow_back_choice: bool = False
    ) -> str:
        """Read one value with a Back hint; optionally return 0 for menu routing."""
        formatted_prompt = f"{prompt.rstrip()} {self.BACK_HINT}: "
        reader = self.password_fn if hidden else self.input_fn
        value = reader(formatted_prompt)
        if value.strip() == "0" and not allow_back_choice:
            raise BackNavigation
        return value

    def collect(self, fields: list[PromptField]) -> tuple[Any, ...]:
        """Read a form; 0 revisits the previous field and retains entered values."""
        values: list[Any] = [None] * len(fields)
        index = 0
        while index < len(fields):
            field = fields[index]
            prompt = field.prompt(values) if callable(field.prompt) else field.prompt
            try:
                raw_value = self.ask(prompt, hidden=field.hidden)
            except BackNavigation:
                if index == 0:
                    raise
                index -= 1
                self.output("Going back to the previous step. Your earlier entries are kept.")
                continue
            try:
                values[index] = field.parse(raw_value, values)
            except ValidationError as error:
                self.output(f"Please try again: {error}")
                continue
            except ValueError:
                self.output("Please check that value and try again.")
                continue
            index += 1
        return tuple(values)
