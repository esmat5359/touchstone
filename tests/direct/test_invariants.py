"""Random call sequences (valid and invalid) must never break the ledger or crash the contract.

After every call, successful or reverted:
  * accounted liabilities equal credits + locked bounties + locked bonds;
  * those liabilities equal everything deposited minus everything withdrawn;
  * the per-address credits add up to the contract total;
  * locked bounties and bonds equal what the open contests and live entries say they hold.
A reverted call must fail with the contract's own rejection, never with an accidental exception.
"""

import random

import pytest

from scripts import touchstone_tools as tools
from tests.direct.support import (BOND, BOUNTY, CONTRACT, ENTER_BY, EXPECTED, ITEMS, ITEM_COUNT, LABELS,
                                  NOW_TS, REVEAL_BY, RUNNER, TESTS_TEXT, addr, at, reply, wrong_at)

SEEDS = list(range(30))
IDS = ["F-1", "F-2", "F-3"]
PROMPT_BODIES = ["MARKER-FZ one prompt body", "MARKER-FZ another longer prompt body for the test",
                 "MARKER-FZ " + ITEMS[2][1], "MARKER-FZ short"]


class Sim:
    def __init__(self, vm, contract, actors, rng):
        self.vm, self.contract, self.actors, self.rng = vm, contract, actors, rng
        self.parties = actors[:6]
        self.deposited = 0
        self.withdrawn = 0
        self.salt = {}
        self.task_salt = "fuzz-task-salt-0123456789ab"
        self.prompt = {}
        self.known = []  # (funder_index, contest_id)

    def call(self, who, name, *args, value=0, malformed=False):
        self.vm.sender = who
        self.vm.value = value
        try:
            result = getattr(self.contract, name)(*args)
        except Exception as error:  # noqa: BLE001
            from genlayer import UserError
            if not isinstance(error, UserError) and not malformed:
                raise AssertionError(f"{name}{args} crashed with {error!r}") from error
            return None
        finally:
            self.vm.value = 0
        return result

    def view(self, name, *args):
        self.vm.value = 0
        return getattr(self.contract, name)(*args)

    def check_invariants(self):
        accounting = self.view("get_accounting")
        assert accounting["accounted_liabilities"] == (
            accounting["total_credits"] + accounting["total_locked_bounties"]
            + accounting["total_locked_bonds"])
        assert accounting["accounted_liabilities"] == self.deposited - self.withdrawn, accounting
        credits = sum(self.view("get_available_credit", addr(a)) for a in self.parties)
        assert credits == accounting["total_credits"], (credits, accounting)
        bounties = bonds = 0
        for funder_index, contest_id in self.known:
            funder_hex = addr(self.actors[funder_index])
            try:
                bundle = self.view("get_bundle", funder_hex, contest_id)
            except Exception:  # noqa: BLE001 - not opened (yet)
                continue
            contest = bundle["contest"]
            if contest["status"] == "open":
                bounties += contest["bounty_wei"]
            for entry in bundle["entries"]:
                bonds += entry["bond_wei"]
            if contest["status"] != "open":
                assert all(entry["bond_wei"] == 0 for entry in bundle["entries"]), contest
        assert bounties == accounting["total_locked_bounties"], (bounties, accounting)
        assert bonds == accounting["total_locked_bonds"], (bonds, accounting)

    # -- building blocks
    def step(self, who, name, *args, value=0):
        result = self.call(who, name, *args, value=value)
        self.check_invariants()
        return result

    def fund(self, who, amount):
        self.deposited += amount  # a positive deposit cannot be rejected, and the check follows it
        self.step(who, "deposit_credit", value=amount)

    def now(self):
        return int(__import__("genlayer").ENV.now)

    def warp_to(self, ts):
        self.vm.warp(at(max(self.now(), ts)))

    def commitment_for(self, who_index, funder_index, contest_id, body):
        salt = f"fuzz-salt-{who_index}-0123456789abcdef"
        return tools.entry_commitment(addr(self.actors[funder_index]), contest_id,
                                      addr(self.parties[who_index]), body, salt), salt

    def noise(self):
        """One random call that is usually invalid at this moment. It must never crash or leak."""
        rng = self.rng
        who_index = rng.randrange(6)
        who = self.parties[who_index]
        funder_index, contest_id = rng.choice([0, 1]), rng.choice(IDS)
        funder_hex = addr(self.actors[funder_index])
        kind = rng.choice(["commit", "reveal", "tests", "audit", "grade", "finalize", "withdraw_entry",
                           "cancel", "withdraw", "junk"])
        if kind == "commit":
            body = rng.choice(PROMPT_BODIES)
            commitment, _salt = self.commitment_for(who_index, funder_index, contest_id, body)
            self.step(who, "commit_entry", funder_hex, contest_id, commitment)
        elif kind == "reveal":
            self.step(who, "reveal_entry", funder_hex, contest_id, rng.choice(PROMPT_BODIES),
                      f"fuzz-salt-{who_index}-0123456789abcdef")
        elif kind == "tests":
            self.step(who, "reveal_tests", contest_id, TESTS_TEXT, self.task_salt)
        elif kind == "audit":
            self.step(who, "verify_tests", funder_hex, contest_id)
        elif kind == "grade":
            target = self.parties[rng.randrange(6)]
            self.step(who, "grade_entry", funder_hex, contest_id, addr(target))
        elif kind == "finalize":
            self.step(who, "finalize_contest", funder_hex, contest_id)
        elif kind == "withdraw_entry":
            self.step(who, "withdraw_entry", funder_hex, contest_id)
        elif kind == "cancel":
            self.step(who, "cancel_contest", contest_id)
        elif kind == "withdraw":
            self.withdraw(who)
        else:
            self.step(who, "open_contest", "bad id with spaces", "t", "b", "t1", 6, 80, BOUNTY, BOND, 8,
                      0, 0, "0x00")
            self.step(who, "reveal_entry", "0x12", "x", "y", "z")

    def withdraw(self, who):
        owed = self.view("get_available_credit", addr(who))
        before = self.view("get_accounting")["total_credits"]
        self.call(who, "withdraw_credit")
        after = self.view("get_accounting")["total_credits"]
        self.withdrawn += before - after
        assert before - after in (0, owed)  # all of the caller's credit, or nothing on a revert
        self.check_invariants()

    def interleave(self, actions):
        """Run the planned actions in random order, with noise between them."""
        self.rng.shuffle(actions)
        for action in actions:
            for _ in range(self.rng.choice([0, 0, 1, 2])):
                self.noise()
            action()

    # -- one randomized contest lifecycle
    def run(self):
        rng, vm = self.rng, self.vm
        owners = rng.sample([0, 1], rng.choice([1, 2]))
        contests = []
        for owner_index in owners:
            for contest_id in rng.sample(IDS, rng.choice([1, 2])):
                contests.append((owner_index, contest_id))
        enter_by = self.now() + 1800
        reveal_by = enter_by + 1800
        self.known = list(contests)

        def mocks():
            vm.clear_mocks()
            mode = rng.choices(["good", "bad", "junk", "none"], weights=[8, 2, 1, 1])[0]
            if mode == "good":
                vm.mock_llm(r"(?s)independent auditor", reply(EXPECTED if rng.random() < 0.8 else wrong_at(0, 1, 2)))
                vm.mock_llm(r"(?s)execution engine", reply(wrong_at(*range(rng.randrange(0, 4)))))
            elif mode == "bad":
                vm.mock_llm(r"(?s)independent auditor", reply(wrong_at(0, 1, 2)))
                vm.mock_llm(r"(?s)execution engine", reply(["t1"] * ITEM_COUNT))
            elif mode == "junk":
                vm.mock_llm(r"(?s)(independent auditor|execution engine)", "not json")

        # 1. fund and open
        def open_action(owner_index, contest_id):
            def act():
                owner = self.parties[owner_index]
                if self.view("get_available_credit", addr(owner)) < BOUNTY:
                    self.fund(owner, BOUNTY)
                commitment = tools.task_commitment(addr(owner), contest_id, TESTS_TEXT, self.task_salt)
                self.step(owner, "open_contest", contest_id, "Fuzz", "Route it. t1 a, t2 b, t3 c.", LABELS, 6, 80,
                          BOUNTY, BOND, 8, enter_by, reveal_by, commitment)
            return act
        self.interleave([open_action(o, c) for o, c in contests])
        # 2. entries (and some withdrawals) before the window closes
        entrants = {}
        actions = []
        for owner_index, contest_id in contests:
            for who_index in range(2, 6):
                if rng.random() < 0.8:
                    body = rng.choice(PROMPT_BODIES)
                    entrants[(owner_index, contest_id, who_index)] = body

                    def commit(o=owner_index, c=contest_id, w=who_index, b=body):
                        who = self.parties[w]
                        if self.view("get_available_credit", addr(who)) < BOND:
                            self.fund(who, BOND)
                        commitment, _salt = self.commitment_for(w, o, c, b)
                        self.step(who, "commit_entry", addr(self.actors[o]), c, commitment)
                    actions.append(commit)
        self.interleave(actions)
        for (owner_index, contest_id, who_index) in list(entrants):
            if rng.random() < 0.1:
                self.step(self.parties[who_index], "withdraw_entry", addr(self.actors[owner_index]), contest_id)
        if rng.random() < 0.15 and contests:
            owner_index, contest_id = rng.choice(contests)
            self.step(self.parties[owner_index], "cancel_contest", contest_id)
        # 3. reveal window
        self.warp_to(enter_by)
        actions = []
        for owner_index, contest_id in contests:
            if rng.random() < 0.85:
                actions.append(lambda o=owner_index, c=contest_id: self.step(
                    self.parties[o], "reveal_tests", c, TESTS_TEXT, self.task_salt))
        for (owner_index, contest_id, who_index), body in entrants.items():
            if rng.random() < 0.85:
                actions.append(lambda o=owner_index, c=contest_id, w=who_index, b=body: self.step(
                    self.parties[w], "reveal_entry", addr(self.actors[o]), c, b,
                    f"fuzz-salt-{w}-0123456789abcdef"))
        self.interleave(actions)
        # 4. audit and grading
        self.warp_to(reveal_by)
        mocks()
        audits = [lambda o=o, c=c: self.step(
            self.parties[o if rng.random() < 0.7 else rng.randrange(2, 6)], "verify_tests",
            addr(self.actors[o]), c) for o, c in contests]
        grades = [lambda o=o, c=c, w=w: self.step(
            self.parties[w], "grade_entry", addr(self.actors[o]), c, addr(self.parties[w]))
            for (o, c, w) in entrants]
        self.interleave(list(audits))
        self.interleave(list(grades))
        for _ in range(rng.choice([0, 1, 2])):  # a model hiccup, then a retry after the cooldown
            mocks()
            self.warp_to(self.now() + rng.choice([61, 130, 250]))
            self.interleave(list(audits))
            self.interleave(list(grades))
        # 5. settle, sometimes only at the grading deadline
        if rng.random() < 0.4:
            self.warp_to(reveal_by + 3 * 24 * 3600 + rng.choice([0, 5]))
        self.interleave([lambda o=o, c=c: self.step(self.parties[rng.randrange(6)], "finalize_contest",
                                                    addr(self.actors[o]), c) for o, c in contests])
        self.interleave([lambda w=w: self.withdraw(self.parties[w]) for w in range(6)])
        for _ in range(3):
            self.noise()


@pytest.mark.parametrize("seed", SEEDS)
def test_random_call_sequences_keep_the_books_and_never_crash(direct_vm, direct_deploy, actors, seed):
    direct_vm.warp(at(NOW_TS))
    contract = direct_deploy(CONTRACT, sdk_version=RUNNER)
    sim = Sim(direct_vm, contract, actors, random.Random(seed))
    direct_vm.mock_llm(r"(?s)independent auditor", reply(EXPECTED))
    direct_vm.mock_llm(r"(?s)execution engine", reply(EXPECTED))
    sim.run()
    sim.check_invariants()
