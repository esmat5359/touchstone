#!/usr/bin/env python3
"""Client-side helpers for Touchstone.

Everything here mirrors a rule the contract enforces, so a funder or contestant can compute a
commitment, check a test suite, or predict a ranking before spending a transaction.

    python scripts/touchstone_tools.py salt
    python scripts/touchstone_tools.py task-commitment --funder 0x.. --contest-id C-1 \
        --tests-file suite.txt --salt <salt>
    python scripts/touchstone_tools.py entry-commitment --funder 0x.. --contest-id C-1 \
        --entrant 0x.. --prompt-file prompt.txt --salt <salt>
    python scripts/touchstone_tools.py check-suite --tests-file suite.txt \
        --labels t1,t2,t3 --items 6 --pass-percent 80

The test suite file has one item per line as ``label|text``.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import secrets
import sys

TASK_DOMAIN = "touchstone-task-v1"
ENTRY_DOMAIN = "touchstone-entry-v1"
MIN_ITEMS = 4
MAX_ITEMS = 8
MAX_ITEM_CHARS = 300
MAX_TESTS_TEXT = 3500
MAX_PROMPT = 1200
MIN_LEAK_CHARS = 24
MIN_PASS_PERCENT = 60
LABEL_PATTERN = re.compile(r"[a-z][a-z0-9_]{0,23}")
SALT_PATTERN = re.compile(r"[A-Za-z0-9_.~-]{16,64}")

_INVISIBLE = re.compile(
    "[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180e\u200b\u200e\u200f"
    "\u202a-\u202e\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff9-\ufffb"
    "\U000e0000-\U000e007f\U000e0100-\U000e01ef]"
)
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029]")


def sha256_hex(raw: bytes) -> str:
    return "0x" + hashlib.sha256(raw).hexdigest()


def fields_hash(fields: list[str]) -> str:
    """Length-prefixed SHA-256, identical to the contract's ``_fields_hash``."""
    data = b""
    for field in fields:
        encoded = field.encode("utf-8")
        data += len(encoded).to_bytes(4, "big") + encoded
    return sha256_hex(data)


def contest_key(funder_hex: str, contest_id: str) -> str:
    return funder_hex.lower() + ":" + contest_id


def task_commitment(funder_hex: str, contest_id: str, tests_text: str, salt: str) -> str:
    return fields_hash([TASK_DOMAIN, contest_key(funder_hex, contest_id), tests_text, salt])


def entry_commitment(funder_hex: str, contest_id: str, entrant_hex: str, prompt: str,
                     salt: str) -> str:
    return fields_hash([ENTRY_DOMAIN, contest_key(funder_hex, contest_id),
                        entrant_hex.lower(), prompt, salt])


def new_salt() -> str:
    """32 URL-safe characters; the contract accepts 16 to 64 of ``[A-Za-z0-9_.~-]``."""
    salt = secrets.token_urlsafe(24)
    assert SALT_PATTERN.fullmatch(salt)
    return salt


def build_tests_text(items: list[tuple[str, str]]) -> str:
    """Serialize ``(label, text)`` pairs into the ``label|text`` line format."""
    return "\n".join(f"{label}|{text}" for label, text in items)


def sanitize(text: str) -> str:
    return _CONTROL.sub(" ", _INVISIBLE.sub("", text))


def flat(text: str) -> str:
    return " ".join(sanitize(text).lower().split())


def pass_count(item_count: int, pass_percent: int) -> int:
    return (item_count * pass_percent + 99) // 100


def parse_tests_text(text: str, labels: list[str], count: int) -> list[tuple[str, str]]:
    """Return the parsed items or raise ValueError with the contract's rejection reason."""
    items: list[tuple[str, str]] = []
    seen: set[str] = set()
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        head, separator, body = line.partition("|")
        label, body = head.strip(), body.strip()
        if not separator or label not in labels:
            raise ValueError("Test item has an unknown label")
        if (not body or len(body) > MAX_ITEM_CHARS or "\r" in body
                or sanitize(body) != body):
            raise ValueError("Invalid test item")
        folded = flat(body)
        if folded in seen:
            raise ValueError("Duplicate test item")
        seen.add(folded)
        items.append((label, body))
    if len(items) != count:
        raise ValueError("Test item count does not match the contest")
    return items


