"""Finalization: every settlement path, ranking, arithmetic and ledger conservation."""

import pytest

from scripts import touchstone_tools as tools
from tests.direct.support import (BOND, BOUNTY, CONTRACT, CONTEST_ID, ENTER_BY, EXPECTED, GRADE_BY,
                                  ITEM_COUNT, NOW_TS, PROMPTS, REVEAL_BY, RUNNER, Rig, addr, at,
                                  mock_audit, mock_entry, mock_everything_good, reply, reverts,
                                  wrong_at)

ALPHA, BRAVO, CHARLIE, DELTA, ECHO, FOXTROT = 1, 2, 3, 4, 5, 6


@pytest.fixture
def rig(direct_vm, direct_deploy, actors):
    direct_vm.warp(at(NOW_TS))
    contract = direct_deploy(CONTRACT, sdk_version=RUNNER)
    return Rig(direct_vm, contract, actors)


def stage(rig, actors, entries, unrevealed=(), reveal=True, **open_over):
    """Open, commit ``entries`` + ``unrevealed``, reveal tests and the entries, close reveals."""
    rig.open(**open_over)
    for index, key in list(entries) + list(unrevealed):
        rig.entry_commit(actors[index], key)
    rig.warp(ENTER_BY)
    if reveal:
        rig.reveal_tests()
    for index, _key in entries:
        rig.entry_reveal(actors[index])
    rig.warp(REVEAL_BY)
    mock_everything_good(rig.vm)


def audit_and_grade(rig, actors, indexes):
    rig.audit()
    for index in indexes:
        rig.grade(actors[index])


def credits(rig, actors, indexes):
    return {index: rig.credit(actors[index]) for index in indexes}


def custom(rig, who, marker, answers, text=None):
    """Commit a one-off prompt (marker + padding) that the model mock answers as ``answers``."""
    prompt = text or marker
    rig.vm.mock_llm(r"(?s)You are the execution engine.*" + marker, reply(answers))
    return prompt


# ------------------------------------------------------------ awarded: ranking


def test_the_shortest_of_two_perfect_prompts_wins_and_the_other_is_runner_up(rig, actors):
    stage(rig, actors, [(ALPHA, "good"), (BRAVO, "short")])
    audit_and_grade(rig, actors, [ALPHA, BRAVO])
    assert [row["entrant"].lower() for row in rig.bundle()["ranking"]] == [
        addr(actors[BRAVO]), addr(actors[ALPHA])]
    rig.finalize()
    contest = rig.contest()
    first, second = tools.prize_split(BOUNTY, 0, 2)
    assert contest["status"] == "finalized" and contest["settlement"] == "awarded_to_best_passing_prompts"
    assert contest["first"] == addr(actors[BRAVO]) and contest["second"] == addr(actors[ALPHA])
    assert contest["first_prize_wei"] == first == 2_800_000_000_000_000
    assert contest["second_prize_wei"] == second == 1_200_000_000_000_000
    assert rig.credit(actors[BRAVO]) == BOND + first
    assert rig.credit(actors[ALPHA]) == BOND + second
    assert rig.credit(actors[0]) == 0
    assert rig.entry(actors[BRAVO])["outcome"] == "won_bond_refunded"
    assert rig.entry(actors[BRAVO])["rank"] == 1 and rig.entry(actors[BRAVO])["prize_wei"] == first
    assert rig.entry(actors[ALPHA])["outcome"] == "runner_up_bond_refunded"
    assert rig.entry(actors[ALPHA])["rank"] == 2


def test_a_higher_score_beats_a_shorter_prompt(rig, actors):
    stage(rig, actors, [(ALPHA, "good"), (BRAVO, "short")])
    rig.audit()
    rig.vm.clear_mocks()
    mock_entry(rig.vm, "good", EXPECTED)
    mock_entry(rig.vm, "short", wrong_at(0))  # 5/6: still passes, but scores lower
    rig.grade(actors[ALPHA])
    rig.grade(actors[BRAVO])
    rig.finalize()
    assert rig.contest()["first"] == addr(actors[ALPHA])
    assert rig.contest()["second"] == addr(actors[BRAVO])


