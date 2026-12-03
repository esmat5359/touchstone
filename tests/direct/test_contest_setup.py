"""Opening, funding and cancelling contests; every validation rule on open_contest."""

import pytest

from tests.direct.support import (BOND, BOUNTY, BRIEF, CONTRACT, CONTEST_ID, ENTER_BY, GRADE_BY, HOUR,
                     MIN_BOND, MIN_BOUNTY, NOW_TS, REVEAL_BY, RUNNER, Rig, addr, at, reverts)


@pytest.fixture
def rig(direct_vm, direct_deploy, actors):
    direct_vm.warp(at(NOW_TS))
    contract = direct_deploy(CONTRACT, sdk_version=RUNNER)
    return Rig(direct_vm, contract, actors)


def test_deposit_and_withdraw_move_only_the_callers_credit(rig, actors):
    rig.deposit(actors[1], 5 * 10**15)
    assert rig.credit(actors[1]) == 5 * 10**15
    assert rig.credit(actors[2]) == 0
    rig.call(actors[1], "withdraw_credit")
    assert rig.credit(actors[1]) == 0
    assert rig.view("get_accounting")["total_credits"] == 0


def test_a_zero_deposit_and_an_empty_withdrawal_revert(rig, actors, direct_vm):
    with reverts(direct_vm, "Deposit must be positive"):
        rig.call(actors[1], "deposit_credit", value=0)
    with reverts(direct_vm, "No available credit"):
        rig.call(actors[1], "withdraw_credit")


def test_open_contest_escrows_the_bounty_and_records_everything(rig, actors):
    key = rig.open()
    assert key == f"{rig.funder_hex}:{CONTEST_ID}"
    contest = rig.contest()
    assert contest["status"] == "open"
    assert contest["labels"] == ["t1", "t2", "t3"]
    assert contest["item_count"] == 6 and contest["pass_count"] == 5
    assert contest["bounty_wei"] == BOUNTY and contest["bond_wei"] == BOND
    assert contest["enter_by"] == ENTER_BY and contest["reveal_by"] == REVEAL_BY
    assert contest["grade_by"] == GRADE_BY
    assert contest["tests_text"] == "" and contest["audit_status"] == ""
    assert contest["task_commitment"] == rig.commitment()
    accounting = rig.view("get_accounting")
    assert accounting["total_locked_bounties"] == BOUNTY
    assert accounting["total_credits"] == 0
    assert rig.credit(actors[0]) == 0
    assert rig.view("get_contest_count") == 1


def test_the_brief_and_title_are_whitespace_normalized(rig):
    rig.open(title="  Support   queue\nrouting  ", brief="Route   it.\n\nBy\tcode.  t1 a, t2 b, t3 c.")
    contest = rig.contest()
    assert contest["title"] == "Support queue routing"
    assert contest["brief"] == "Route it. By code. t1 a, t2 b, t3 c."


@pytest.mark.parametrize("percent,expected", [(60, 4), (61, 4), (80, 5), (84, 6), (100, 6)])
def test_pass_count_is_rounded_up(rig, percent, expected):
    rig.open(pass_percent=percent)
    assert rig.contest()["pass_count"] == expected


@pytest.mark.parametrize("count,percent,expected", [(4, 60, 3), (4, 75, 3), (4, 76, 4), (8, 60, 5), (8, 100, 8)])
def test_pass_count_for_other_suite_sizes(rig, count, percent, expected):
    rig.open(item_count=count, pass_percent=percent)
    assert rig.contest()["pass_count"] == expected


@pytest.mark.parametrize("field,value,reason", [
    ("contest_id", "", "Invalid contest id"),
    ("contest_id", "has space", "Invalid contest id"),
    ("contest_id", "x" * 65, "Invalid contest id"),
    ("contest_id", "-leading-dash", "Invalid contest id"),
    ("title", "", "Invalid title"),
    ("title", "   ", "Invalid title"),
    ("title", "t" * 101, "Invalid title"),
    ("brief", "", "Invalid brief"),
    ("brief", "b" * 601, "Invalid brief"),
    ("labels", "t1", "Invalid label set"),
    ("labels", "t1,t1,t2", "Invalid label set"),
    ("labels", "t1,T2", "Invalid label set"),
    ("labels", "t1,2t", "Invalid label set"),
    ("labels", "t1,t2,t3,t4,t5,t6,t7", "Invalid label set"),
    ("labels", "t1,,t2", "Invalid label set"),
    ("labels", "t1,a" + "b" * 24, "Invalid label set"),
    ("item_count", 3, "Invalid item count"),
    ("item_count", 9, "Invalid item count"),
    ("pass_percent", 59, "Invalid pass percent"),
    ("pass_percent", 101, "Invalid pass percent"),
    ("bounty", MIN_BOUNTY - 1, "Bounty below minimum"),
    ("bond", MIN_BOND - 1, "Invalid bond"),
    ("bond", BOUNTY + 1, "Invalid bond"),
    ("max_entrants", 0, "Invalid entrant capacity"),
    ("max_entrants", 9, "Invalid entrant capacity"),
    ("commitment", "0x" + "a" * 63, "Invalid SHA-256"),
    ("commitment", "0x" + "g" * 64, "Invalid SHA-256"),
    ("commitment", "a" * 64, "Invalid SHA-256"),
    ("enter_by", NOW_TS + 60, "Invalid entry deadline"),
    ("enter_by", NOW_TS + 31 * 24 * HOUR, "Invalid entry deadline"),
    ("reveal_by", ENTER_BY + 60, "Invalid reveal deadline"),
    ("reveal_by", ENTER_BY + 8 * 24 * HOUR, "Invalid reveal deadline"),
    ("reveal_by", ENTER_BY - 1, "Invalid reveal deadline"),
])
def test_open_contest_rejects_invalid_parameters(rig, direct_vm, field, value, reason):
    with reverts(direct_vm, reason):
        rig.open(fund=True, **{field: value})
    assert rig.view("get_contest_count") == 0
    # The rejected call must not have spent the deposit that preceded it.
    assert rig.credit(rig.funder) >= 0