def check_suite(text: str, labels: list[str], count: int, pass_percent: int) -> list[str]:
    """Problems that would make ``reveal_tests`` revert. An empty list means it should pass."""
    problems = []
    if len(text) > MAX_TESTS_TEXT:
        problems.append("Test suite is too large")
    if not MIN_ITEMS <= count <= MAX_ITEMS:
        problems.append("Invalid item count")
    if not MIN_PASS_PERCENT <= pass_percent <= 100:
        problems.append("Invalid pass percent")
    if not 2 <= len(labels) <= 6 or len(set(labels)) != len(labels) or not all(
            LABEL_PATTERN.fullmatch(label) for label in labels):
        problems.append("Invalid label set")
    if problems:
        return problems
    try:
        items = parse_tests_text(text, labels, count)
    except ValueError as error:
        return [str(error)]
    sizes: dict[str, int] = {}
    for label, _body in items:
        sizes[label] = sizes.get(label, 0) + 1
    if len(sizes) < 2 or max(sizes.values()) >= pass_count(count, pass_percent):
        problems.append("A constant answer would pass these tests")
    return problems


def leaks_item(prompt: str, inputs: list[str]) -> bool:
    haystack = flat(prompt)
    return any(len(flat(text)) >= MIN_LEAK_CHARS and flat(text) in haystack for text in inputs)


def score(answers: list[str], expected: list[str]) -> int:
    return sum(1 for given, wanted in zip(answers, expected) if given == wanted)


def rank_entries(rows: list[dict], pass_count_value: int) -> list[dict]:
    """The contract's ranking: passing score, then highest score, shortest prompt, earliest."""
    passing = [row for row in rows if row["score"] >= pass_count_value]
    return sorted(passing, key=lambda row: (-row["score"], row["prompt_len"], row["index"]))


def prize_split(bounty: int, forfeited: int, passing_count: int,
                first_share_bps: int = 7000) -> tuple[int, int]:
    """(first prize, second prize) for a contest with ``passing_count`` passing entries."""
    if passing_count == 0:
        return 0, 0
    pool = bounty + forfeited
    second = pool * (10_000 - first_share_bps) // 10_000 if passing_count > 1 else 0
    return pool - second, second


def _read(path: str) -> str:
    with open(path, "r", encoding="utf-8", newline="") as handle:
        return handle.read()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("salt")
    task = commands.add_parser("task-commitment")
    task.add_argument("--funder", required=True)
    task.add_argument("--contest-id", required=True)
    task.add_argument("--tests-file", required=True)
    task.add_argument("--salt", required=True)
    entry = commands.add_parser("entry-commitment")
    entry.add_argument("--funder", required=True)
    entry.add_argument("--contest-id", required=True)
    entry.add_argument("--entrant", required=True)
    entry.add_argument("--prompt-file", required=True)
    entry.add_argument("--salt", required=True)
    suite = commands.add_parser("check-suite")
    suite.add_argument("--tests-file", required=True)
    suite.add_argument("--labels", required=True)
    suite.add_argument("--items", type=int, required=True)
    suite.add_argument("--pass-percent", type=int, required=True)
    args = parser.parse_args(argv)
    if args.command == "salt":
        print(new_salt())
    elif args.command == "task-commitment":
        print(task_commitment(args.funder, args.contest_id, _read(args.tests_file), args.salt))
    elif args.command == "entry-commitment":
        print(entry_commitment(args.funder, args.contest_id, args.entrant,
                               _read(args.prompt_file), args.salt))
    else:
        problems = check_suite(_read(args.tests_file), args.labels.split(","), args.items,
                               args.pass_percent)
        for problem in problems:
            print("PROBLEM:", problem)
        if not problems:
            print("OK: reveal_tests should accept this suite")
        return 1 if problems else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
