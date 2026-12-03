"""Sealed entries, prompt reveals and the funder's hidden test-suite reveal."""

import pytest

from scripts import touchstone_tools as tools
from tests.direct.support import (BOND, BOUNTY, CONTRACT, CONTEST_ID, ENTER_BY, ITEMS, NOW_TS,
                                  PROMPTS, REVEAL_BY, RUNNER, TESTS_TEXT, Rig, addr, at,
                                  reverts)


@pytest.fixture
def rig(direct_vm, direct_deploy, actors):
    direct_vm.warp(at(NOW_TS))
    contract = direct_deploy(CONTRACT, sdk_version=RUNNER)
    rig = Rig(direct_vm, contract, actors)
    rig.open()
    return rig


# ----------------------------------------------------------------- commit_entry


def test_commit_locks_the_bond_and_records_a_sealed_entry(rig, actors):
    assert rig.entry_commit(actors[1], "good") == 0
    assert rig.entry_commit(actors[2], "short") == 1
    entry = rig.entry(actors[1])
    assert entry["status"] == "committed" and entry["prompt"] == ""
    assert entry["bond_wei"] == BOND and entry["index"] == 0
    assert entry["commitment"] == tools.entry_commitment(
        rig.funder_hex, CONTEST_ID, addr(actors[1]), PROMPTS["good"], rig.entry_salt(actors[1]))
    assert rig.contest()["entry_count"] == 2
    accounting = rig.view("get_accounting")
    assert accounting["total_locked_bonds"] == 2 * BOND
    assert rig.credit(actors[1]) == 0
    assert rig.view("get_entrants", rig.funder_hex, CONTEST_ID)["entrants"] == [
        addr(actors[1]), addr(actors[2])] or [
        e.lower() for e in rig.view("get_entrants", rig.funder_hex, CONTEST_ID)["entrants"]
    ] == [addr(actors[1]), addr(actors[2])]


def test_commit_needs_credit_covering_the_bond(rig, direct_vm, actors):
    rig.deposit(actors[1], BOND - 1)
    with reverts(direct_vm, "Insufficient available credit"):
        rig.entry_commit(actors[1], "good", fund=False)
    assert rig.credit(actors[1]) == BOND - 1
    assert rig.contest()["entry_count"] == 0


def test_commit_extra_credit_stays_available(rig, actors):
    rig.deposit(actors[1], BOND * 3)
    rig.entry_commit(actors[1], "good", fund=False)
    assert rig.credit(actors[1]) == BOND * 2


def test_an_entrant_cannot_commit_twice(rig, direct_vm, actors):
    rig.entry_commit(actors[1], "good")
    with reverts(direct_vm, "Entrant already committed"):
        rig.entry_commit(actors[1], "short")
    assert rig.contest()["entry_count"] == 1


def test_commit_closes_at_the_entry_deadline(rig, direct_vm, actors):
    rig.warp(ENTER_BY - 1)
    rig.entry_commit(actors[1], "good")
    rig.warp(ENTER_BY)
    with reverts(direct_vm, "Entries are closed"):
        rig.entry_commit(actors[2], "short")


def test_the_contest_fills_up(rig, direct_vm, actors):
    rig.vm.warp(at(NOW_TS))
    other = Rig(rig.vm, rig.contract, actors)
    other.contest_id = "C-SMALL"
    other.open(contest_id="C-SMALL", max_entrants=2)
    other.entry_commit(actors[1], "good")
    other.entry_commit(actors[2], "short")
    with reverts(direct_vm, "Contest is full"):
        other.entry_commit(actors[3], "medium")


def test_eight_entrants_fill_a_maximum_contest(rig, actors):
    for index in range(1, 9):
        rig.entry_commit(actors[index], f"entry prompt number {index}")
    assert rig.contest()["entry_count"] == 8
    assert len(rig.view("get_entrants", rig.funder_hex, CONTEST_ID)["entrants"]) == 8


