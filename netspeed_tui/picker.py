"""Interactive terminal pickers (arrow-key checkbox menus) for the CLI."""
import sys

import questionary


def pick_programs(programs):
    """Checkbox-select one or more of the given program names.

    Returns [] if there's no interactive terminal to prompt on, or the user
    cancelled (ctrl+C / esc) without selecting anything.
    """
    if not programs or not sys.stdin.isatty():
        return []
    selected = questionary.checkbox(
        "Which program(s) do you want to watch?",
        choices=programs,
    ).ask()
    return selected or []