def test_equal_score_and_length_fall_back_to_the_earlier_sealed_entry(rig, actors):
    prompts = {}
    for index, marker in ((ALPHA, "MARKER-EQ1"), (BRAVO, "MARKER-EQ2")):
        prompts[index] = custom(rig, actors[index], marker, EXPECTED)
    rig.open()
    rig.entry_commit(actors[BRAVO], prompts[BRAVO])  # sealed first: index 0
    rig.entry_commit(actors[ALPHA], prompts[ALPHA])  # sealed second: index 1
    assert len(prompts[ALPHA]) == len(prompts[BRAVO])
    rig.warp(ENTER_BY)
    rig.reveal_tests()
    rig.entry_reveal(actors[ALPHA])
    rig.entry_reveal(actors[BRAVO])
    rig.warp(REVEAL_BY)
    mock_audit(rig.vm)
    rig.audit()
    rig.grade(actors[ALPHA])
    rig.grade(actors[BRAVO])
    ranking = rig.view("get_ranking", rig.funder_hex, CONTEST_ID)["entries"]
    assert [row["index"] for row in ranking] == [0, 1]
    rig.finalize()
    assert rig.contest()["first"] == addr(actors[BRAVO])


def test_a_single_passing_prompt_takes_the_whole_pool(rig, actors):
    stage(rig, actors, [(ALPHA, "good"), (BRAVO, "constant"), (CHARLIE, "hijack")])
    audit_and_grade(rig, actors, [ALPHA, BRAVO, CHARLIE])
    rig.finalize()
    contest = rig.contest()
    assert contest["first"] == addr(actors[ALPHA]) and contest["second"] == ""
    assert contest["first_prize_wei"] == BOUNTY and contest["second_prize_wei"] == 0
    assert rig.credit(actors[ALPHA]) == BOND + BOUNTY
    assert rig.credit(actors[BRAVO]) == BOND  # refunded, no prize
    assert rig.credit(actors[CHARLIE]) == BOND
    assert rig.entry(actors[BRAVO])["outcome"] == "below_pass_score_bond_refunded"
    assert rig.entry(actors[BRAVO])["score"] == 2 and rig.entry(actors[BRAVO])["rank"] == 0


def test_a_third_passing_prompt_gets_only_its_bond_back(rig, actors):
    stage(rig, actors, [(ALPHA, "good"), (BRAVO, "short"), (CHARLIE, "medium")])
    audit_and_grade(rig, actors, [ALPHA, BRAVO, CHARLIE])
    rig.finalize()
    ranked = [rig.contest()["first"], rig.contest()["second"]]
    assert ranked == [addr(actors[BRAVO]), addr(actors[CHARLIE])]  # 56 < 79 < 188 characters
    assert rig.credit(actors[ALPHA]) == BOND
    assert rig.entry(actors[ALPHA])["outcome"] == "passed_not_placed_bond_refunded"
    standing = rig.view("get_standing", addr(actors[ALPHA]))
    assert standing["entries_passed"] == 1 and standing["entries_won"] == 0


def test_a_missed_reveal_forfeits_the_bond_to_the_prize_pool(rig, actors):
    stage(rig, actors, [(ALPHA, "good"), (BRAVO, "short")], unrevealed=[(ECHO, "other")])
    audit_and_grade(rig, actors, [ALPHA, BRAVO])
    rig.finalize()
    first, second = tools.prize_split(BOUNTY, BOND, 2)
    assert rig.contest()["forfeited_wei"] == BOND
    assert rig.credit(actors[BRAVO]) == BOND + first
    assert rig.credit(actors[ALPHA]) == BOND + second
    assert rig.credit(actors[ECHO]) == 0
    assert rig.entry(actors[ECHO])["outcome"] == "unrevealed_bond_forfeited"
    assert rig.entry(actors[ECHO])["bond_wei"] == 0
    standing = rig.view("get_standing", addr(actors[ECHO]))
    assert standing["entries_unrevealed"] == 1 and standing["bonds_forfeited_wei"] == BOND
    # The funder gains nothing from other people's missed reveals.
    assert rig.credit(actors[0]) == 0