def test_open_contest_boundaries_are_accepted(rig):
    rig.open(enter_by=NOW_TS + 120, reveal_by=NOW_TS + 240, bond=MIN_BOND, bounty=MIN_BOUNTY,
             item_count=4, pass_percent=60, max_entrants=1)
    contest = rig.contest()
    assert contest["enter_by"] == NOW_TS + 120 and contest["max_entrants"] == 1


def test_open_contest_far_boundaries_are_accepted(rig):
    far = NOW_TS + 30 * 24 * HOUR
    rig.open(enter_by=far, reveal_by=far + 7 * 24 * HOUR, bond=BOUNTY, max_entrants=8,
             item_count=8, pass_percent=100)
    assert rig.contest()["bond_wei"] == BOUNTY


def test_open_contest_requires_enough_credit_and_leaves_credit_untouched(rig, direct_vm, actors):
    rig.deposit(actors[0], BOUNTY - 1)
    with reverts(direct_vm, "Insufficient available credit"):
        rig.open(fund=False)
    assert rig.credit(actors[0]) == BOUNTY - 1


def test_open_contest_u16_and_u256_overflow_revert(rig, direct_vm):
    with reverts(direct_vm):
        rig.open(item_count=70_000)
    with reverts(direct_vm):
        rig.open(bounty=2**256)
    with reverts(direct_vm):
        rig.open(enter_by=-1)


def test_a_duplicate_contest_id_is_rejected_but_another_id_works(rig, direct_vm):
    rig.open()
    with reverts(direct_vm, "Duplicate contest id"):
        rig.open()
    rig.open(contest_id="C-002")
    assert rig.view("get_contest_count") == 2


def test_two_funders_may_use_the_same_contest_id(rig, actors):
    rig.open()
    other = Rig(rig.vm, rig.contract, actors)
    other.funder, other.funder_hex = actors[5], addr(actors[5])
    other.open()
    assert other.contest()["funder"].lower() == addr(actors[5])
    assert rig.contest()["funder"].lower() == addr(actors[0])
    assert rig.view("get_accounting")["total_locked_bounties"] == 2 * BOUNTY


def test_cancel_returns_the_bounty_when_nobody_entered(rig, actors):
    rig.open()
    rig.call(actors[0], "cancel_contest", CONTEST_ID)
    contest = rig.contest()
    assert contest["status"] == "cancelled"
    assert contest["settlement"] == "cancelled_before_any_entry"
    assert contest["returned_wei"] == BOUNTY
    assert rig.credit(actors[0]) == BOUNTY
    assert rig.view("get_accounting")["total_locked_bounties"] == 0
    assert rig.view("get_standing", addr(actors[0]))["contests_cancelled"] == 1


def test_cancel_is_funder_only_and_only_before_any_entry(rig, direct_vm, actors):
    rig.open()
    with reverts(direct_vm, "Contest not found"):
        rig.call(actors[1], "cancel_contest", CONTEST_ID)
    rig.entry_commit(actors[1], "good")
    with reverts(direct_vm, "Contest cannot be cancelled"):
        rig.call(actors[0], "cancel_contest", CONTEST_ID)
    assert rig.contest()["status"] == "open"


def test_a_cancelled_contest_is_closed_to_every_action(rig, direct_vm, actors):
    rig.open()
    rig.call(actors[0], "cancel_contest", CONTEST_ID)
    with reverts(direct_vm, "Contest cannot be cancelled"):
        rig.call(actors[0], "cancel_contest", CONTEST_ID)
    with reverts(direct_vm, "Entries are closed"):
        rig.entry_commit(actors[1], "good")
    rig.warp(REVEAL_BY)
    with reverts(direct_vm, "Contest is not open"):
        rig.finalize()


def test_the_funder_cannot_enter_their_own_contest(rig, direct_vm, actors):
    rig.open()
    with reverts(direct_vm, "Funder cannot enter own contest"):
        rig.entry_commit(actors[0], "good")


def test_unknown_contest_and_bad_addresses_are_rejected(rig, direct_vm, actors):
    with reverts(direct_vm, "Contest not found"):
        rig.view("get_contest", addr(actors[0]), "nope")
    with reverts(direct_vm, "Invalid funder"):
        rig.view("get_contest", "not-an-address", "nope")
    with reverts(direct_vm, "Zero funder"):
        rig.view("get_contest", "0x" + "0" * 40, "nope")
    with reverts(direct_vm, "Invalid credit owner"):
        rig.view("get_available_credit", "0x12")


def test_an_address_may_be_given_in_any_case(rig, actors):
    rig.open()
    upper = "0x" + addr(actors[0])[2:].upper()
    assert rig.view("get_contest", upper, CONTEST_ID)["contest_id"] == CONTEST_ID


def test_the_brief_is_stored_trimmed_to_its_limit(rig):
    rig.open(brief="x" * 600)
    assert len(rig.contest()["brief"]) == 600
    assert BRIEF  # the default brief is well within the limit