@pytest.mark.parametrize("bad", ["", "0x" + "a" * 63, "0x" + "A" * 64 + "0", "z" * 66])
def test_commit_rejects_a_malformed_commitment(rig, direct_vm, actors, bad):
    rig.deposit(actors[1], BOND)
    with reverts(direct_vm, "Invalid SHA-256"):
        rig.call(actors[1], "commit_entry", rig.funder_hex, CONTEST_ID, bad)


def test_a_commitment_in_uppercase_hex_is_normalized(rig, direct_vm, actors):
    commitment = tools.entry_commitment(rig.funder_hex, CONTEST_ID, addr(actors[1]),
                                        PROMPTS["good"], rig.entry_salt(actors[1]))
    rig.deposit(actors[1], BOND)
    rig.call(actors[1], "commit_entry", rig.funder_hex, CONTEST_ID, "0x" + commitment[2:].upper())
    assert rig.entry(actors[1])["commitment"] == commitment


# ---------------------------------------------------------------- withdraw_entry


def test_withdraw_refunds_the_bond_but_keeps_the_slot(rig, direct_vm, actors):
    rig.entry_commit(actors[1], "good")
    rig.call(actors[1], "withdraw_entry", rig.funder_hex, CONTEST_ID)
    entry = rig.entry(actors[1])
    assert entry["status"] == "withdrawn" and entry["bond_wei"] == 0
    assert rig.credit(actors[1]) == BOND
    assert rig.contest()["entry_count"] == 1
    assert rig.view("get_accounting")["total_locked_bonds"] == 0
    with reverts(direct_vm, "No sealed entry to withdraw"):
        rig.call(actors[1], "withdraw_entry", rig.funder_hex, CONTEST_ID)
    with reverts(direct_vm, "Entrant already committed"):
        rig.entry_commit(actors[1], "good", fund=False)
    assert rig.view("get_standing", addr(actors[1]))["entries_withdrawn"] == 1


def test_withdraw_needs_an_entry_and_an_open_window(rig, direct_vm, actors):
    with reverts(direct_vm, "No sealed entry to withdraw"):
        rig.call(actors[1], "withdraw_entry", rig.funder_hex, CONTEST_ID)
    rig.entry_commit(actors[1], "good")
    rig.warp(ENTER_BY)
    with reverts(direct_vm, "Entries are closed"):
        rig.call(actors[1], "withdraw_entry", rig.funder_hex, CONTEST_ID)
    assert rig.entry(actors[1])["status"] == "committed"


# ----------------------------------------------------------------- reveal_entry


def test_reveal_opens_the_prompt_after_the_entry_window(rig, actors):
    rig.entry_commit(actors[1], "good")
    rig.warp(ENTER_BY)
    rig.entry_reveal(actors[1])
    entry = rig.entry(actors[1])
    assert entry["status"] == "revealed"
    assert entry["prompt"] == PROMPTS["good"] and entry["prompt_len"] == len(PROMPTS["good"])
    assert entry["revealed_at"] == ENTER_BY
    assert rig.view("get_standing", addr(actors[1]))["entries_revealed"] == 1


def test_reveal_is_closed_before_the_entry_window_ends_and_after_the_reveal_deadline(
        rig, direct_vm, actors):
    rig.entry_commit(actors[1], "good")
    with reverts(direct_vm, "Reveal window is not open"):
        rig.entry_reveal(actors[1])
    rig.warp(REVEAL_BY)
    with reverts(direct_vm, "Reveal window is not open"):
        rig.entry_reveal(actors[1])
    rig.warp(REVEAL_BY - 1)
    rig.entry_reveal(actors[1])


def test_reveal_must_match_the_commitment(rig, direct_vm, actors):
    rig.entry_commit(actors[1], "good")
    rig.warp(ENTER_BY)
    with reverts(direct_vm, "does not match the sealed commitment"):
        rig.entry_reveal(actors[1], prompt=PROMPTS["good"] + " ")
    with reverts(direct_vm, "does not match the sealed commitment"):
        rig.entry_reveal(actors[1], salt="a-different-salt-0123456789")
    assert rig.entry(actors[1])["status"] == "committed"
    rig.entry_reveal(actors[1])


