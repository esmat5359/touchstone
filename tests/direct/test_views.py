"""Read-only views: pagination, bundles, standing counters and the info document."""

import pytest

from tests.direct.support import (BOND, BOUNTY, CONTRACT, CONTEST_ID, ENTER_BY, NOW_TS, REVEAL_BY,
                                  RUNNER, Rig, addr, at, mock_everything_good, reverts)


@pytest.fixture
def rig(direct_vm, direct_deploy, actors):
    direct_vm.warp(at(NOW_TS))
    contract = direct_deploy(CONTRACT, sdk_version=RUNNER)
    return Rig(direct_vm, contract, actors)


def test_a_fresh_deployment_is_empty(rig, actors):
    assert rig.view("get_contest_count") == 0
    assert rig.view("list_contests", 0, 10) == {"total": 0, "offset": 0, "entries": [],
                                                 "has_more": False}
    accounting = rig.view("get_accounting")
    assert accounting["accounted_liabilities"] == 0 and accounting["solvent"] is True
    standing = rig.view("get_standing", addr(actors[1]))
    assert standing["entries_committed"] == 0 and standing["contests_opened"] == 0


def test_list_contests_is_newest_first_and_paged(rig):
    for number in range(5):
        rig.open(contest_id=f"C-{number}")
    first = rig.view("list_contests", 0, 2)
    assert [row["contest_id"] for row in first["entries"]] == ["C-4", "C-3"]
    assert first["total"] == 5 and first["has_more"] is True
    second = rig.view("list_contests", 2, 2)
    assert [row["contest_id"] for row in second["entries"]] == ["C-2", "C-1"]
    last = rig.view("list_contests", 4, 2)
    assert [row["contest_id"] for row in last["entries"]] == ["C-0"] and last["has_more"] is False
    assert rig.view("list_contests", 9, 2)["entries"] == []


def test_list_contests_caps_the_page_size_and_survives_a_zero_limit(rig):
    for number in range(25):
        rig.open(contest_id=f"C-{number:02d}", fund=True)
    page = rig.view("list_contests", 0, 1000)
    assert len(page["entries"]) == 20 and page["has_more"] is True
    assert rig.view("list_contests", 0, 0)["entries"] == []


def test_list_rows_carry_the_headline_fields(rig):
    rig.open()
    row = rig.view("list_contests", 0, 1)["entries"][0]
    assert row["funder"].lower() == rig.funder_hex and row["status"] == "open"
    assert row["bounty_wei"] == BOUNTY and row["bond_wei"] == BOND
    assert row["entry_count"] == 0 and row["max_entrants"] == 8
    assert row["audit_status"] == "" and row["settlement"] == ""


def test_bundle_matches_the_individual_views(rig, actors):
    rig.open()
    rig.entry_commit(actors[1], "good")
    rig.entry_commit(actors[2], "short")
    bundle = rig.bundle()
    assert bundle["contest"] == rig.contest()
    assert bundle["entries"] == [rig.entry(actors[1]), rig.entry(actors[2])]
    assert bundle["ranking"] == []


def test_views_never_modify_state_and_unknown_things_revert(rig, actors, direct_vm):
    rig.open()
    for name, args in [("get_contest", (rig.funder_hex, CONTEST_ID)),
                       ("get_bundle", (rig.funder_hex, CONTEST_ID)),
                       ("get_entrants", (rig.funder_hex, CONTEST_ID)),
                       ("get_ranking", (rig.funder_hex, CONTEST_ID)),
                       ("get_accounting", ()), ("get_info", ()), ("get_contest_count", ())]:
        rig.view(name, *args)  # the stand-in fails a view that mutates state
    with reverts(direct_vm, "Entry not found"):
        rig.view("get_entry", rig.funder_hex, CONTEST_ID, addr(actors[1]))


def test_standing_counts_each_behaviour_once(rig, actors):
    rig.open()
    rig.entry_commit(actors[1], "good")
    rig.entry_commit(actors[2], "short")
    rig.warp(ENTER_BY)
    rig.reveal_tests()
    rig.entry_reveal(actors[1])
    rig.warp(REVEAL_BY)
    mock_everything_good(rig.vm)
    rig.audit()
    rig.grade(actors[1])
    rig.finalize()
    funder = rig.view("get_standing", rig.funder_hex)
    assert funder["contests_opened"] == 1 and funder["contests_revealed"] == 1
    assert funder["contests_awarded"] == 1 and funder["bounty_escrowed_wei"] == BOUNTY
    assert funder["bounty_paid_wei"] == BOUNTY
    winner = rig.view("get_standing", addr(actors[1]))
    assert winner["entries_committed"] == 1 and winner["entries_revealed"] == 1
    assert winner["entries_graded"] == 1 and winner["entries_passed"] == 1
    assert winner["entries_won"] == 1 and winner["prizes_won_wei"] == BOUNTY + BOND
    quitter = rig.view("get_standing", addr(actors[2]))
    assert quitter["entries_unrevealed"] == 1 and quitter["bonds_forfeited_wei"] == BOND
    assert winner["prizes_won_wei"] == BOUNTY + BOND  # bounty plus the forfeited bond


def test_standing_for_a_stranger_is_all_zero(rig, actors):
    standing = rig.view("get_standing", addr(actors[7]))
    assert all(value == 0 for key, value in standing.items() if key != "owner")


def test_the_info_document_describes_the_deployed_rules(rig):
    info = rig.view("get_info")
    assert info["name"] == "Touchstone" and info["version"] == "1.0.0"
    assert info["min_items"] == 4 and info["max_items"] == 8
    assert info["max_grade_calls"] == 8 and info["score_tolerance"] == 1
    assert info["first_share_bps"] == 7000 and info["penalty_bps"] == 2000
    assert info["max_prompt_chars"] == 1200 and info["min_pass_percent"] == 60
    assert {"sealed_prompts", "llm_ground_truth_audit", "llm_prompt_execution",
            "bounded_distance_consensus", "preview_prompt"} <= set(info["features"])


def test_accounting_reports_solvency_when_the_contract_holds_the_funds(rig, actors):
    from genlayer import ENV
    rig.open()
    assert rig.view("get_accounting")["solvent"] is False  # bounty tracked, nothing held yet
    rig.vm.deal(ENV.contract_address, BOUNTY)
    accounting = rig.view("get_accounting")
    assert accounting["solvent"] is True and accounting["unallocated_balance"] == 0
    rig.vm.deal(ENV.contract_address, BOUNTY + 5)
    assert rig.view("get_accounting")["unallocated_balance"] == 5
    rig.vm.deal(ENV.contract_address, BOUNTY - 3)
    assert rig.view("get_accounting")["balance_shortfall"] == 3
