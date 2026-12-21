"""Defenses against spreadsheet formula injection in exported tabular data."""

# SECURITY: Values starting with these characters may execute as formulas when a
# markdown/CSV table is opened in Excel, LibreOffice Calc, or Google Sheets
# (CWE-1236). Prefix with a single quote to force literal interpretation.
_FORMULA_PREFIX_CHARS = "=+-@\t\r"  # ⚡ Bolt Optimization: Use string for O(1)-like C-level character lookup

__all__ = ["escape_spreadsheet_formula"]


def escape_spreadsheet_formula(value: str) -> str:
    """Return *value* safe for spreadsheet cells sourced from untrusted text.

    PR titles, branch names, and author logins are attacker-influenceable via
    GitHub and must not be emitted into inventory tables without escaping.
    """
    if not value:
        return value
    if value[0] in _FORMULA_PREFIX_CHARS:
        return "'" + value
    # SECURITY: Bare lstrip() removes every character Python treats as
    # whitespace (\v, \f, NBSP, U+2000–U+200A, U+3000), not just space/newline.
    # Narrow strip sets reopen a formula-injection bypass (CWE-1236).
    stripped = value.lstrip()
    if stripped and stripped[0] in _FORMULA_PREFIX_CHARS:
        return "'" + value
    return value