def test_another_entrant_cannot_reveal_for_you(rig, direct_vm, actors):
    rig.entry_commit(actors[1], "good")
    rig.warp(ENTER_BY)
    with reverts(direct_vm, "No sealed entry to reveal"):
        rig.call(actors[2], "reveal_entry", rig.funder_hex, CONTEST_ID, PROMPTS["good"],
                 rig.entry_salt(actors[1]))


def test_a_commitment_is_bound_to_the_entrant(rig, direct_vm, actors):
    """Two entrants sealing the same prompt and salt still get different commitments."""
    salt = "shared-salt-0123456789abcdef"
    rig.salts[actors[1]] = salt
    rig.salts[actors[2]] = salt
    rig.entry_commit(actors[1], "good")
    rig.entry_commit(actors[2], "good")
    assert rig.entry(actors[1])["commitment"] != rig.entry(actors[2])["commitment"]
    rig.warp(ENTER_BY)
    # Replaying entrant 1's reveal data from entrant 2's account cannot reveal entrant 1's entry.
    rig.entry_reveal(actors[2])
    assert rig.entry(actors[1])["status"] == "committed"


def test_a_commitment_is_bound_to_the_contest(rig, direct_vm, actors):
    commitment = tools.entry_commitment(rig.funder_hex, "C-OTHER", addr(actors[1]),
                                        PROMPTS["good"], rig.entry_salt(actors[1]))
    assert commitment != tools.entry_commitment(rig.funder_hex, CONTEST_ID, addr(actors[1]),
                                                PROMPTS["good"], rig.entry_salt(actors[1]))


def test_reveal_twice_is_rejected(rig, direct_vm, actors):
    rig.entry_commit(actors[1], "good")
    rig.warp(ENTER_BY)
    rig.entry_reveal(actors[1])
    with reverts(direct_vm, "No sealed entry to reveal"):
        rig.entry_reveal(actors[1])


@pytest.mark.parametrize("bad_prompt", [
    "", "   \n\t ", "x" * 1201, "has a \x00 null", "bell \x07 char", "esc \x1b[31m", "c1 \x85 control",
    "separator \u2028 inside", "paragraph \u2029 inside",
])
def test_reveal_rejects_prompts_the_contract_will_not_run(rig, direct_vm, actors, bad_prompt):
    # Commit to the bad prompt honestly: the rejection must come from validation, not the hash.
    rig.entry_commit(actors[1], bad_prompt)
    rig.warp(ENTER_BY)
    with reverts(direct_vm, "Invalid prompt"):
        rig.entry_reveal(actors[1])
    assert rig.entry(actors[1])["status"] == "committed"


@pytest.mark.parametrize("good_prompt", [
    "x" * 1200,
    "line one\nline two\r\nline three\twith a tab",
    "کدهای صف: t1 = صورت‌حساب، t2 = فنی، t3 = فروش",
    "emoji ok \U0001F600 and quotes \" ' and braces {} []",
])
def test_reveal_accepts_the_prompts_it_should(rig, actors, good_prompt):
    rig.entry_commit(actors[1], good_prompt)
    rig.warp(ENTER_BY)
    rig.entry_reveal(actors[1])
    assert rig.entry(actors[1])["prompt"] == good_prompt
    assert rig.entry(actors[1])["prompt_len"] == len(good_prompt)


@pytest.mark.parametrize("bad_salt", ["", "short", "x" * 65, "has space in it 0123456789", "semi;colon-0123456789"])
def test_reveal_rejects_malformed_salts(rig, direct_vm, actors, bad_salt):
    rig.entry_commit(actors[1], "good")
    rig.warp(ENTER_BY)
    with reverts(direct_vm, "Invalid salt"):
        rig.entry_reveal(actors[1], salt=bad_salt)


# ------------------------------------------------------------------ reveal_tests


