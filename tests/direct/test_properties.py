"""Randomized scenarios checked against an independent model of the settlement rules."""

import random

import pytest

from scripts import touchstone_tools as tools
from tests.direct.support import (BOND, BOUNTY, CONTEST_ID, CONTRACT, ENTER_BY, EXPECTED, GRADE_BY,
                                  ITEMS, ITEM_COUNT, NOW_TS, REVEAL_BY, RUNNER, Rig, addr, at,
                                  mock_audit, reply, wrong_at)

PASS_COUNT = 5
SEEDS = list(range(100))


@pytest.fixture
def rig(direct_vm, direct_deploy, actors):
    direct_vm.warp(at(NOW_TS))
    contract = direct_deploy(CONTRACT, sdk_version=RUNNER)
    return Rig(direct_vm, contract, actors)


def _model(plan):
    """Expected credit per party, written from the README rules and nothing else."""
    bounty = plan["bounty"]
    credit = {"funder": 0}
    for entrant in plan["entrants"]:
        credit[entrant["name"]] = 0
    live = [e for e in plan["entrants"] if not e["withdrawn"]]
    for entrant in plan["entrants"]:
        if entrant["withdrawn"]:
            credit[entrant["name"]] += BOND  # refunded at withdrawal time
    if not plan["tests_revealed"]:
        path = "defaulted"
    elif plan["audit"] in ("failed", "exhausted"):
        path = "unsound"
    elif plan["audit"] == "sound":
        path = "ranked"
    else:
        path = "unverified"
    graded = {}
    disqualified = set()
    if path == "ranked":
        for entrant in live:
            if entrant["revealed"] and entrant["grade"]:
                if entrant["leaky"]:
                    disqualified.add(entrant["name"])
                else:
                    graded[entrant["name"]] = entrant
    forfeited = 0
    revealed_names = []
    for entrant in live:
        if not entrant["revealed"] or entrant["name"] in disqualified:
            forfeited += BOND
        else:
            credit[entrant["name"]] += BOND
            revealed_names.append(entrant["name"])
    if path == "ranked":
        passing = [e for e in graded.values() if e["score"] >= PASS_COUNT]
        passing.sort(key=lambda e: (-e["score"], len(e["prompt"]), e["index"]))
        pool = bounty + forfeited
        if passing:
            second = pool * 3000 // 10_000 if len(passing) > 1 else 0
            credit[passing[0]["name"]] += pool - second
            if second:
                credit[passing[1]["name"]] += second
        else:
            credit["funder"] += pool
    elif path in ("defaulted", "unsound"):
        if revealed_names:
            penalty = bounty * 2000 // 10_000
            pool = penalty + forfeited
            share = pool // len(revealed_names)
            for name in revealed_names:
                credit[name] += share
            credit["funder"] += bounty - penalty + (pool - share * len(revealed_names))
        else:
            credit["funder"] += bounty + forfeited
    else:
        credit["funder"] += bounty + forfeited
    return path, credit


def _plan(seed):
    rng = random.Random(seed)
    count = rng.randint(0, 8)
    shared_length = rng.randint(30, 60)
    entrants = []
    for index in range(count):
        marker = f"MARKER-R{index}"
        pad = shared_length if rng.random() < 0.5 else rng.randint(20, 80)
        leaky = rng.random() < 0.08
        body = (marker + " " + ("x" * pad))[:pad + len(marker) + 1]
        if leaky:
            body = marker + " " + ITEMS[2][1]
        entrants.append({
            "name": f"e{index}",
            "marker": marker,
            "prompt": body,
            "leaky": leaky,
            "withdrawn": rng.random() < 0.1,
            "revealed": rng.random() < 0.85,
            "grade": rng.random() < 0.9,
            "score": rng.choice([0, 1, 2, 3, 4, 5, 5, 6, 6, 6]),
            "index": index,
        })
    audit = rng.choices(["sound", "failed", "none", "exhausted"], weights=[6, 2, 1, 1])[0]
    return {
        "bounty": BOUNTY + rng.choice([0, 1, 7, 12345]),
        "entrants": entrants,
        "tests_revealed": rng.random() < 0.88,
        "audit": audit,
        "audit_score": rng.choice([5, 6]) if audit == "sound" else rng.choice([0, 1, 2, 3, 4]),
    }


