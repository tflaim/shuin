"""A CHECK list and the Python set that gates that write stay the same set."""

import re
from pathlib import Path

from shuin.ledger import (
    BLOCK_REASONS,
    EVENT_TYPES,
    KINDS,
    PROCESS_STATUSES,
    PROCESS_STEPS,
    ROLES,
    TRUST_KINDS,
    UPDATE_KINDS,
)

ROOT = Path(__file__).resolve().parents[1]
PAIRS = (
    ("agents", "kind", "KINDS"),
    ("agents", "role", "ROLES"),
    ("tasks", "blocked_reason", "BLOCK_REASONS"),
    ("updates", "kind", "UPDATE_KINDS"),
    ("trust_events", "kind", "TRUST_KINDS"),
    ("process_runs", "step", "PROCESS_STEPS"),
    ("process_runs", "status", "PROCESS_STATUSES"),
    ("subscriptions", "event_type", "EVENT_TYPES"),
)
FIX = (
    "Make the CHECK list the same set as the Python constant, "
    "and add a new migration instead of editing a CHECK that already shipped."
)


def _strip_line_comments(sql: str) -> str:
    return "\n".join(line.split("--", 1)[0] for line in sql.splitlines())


def _create_tables(sql: str) -> list[tuple[str, str]]:
    found = []
    for match in re.finditer(r"CREATE TABLE(?: IF NOT EXISTS)?\s+(\w+)\s*\(", sql, re.IGNORECASE):
        start = match.end()
        depth = 1
        index = start
        while index < len(sql) and depth:
            if sql[index] == "(":
                depth += 1
            elif sql[index] == ")":
                depth -= 1
            index += 1
        found.append((match.group(1), _strip_line_comments(sql[start : index - 1])))
    return found


def _check_values(body: str, column: str) -> list[set[str]]:
    pattern = re.compile(
        rf"CHECK\s*\(\s*(?:{column}\s+IS\s+NULL\s+OR\s+)?{column}\s+IN\s*\(([^)]*)\)",
        re.IGNORECASE | re.DOTALL,
    )
    return [set(re.findall(r"'([^']*)'", match.group(1))) for match in pattern.finditer(body)]


def _show(found: list[set[str]]) -> str:
    if not found:
        return "missing"
    return " and ".join(str(sorted(item)) for item in found)


def enum_mismatches(schema_sql: str, migration_sql: str, values: dict[str, set[str]]) -> list[str]:
    problems = []
    schema_tables = dict(_create_tables(schema_sql))
    for table, column, name in PAIRS:
        expected = values[name]
        schema_found = _check_values(schema_tables.get(table, ""), column)
        if schema_found != [expected]:
            problems.append(
                f"shuin/schema.sql {table}.{column} is {_show(schema_found)} "
                f"but {name} in shuin/ledger.py is {sorted(expected)}. {FIX}"
            )
        for created, body in _create_tables(migration_sql):
            base = created[: -len("_new")] if created.endswith("_new") else created
            if base != table:
                continue
            for got in _check_values(body, column):
                if got != expected:
                    problems.append(
                        f"shuin/db.py {created}.{column} is {sorted(got)} "
                        f"but {name} in shuin/ledger.py is {sorted(expected)}. {FIX}"
                    )
    return problems


def test_sql_checks_match_the_python_sets():
    values = {
        "KINDS": set(KINDS),
        "ROLES": set(ROLES),
        "BLOCK_REASONS": set(BLOCK_REASONS),
        "UPDATE_KINDS": set(UPDATE_KINDS),
        "TRUST_KINDS": set(TRUST_KINDS),
        "PROCESS_STEPS": set(PROCESS_STEPS),
        "PROCESS_STATUSES": set(PROCESS_STATUSES),
        "EVENT_TYPES": set(EVENT_TYPES),
    }
    problems = enum_mismatches(
        (ROOT / "shuin" / "schema.sql").read_text(encoding="utf-8"),
        (ROOT / "shuin" / "db.py").read_text(encoding="utf-8"),
        values,
    )
    assert problems == []