def test_funder_reveals_the_suite_after_the_entry_window(rig, actors):
    rig.warp(ENTER_BY)
    rig.reveal_tests()
    contest = rig.contest()
    assert contest["tests_text"] == TESTS_TEXT
    assert contest["tests_revealed_at"] == ENTER_BY
    assert contest["audit_status"] == "pending"
    assert rig.view("get_standing", rig.funder_hex)["contests_revealed"] == 1


def test_the_suite_cannot_be_revealed_while_entries_are_open(rig, direct_vm):
    rig.warp(ENTER_BY - 1)
    with reverts(direct_vm, "Test reveal window is not open"):
        rig.reveal_tests()
    assert rig.contest()["tests_text"] == ""


def test_the_suite_reveal_closes_at_the_reveal_deadline(rig, direct_vm):
    rig.warp(REVEAL_BY)
    with reverts(direct_vm, "Test reveal window is not open"):
        rig.reveal_tests()
    rig.warp(REVEAL_BY - 1)
    rig.reveal_tests()


def test_only_the_funder_can_reveal_the_suite(rig, direct_vm, actors):
    rig.warp(ENTER_BY)
    with reverts(direct_vm, "Contest not found"):
        rig.call(actors[1], "reveal_tests", CONTEST_ID, TESTS_TEXT, rig.task_salt)


def test_the_suite_cannot_be_revealed_twice(rig, direct_vm):
    rig.warp(ENTER_BY)
    rig.reveal_tests()
    with reverts(direct_vm, "Tests already revealed"):
        rig.reveal_tests()


def test_the_suite_must_match_its_commitment(rig, direct_vm):
    rig.warp(ENTER_BY)
    changed = TESTS_TEXT.replace("t1|I was charged", "t2|I was charged")
    with reverts(direct_vm, "does not match the task commitment"):
        rig.reveal_tests(text=changed)
    with reverts(direct_vm, "does not match the task commitment"):
        rig.reveal_tests(salt="another-task-salt-0123456789")
    with reverts(direct_vm, "does not match the task commitment"):
        rig.reveal_tests(text=TESTS_TEXT + "\n")
    assert rig.contest()["tests_text"] == ""


def _open_with_suite(rig, text, contest_id="C-X", **over):
    rig.open(contest_id=contest_id, commitment=rig.commitment(tests_text=text,
                                                              contest_id=contest_id), **over)
    rig.warp(ENTER_BY)


def test_a_suite_with_trailing_newlines_and_crlf_lines_is_accepted(rig):
    text = TESTS_TEXT.replace("\n", "\r\n") + "\r\n\r\n"
    _open_with_suite(rig, text)
    rig.reveal_tests(text=text, contest_id="C-X")
    assert rig.view("get_contest", rig.funder_hex, "C-X")["tests_revealed_at"] == ENTER_BY


def _bad_suites():
    base = [list(item) for item in ITEMS]
    unknown_label = [list(i) for i in base]
    unknown_label[0][0] = "t9"
    empty_item = [list(i) for i in base]
    empty_item[0][1] = ""
    long_item = [list(i) for i in base]
    long_item[0][1] = "x" * 301
    control = [list(i) for i in base]
    control[0][1] = "has a \x07 bell inside it"
    invisible = [list(i) for i in base]
    invisible[0][1] = "zero\u200bwidth space hidden inside"
    duplicate = [list(i) for i in base]
    duplicate[3][1] = duplicate[0][1].upper()
    too_few = base[:5]
    too_many = base + [["t1", "An extra seventh test item that should not be here."]]
    carriage = [list(i) for i in base]
    carriage[0][1] = "line one\rline two posing as another item"
    separator = [list(i) for i in base]
    separator[0][1] = "line one\u2028line two posing as another item"
    return {
        "carriage return inside an item": (carriage, "Invalid test item"),
        "unicode line separator": (separator, "Invalid test item"),
        "unknown label": (unknown_label, "unknown label"),
        "empty item": (empty_item, "Invalid test item"),
        "overlong item": (long_item, "Invalid test item"),
        "control character": (control, "Invalid test item"),
        "invisible character": (invisible, "Invalid test item"),
        "duplicate item": (duplicate, "Duplicate test item"),
        "too few items": (too_few, "item count does not match"),
        "too many items": (too_many, "item count does not match"),
    }