def test_a_prompt_that_quotes_the_hidden_suite_loses_its_bond_to_the_pool(rig, actors):
    stage(rig, actors, [(ALPHA, "good"), (FOXTROT, "leaky")])
    rig.audit()
    rig.grade(actors[ALPHA])
    rig.grade(actors[FOXTROT])
    rig.finalize()
    assert rig.entry(actors[FOXTROT])["outcome"] == "disqualified_bond_forfeited"
    assert rig.credit(actors[FOXTROT]) == 0
    assert rig.credit(actors[ALPHA]) == BOND + BOUNTY + BOND
    assert rig.contest()["forfeited_wei"] == BOND


def test_a_withdrawn_entry_is_neither_forfeited_nor_counted(rig, actors):
    rig.open()
    rig.entry_commit(actors[ALPHA], "good")
    rig.entry_commit(actors[BRAVO], "short")
    rig.call(actors[BRAVO], "withdraw_entry", rig.funder_hex, CONTEST_ID)
    rig.warp(ENTER_BY)
    rig.reveal_tests()
    rig.entry_reveal(actors[ALPHA])
    rig.warp(REVEAL_BY)
    mock_everything_good(rig.vm)
    audit_and_grade(rig, actors, [ALPHA])
    rig.finalize()
    assert rig.credit(actors[BRAVO]) == BOND  # refunded at withdrawal, once
    assert rig.contest()["forfeited_wei"] == 0
    assert rig.entry(actors[BRAVO])["outcome"] == "withdrawn_bond_refunded"


# ------------------------------------------------------- no passing prompt


def test_when_no_prompt_passes_the_funder_gets_the_bounty_and_forfeits_back(rig, actors):
    stage(rig, actors, [(BRAVO, "constant"), (CHARLIE, "hijack")], unrevealed=[(ECHO, "other")])
    audit_and_grade(rig, actors, [BRAVO, CHARLIE])
    rig.finalize()
    contest = rig.contest()
    assert contest["settlement"] == "no_prompt_passed_funds_returned"
    assert contest["returned_wei"] == BOUNTY + BOND and contest["first"] == ""
    assert rig.credit(actors[0]) == BOUNTY + BOND
    assert rig.credit(actors[BRAVO]) == BOND and rig.credit(actors[CHARLIE]) == BOND
    standing = rig.view("get_standing", rig.funder_hex)
    assert standing["contests_unawarded"] == 1 and standing["contests_awarded"] == 0


def test_a_contest_nobody_entered_returns_everything_to_the_funder_after_the_deadline(rig, actors):
    rig.open()
    rig.warp(ENTER_BY)
    rig.reveal_tests()
    rig.warp(REVEAL_BY)
    mock_audit(rig.vm)
    rig.audit()
    assert rig.contest()["audit_status"] == "sound"
    rig.finalize()
    assert rig.contest()["settlement"] == "no_prompt_passed_funds_returned"
    assert rig.credit(actors[0]) == BOUNTY


# ---------------------------------------------------------------- defaulted


def test_a_funder_who_never_reveals_compensates_the_revealed_entrants(rig, actors):
    stage(rig, actors, [(ALPHA, "good"), (BRAVO, "short")], unrevealed=[(ECHO, "other")],
          reveal=False)
    rig.finalize()
    penalty = BOUNTY * 2000 // 10_000
    pool = penalty + BOND
    share = pool // 2
    contest = rig.contest()
    assert contest["settlement"] == "funder_never_revealed_tests"
    assert contest["compensation_wei"] == share * 2 and contest["forfeited_wei"] == BOND
    assert rig.credit(actors[ALPHA]) == BOND + share
    assert rig.credit(actors[BRAVO]) == BOND + share
    assert rig.credit(actors[ECHO]) == 0
    assert rig.credit(actors[0]) == BOUNTY - penalty + (pool - 2 * share)
    assert contest["returned_wei"] == rig.credit(actors[0])
    standing = rig.view("get_standing", rig.funder_hex)
    assert standing["contests_defaulted"] == 1 and standing["bounty_paid_wei"] == penalty
    assert rig.view("get_standing", addr(actors[ALPHA]))["compensation_wei"] == share
    assert rig.entry(actors[ALPHA])["outcome"] == "compensated_bond_refunded"