@pytest.mark.parametrize("seed", SEEDS)
def test_random_contest_matches_the_independent_model(rig, actors, seed):
    plan = _plan(seed)
    rig.open(bounty=plan["bounty"])
    live_index = 0
    for entrant in plan["entrants"]:
        entrant["who"] = actors[1 + entrant["index"]]
        rig.entry_commit(entrant["who"], entrant["prompt"])
        if entrant["withdrawn"]:
            rig.call(entrant["who"], "withdraw_entry", rig.funder_hex, CONTEST_ID)
        else:
            entrant["index"] = live_index
            live_index += 1
    # Withdrawn entries still occupy a slot; recompute the sealed order for tie-breaks.
    for position, entrant in enumerate(plan["entrants"]):
        entrant["index"] = position
    rig.warp(ENTER_BY)
    if plan["tests_revealed"]:
        rig.reveal_tests()
    for entrant in plan["entrants"]:
        if not entrant["withdrawn"] and entrant["revealed"]:
            rig.entry_reveal(entrant["who"])
    rig.warp(REVEAL_BY)
    rig.vm.clear_mocks()
    mock_audit(rig.vm, wrong_at(*range(ITEM_COUNT - plan["audit_score"])))
    for entrant in plan["entrants"]:
        rig.vm.mock_llm(r"(?s)You are the execution engine.*" + entrant["marker"] + r"(?!\d)",
                        reply(wrong_at(*range(ITEM_COUNT - entrant["score"]))))
    if plan["tests_revealed"] and plan["audit"] == "exhausted":
        rig.vm.clear_mocks()  # the model never answers: every attempt fails
        now = REVEAL_BY
        for delay in (60, 120, 240, 480, 960, 1920, 3600, 3600):
            rig.warp(now)
            rig.audit()
            now += delay
        rig.warp(now)
    elif plan["tests_revealed"] and plan["audit"] != "none":
        rig.audit()
    if plan["audit"] == "sound" and plan["tests_revealed"]:
        for entrant in plan["entrants"]:
            if not entrant["withdrawn"] and entrant["revealed"] and entrant["grade"]:
                rig.grade(entrant["who"])
    path, expected = _model(plan)
    if not plan["tests_revealed"] and plan["audit"] == "exhausted":
        path, expected = _model(plan)
    needs_deadline = path == "unverified" or (
        path == "ranked" and any(
            not e["withdrawn"] and e["revealed"] and not e["grade"] for e in plan["entrants"]))
    if needs_deadline:
        rig.warp(GRADE_BY)
    elif not (plan["tests_revealed"] and plan["audit"] == "exhausted"):
        rig.warp(REVEAL_BY)
    rig.finalize()
    contest = rig.contest()
    assert contest["status"] == "finalized"
    assert rig.credit(actors[0]) == expected["funder"], (seed, path)
    for entrant in plan["entrants"]:
        assert rig.credit(entrant["who"]) == expected[entrant["name"]], (seed, path, entrant["name"])
    # Conservation: everything handed to the contract is credited to somebody.
    handed_over = plan["bounty"] + BOND * len(plan["entrants"])
    accounting = rig.view("get_accounting")
    assert accounting["total_credits"] == handed_over, (seed, path)
    assert accounting["total_locked_bounties"] == 0 and accounting["total_locked_bonds"] == 0
    assert sum(expected.values()) == handed_over
    # The published ranking agrees with the rule that paid it.
    if path == "ranked":
        rows = rig.bundle()["entries"]
        passing = [r for r in rows if r["status"] == "graded" and r["score"] >= PASS_COUNT]
        ordered = tools.rank_entries(
            [{"score": r["score"], "prompt_len": r["prompt_len"], "index": r["index"],
              "entrant": r["entrant"]} for r in passing], PASS_COUNT)
        if ordered:
            assert contest["first"] == ordered[0]["entrant"].lower()
            assert contest["first_prize_wei"] + contest["second_prize_wei"] == (
                plan["bounty"] + contest["forfeited_wei"])
        else:
            assert contest["first"] == ""
    # Each party's withdrawn amount equals its credit and the books end clean.
    for who in [actors[0]] + [e["who"] for e in plan["entrants"]]:
        owed = rig.credit(who)
        if owed:
            rig.call(who, "withdraw_credit")
    assert rig.view("get_accounting")["total_credits"] == 0