@pytest.mark.parametrize("name", list(_bad_suites()))
def test_a_malformed_suite_is_rejected_at_reveal(rig, direct_vm, name):
    rows, reason = _bad_suites()[name]
    text = tools.build_tests_text([tuple(row) for row in rows])
    _open_with_suite(rig, text)
    with reverts(direct_vm, reason):
        rig.reveal_tests(text=text, contest_id="C-X")
    assert rig.view("get_contest", rig.funder_hex, "C-X")["tests_text"] == ""


def test_a_line_without_a_separator_is_rejected(rig, direct_vm):
    text = TESTS_TEXT.replace("t3|We want", "We want")
    _open_with_suite(rig, text)
    with reverts(direct_vm, "unknown label"):
        rig.reveal_tests(text=text, contest_id="C-X")


def test_an_oversized_suite_is_rejected_before_hashing(rig, direct_vm):
    rig.warp(ENTER_BY)
    with reverts(direct_vm, "Test suite is too large"):
        rig.reveal_tests(text="x" * 3501)


@pytest.mark.parametrize("labels", [
    ["t1"] * 6,                                   # constant: one label only
    ["t1", "t1", "t1", "t1", "t1", "t2"],         # 5 of one label: a constant answer passes
    ["t1", "t1", "t1", "t1", "t1", "t3"],
])
def test_a_suite_where_a_constant_answer_passes_is_rejected(rig, direct_vm, labels):
    items = [(label, text) for label, (_old, text) in zip(labels, ITEMS)]
    text = tools.build_tests_text(items)
    _open_with_suite(rig, text)
    with reverts(direct_vm, "constant answer would pass"):
        rig.reveal_tests(text=text, contest_id="C-X")


def test_a_suite_whose_biggest_class_is_just_under_the_pass_score_is_accepted(rig):
    labels = ["t1", "t1", "t1", "t1", "t2", "t3"]  # largest class 4 < pass_count 5
    items = [(label, text) for label, (_old, text) in zip(labels, ITEMS)]
    text = tools.build_tests_text(items)
    _open_with_suite(rig, text)
    rig.reveal_tests(text=text, contest_id="C-X")


def test_the_degenerate_check_follows_the_pass_percent(rig, direct_vm):
    labels = ["t1", "t1", "t1", "t2", "t2", "t3"]  # largest class 3
    items = [(label, text) for label, (_old, text) in zip(labels, ITEMS)]
    text = tools.build_tests_text(items)
    # 4 items at 60% -> pass_count 3, and a 3/1 split lets a constant answer pass.
    four = tools.build_tests_text([("t1", ITEMS[0][1]), ("t1", ITEMS[1][1]),
                                   ("t1", ITEMS[2][1]), ("t2", ITEMS[3][1])])
    rig.open(contest_id="C-LOW", pass_percent=60,  # pass_count 4: a 3-class cannot pass
             commitment=rig.commitment(tests_text=text, contest_id="C-LOW"))
    rig.open(contest_id="C-FOUR", item_count=4, pass_percent=60,
             commitment=rig.commitment(tests_text=four, contest_id="C-FOUR"))
    rig.warp(ENTER_BY)
    rig.reveal_tests(text=text, contest_id="C-LOW")
    with reverts(direct_vm, "constant answer would pass"):
        rig.reveal_tests(text=four, contest_id="C-FOUR")


def test_the_client_check_agrees_with_the_contract(rig, direct_vm):
    for rows, reason in _bad_suites().values():
        text = tools.build_tests_text([tuple(row) for row in rows])
        assert tools.check_suite(text, ["t1", "t2", "t3"], 6, 80), reason
    assert tools.check_suite(TESTS_TEXT, ["t1", "t2", "t3"], 6, 80) == []
    constant = tools.build_tests_text([("t1", text) for _label, text in ITEMS])
    assert tools.check_suite(constant, ["t1", "t2", "t3"], 6, 80) == [
        "A constant answer would pass these tests"]