def test_compensation_dust_goes_back_to_the_funder_not_into_the_void(rig, actors):
    odd_bounty = 4 * 10**15 + 1
    stage(rig, actors, [(ALPHA, "good"), (BRAVO, "short"), (CHARLIE, "medium")], reveal=False,
          bounty=odd_bounty)
    rig.finalize()
    penalty = odd_bounty * 2000 // 10_000
    share = penalty // 3
    dust = penalty - share * 3
    assert dust > 0
    assert rig.credit(actors[0]) == odd_bounty - penalty + dust
    total = sum(rig.credit(actors[i]) for i in (0, ALPHA, BRAVO, CHARLIE))
    assert total == odd_bounty + 3 * BOND


def test_a_defaulted_contest_with_no_revealed_entrant_returns_everything(rig, actors):
    stage(rig, actors, [], unrevealed=[(ALPHA, "good")], reveal=False)
    rig.finalize()
    assert rig.credit(actors[0]) == BOUNTY + BOND
    assert rig.credit(actors[ALPHA]) == 0
    assert rig.contest()["compensation_wei"] == 0


def test_a_defaulted_contest_with_no_entrants_at_all_returns_the_bounty(rig, actors):
    rig.open()
    rig.warp(REVEAL_BY)
    rig.finalize()
    assert rig.contest()["settlement"] == "funder_never_revealed_tests"
    assert rig.credit(actors[0]) == BOUNTY


# ------------------------------------------------------------------- unsound


def test_an_unsound_suite_compensates_revealed_entrants_without_grading_anyone(rig, actors):
    stage(rig, actors, [(ALPHA, "good"), (BRAVO, "short")])
    rotated = {"t1": "t2", "t2": "t3", "t3": "t1"}
    rig.vm.clear_mocks()
    mock_audit(rig.vm, [rotated[label] for label in EXPECTED])
    rig.audit()
    assert rig.contest()["audit_status"] == "failed"
    rig.finalize()  # immediately: no need to wait for the grading deadline
    penalty = BOUNTY * 2000 // 10_000
    share = penalty // 2
    contest = rig.contest()
    assert contest["settlement"] == "audit_failed_suite_unsound"
    assert rig.credit(actors[ALPHA]) == BOND + share == rig.credit(actors[BRAVO])
    assert rig.credit(actors[0]) == BOUNTY - penalty
    assert rig.view("get_standing", rig.funder_hex)["contests_unsound"] == 1
    assert rig.entry(actors[ALPHA])["status"] == "revealed"


# ---------------------------------------------------------------- unverified


def test_an_audit_nobody_ran_is_unverified_only_after_the_grading_deadline(rig, actors):
    stage(rig, actors, [(ALPHA, "good")], unrevealed=[(ECHO, "other")])
    with reverts(rig.vm, "Audit is still pending"):
        rig.finalize()
    rig.warp(GRADE_BY - 1)
    with reverts(rig.vm, "Audit is still pending"):
        rig.finalize()
    rig.warp(GRADE_BY)
    rig.finalize()
    contest = rig.contest()
    assert contest["settlement"] == "audit_never_completed_funds_returned"
    assert rig.credit(actors[0]) == BOUNTY + BOND  # bounty plus the forfeited bond
    assert rig.credit(actors[ALPHA]) == BOND
    assert rig.entry(actors[ALPHA])["outcome"] == "ungraded_bond_refunded"
    assert rig.view("get_standing", rig.funder_hex)["contests_unverified"] == 1


def test_a_suite_the_audit_could_never_read_is_treated_as_unsound(rig, actors):
    """Eight failed audit attempts: a funder cannot escape the audit with audit-breaking items."""
    stage(rig, actors, [(ALPHA, "good"), (BRAVO, "short")], unrevealed=[(ECHO, "other")])
    rig.vm.clear_mocks()  # the model's reading never arrives: every audit attempt fails
    now = REVEAL_BY
    for delay in (60, 120, 240, 480, 960, 1920, 3600, 3600):
        rig.warp(now)
        rig.audit()
        now += delay
    rig.warp(now)
    assert rig.contest()["audit_calls"] == 8 and rig.contest()["audit_status"] == "pending"
    with reverts(rig.vm, "Audit budget exhausted"):
        rig.audit()
    rig.finalize()  # no need to wait for the grading deadline
    penalty = BOUNTY * 2000 // 10_000
    share = (penalty + BOND) // 2
    contest = rig.contest()
    assert contest["settlement"] == "suite_could_not_be_audited"
    assert contest["compensation_wei"] == share * 2
    assert rig.credit(actors[ALPHA]) == BOND + share == rig.credit(actors[BRAVO])
    assert rig.credit(actors[ECHO]) == 0
    assert rig.credit(actors[0]) == BOUNTY - penalty + (penalty + BOND - 2 * share)
    assert rig.view("get_standing", rig.funder_hex)["contests_unsound"] == 1


def test_an_audit_with_attempts_left_is_not_finalized_early(rig, actors):
    stage(rig, actors, [(ALPHA, "good")])
    rig.vm.clear_mocks()
    rig.audit()  # one failed attempt, seven left
    with reverts(rig.vm, "Audit is still pending"):
        rig.finalize()


# ----------------------------------------------------------- finalize gating


def test_finalize_needs_the_reveal_window_to_close(rig, actors):
    stage(rig, actors, [(ALPHA, "good")])
    rig.warp(REVEAL_BY - 1)
    with reverts(rig.vm, "Reveal window has not closed"):
        rig.finalize()


def test_finalize_waits_for_ungraded_entries_until_the_deadline(rig, actors):
    stage(rig, actors, [(ALPHA, "good"), (BRAVO, "short")])
    rig.audit()
    rig.grade(actors[ALPHA])
    with reverts(rig.vm, "Grading is still in progress"):
        rig.finalize()
    rig.grade(actors[BRAVO])
    rig.finalize()
    assert rig.contest()["status"] == "finalized"


def test_an_entry_with_exhausted_budget_no_longer_blocks_finalization(rig, actors):
    stage(rig, actors, [(ALPHA, "good"), (BRAVO, "short")])
    rig.audit()
    rig.grade(actors[ALPHA])
    rig.vm.clear_mocks()  # the model fails for bravo, six times
    now = REVEAL_BY
    for delay in (60, 120, 240, 480, 960, 1920, 3600, 3600):
        rig.warp(now)
        rig.grade(actors[BRAVO])
        now += delay
    rig.warp(now)
    rig.finalize()
    assert rig.entry(actors[BRAVO])["outcome"] == "ungraded_bond_refunded"
    assert rig.contest()["first"] == addr(actors[ALPHA])
    assert rig.credit(actors[BRAVO]) == BOND


def test_after_the_grading_deadline_ungraded_entries_are_refunded_and_the_rest_ranked(rig, actors):
    stage(rig, actors, [(ALPHA, "good"), (BRAVO, "short")])
    rig.audit()
    rig.grade(actors[ALPHA])
    rig.warp(GRADE_BY)
    rig.finalize(who=actors[7])
    assert rig.contest()["first"] == addr(actors[ALPHA])
    assert rig.credit(actors[BRAVO]) == BOND
    assert rig.credit(actors[ALPHA]) == BOND + BOUNTY


def test_a_contest_finalizes_exactly_once(rig, actors):
    stage(rig, actors, [(ALPHA, "good")])
    audit_and_grade(rig, actors, [ALPHA])
    rig.finalize()
    with reverts(rig.vm, "Contest is not open"):
        rig.finalize()
    with reverts(rig.vm, "Grading window is not open"):
        rig.grade(actors[ALPHA])


def test_anyone_may_finalize_and_the_result_does_not_depend_on_who(rig, actors):
    stage(rig, actors, [(ALPHA, "good")])
    audit_and_grade(rig, actors, [ALPHA])
    rig.finalize(who=actors[8])
    assert rig.credit(actors[ALPHA]) == BOND + BOUNTY


def test_finalization_emits_no_transfer(rig, actors):
    from genlayer import ENV
    stage(rig, actors, [(ALPHA, "good"), (BRAVO, "short")])
    audit_and_grade(rig, actors, [ALPHA, BRAVO])
    rig.finalize()
    assert ENV.transfers == []


# --------------------------------------------------------- books and payouts


@pytest.mark.parametrize("scenario", ["awarded", "no_pass", "defaulted", "unsound", "unverified"])
def test_every_wei_is_accounted_for_after_every_settlement_path(rig, actors, scenario):
    deposited = BOUNTY  # the funder's escrow; entrants' bonds are added below
    entries = [(ALPHA, "good"), (BRAVO, "short"), (CHARLIE, "constant")]
    unrevealed = [(ECHO, "other")]
    stage(rig, actors, entries, unrevealed=unrevealed, reveal=scenario != "defaulted")
    if scenario == "awarded":
        audit_and_grade(rig, actors, [ALPHA, BRAVO, CHARLIE])
    elif scenario == "no_pass":
        rig.vm.clear_mocks()
        mock_audit(rig.vm)
        for key in ("good", "short", "constant"):
            mock_entry(rig.vm, key, ["t1"] * ITEM_COUNT)
        audit_and_grade(rig, actors, [ALPHA, BRAVO, CHARLIE])
    elif scenario == "unsound":
        rig.vm.clear_mocks()
        mock_audit(rig.vm, wrong_at(0, 1, 2))
        rig.audit()
    elif scenario == "unverified":
        rig.warp(GRADE_BY)
    rig.finalize()
    handed_over = deposited + BOND * 4
    holders = [0, ALPHA, BRAVO, CHARLIE, ECHO]
    assert sum(rig.credit(actors[i]) for i in holders) == handed_over
    accounting = rig.view("get_accounting")
    assert accounting["total_credits"] == handed_over
    assert accounting["total_locked_bounties"] == 0 and accounting["total_locked_bonds"] == 0
    assert accounting["accounted_liabilities"] == handed_over


def test_everyone_can_withdraw_exactly_their_credit_and_the_books_end_at_zero(rig, actors):
    from genlayer import ENV
    stage(rig, actors, [(ALPHA, "good"), (BRAVO, "short")], unrevealed=[(ECHO, "other")])
    audit_and_grade(rig, actors, [ALPHA, BRAVO])
    rig.finalize()
    total = rig.view("get_accounting")["total_credits"]
    rig.vm.deal(ENV.contract_address, total)
    assert rig.view("get_accounting")["solvent"] is True
    owed = {i: rig.credit(actors[i]) for i in (0, ALPHA, BRAVO, ECHO)}
    for index, amount in owed.items():
        if amount:
            rig.call(actors[index], "withdraw_credit")
    paid = sorted(value for _address, value in ENV.transfers)
    assert paid == sorted(value for value in owed.values() if value)
    assert rig.view("get_accounting")["total_credits"] == 0
    for index in owed:
        with reverts(rig.vm, "No available credit"):
            rig.call(actors[index], "withdraw_credit")


def test_a_contest_is_independent_of_other_contests_books(rig, actors):
    other = Rig(rig.vm, rig.contract, actors)
    other.open(contest_id="C-OTHER")
    stage(rig, actors, [(ALPHA, "good")])
    audit_and_grade(rig, actors, [ALPHA])
    rig.finalize()
    accounting = rig.view("get_accounting")
    assert accounting["total_locked_bounties"] == BOUNTY  # only the other contest's bounty
    assert rig.view("get_contest", rig.funder_hex, "C-OTHER")["status"] == "open"


def test_two_contests_with_the_same_entrant_keep_separate_bonds_and_results(rig, actors):
    rig.open()
    rig.open(contest_id="C-TWO")
    rig.entry_commit(actors[ALPHA], "good", contest_id=CONTEST_ID)
    rig.entry_commit(actors[ALPHA], "good", contest_id="C-TWO")
    assert rig.view("get_accounting")["total_locked_bonds"] == 2 * BOND
    rig.warp(ENTER_BY)
    rig.reveal_tests(contest_id=CONTEST_ID)
    rig.reveal_tests(contest_id="C-TWO")
    rig.entry_reveal(actors[ALPHA], contest_id=CONTEST_ID)  # never revealed in C-TWO
    rig.warp(REVEAL_BY)
    mock_everything_good(rig.vm)
    for contest_id in (CONTEST_ID, "C-TWO"):
        rig.contest_id = contest_id
        rig.audit()
    rig.contest_id = CONTEST_ID
    rig.grade(actors[ALPHA])
    rig.finalize()
    rig.contest_id = "C-TWO"
    rig.finalize()
    assert rig.contest()["settlement"] == "no_prompt_passed_funds_returned"
    assert rig.credit(actors[ALPHA]) == BOND + BOUNTY      # won contest one, bond lost in two
    assert rig.credit(actors[0]) == BOUNTY + BOND          # contest two's bounty plus the forfeit
