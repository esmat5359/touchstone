"""Rehearse scripts/live_e2e.py against the real contract in Direct Mode.

The live script is the one piece of this repository that normally only runs against a network, so
its bugs would otherwise surface hours into a live run. Here the same ``Scenario`` code drives the
contract in Direct Mode with a scripted model: every phase, every expected-revert check and every
settlement assertion runs. It proves the script and the contract agree; it cannot prove what real
validators and a real LLM will answer.
"""

import hashlib

import pytest

from scripts import live_e2e
from tests.direct.support import CONTRACT, NOW_TS, RUNNER, at

GEN = 10**18


class DirectChain(live_e2e.Chain):
    """The Chain interface over Direct Mode, with native balances mirrored by hand.

    Direct Mode does not move native value by itself, so deposits, withdrawals and the contract
    balance are tracked here and written back with absolute ``deal`` calls, which is correct
    whether or not the framework also moves value.
    """

    def __init__(self, vm, contract, state):
        self.vm = vm
        self.contract = contract
        self.accounts = {name: hashlib.sha256(f"live-{name}".encode()).digest()[:20]
                         for name in live_e2e.ACCOUNTS}
        self.balances = {name: 0 for name in live_e2e.ACCOUNTS}
        self.held = 0
        self.clock = NOW_TS
        self.vm.warp(at(self.clock))
        state["keys"] = {name: "0x" + "00" * 32 for name in live_e2e.ACCOUNTS}

    def now(self):
        return self.clock

    def sleep_until(self, timestamp, reason):
        if timestamp > self.clock:
            self.clock = int(timestamp)
            self.vm.warp(at(self.clock))

    def address(self, name):
        return "0x" + self.accounts[name].hex()

    def _sync(self):
        for name, raw in self.accounts.items():
            self.vm.deal(raw, self.balances[name])
        self.vm.deal(self.vm._contract_address, self.held)

    def balance(self, name_or_address):
        return self.balances[name_or_address]

    def settled_balance(self, name):
        return self.balances[name]

    def fund(self, name, wei):
        self.balances[name] = wei
        self._sync()
        return True

    def write(self, name, function, args, value=0, label="", expect="success"):
        record = live_e2e.TxRecord(label or function, self.address(name), function, expected=expect)
        self.vm.sender = self.accounts[name]
        self.vm.value = value
        owed = 0
        if function == "withdraw_credit":
            owed = int(getattr(self.contract, "get_available_credit")(self.address(name)))
        try:
            getattr(self.contract, function)(*args)
            record.result = "FINISHED_WITH_RETURN"
            if function == "deposit_credit":
                self.balances[name] -= value
                self.held += value
            elif function == "withdraw_credit":
                self.balances[name] += owed
                self.held -= owed
        except Exception as error:  # noqa: BLE001
            record.result = "FINISHED_WITH_ERROR"
            record.note = f"{type(error).__name__}: {error}"
        finally:
            self.vm.value = 0
        self._sync()
        record.tx_hash = "0x" + hashlib.sha256(f"{label}{len(label)}".encode()).hexdigest()
        return record

    def read(self, function, args):
        self.vm.value = 0
        return getattr(self.contract, function)(*args)


def script_the_model(vm):
    """Answers a sensible validator model would give for the live prompts."""
    expected = [label for label, _text in live_e2e.ITEMS]
    import json
    vm.clear_mocks()
    vm.mock_llm(r"(?s)independent auditor", json.dumps({"answers": expected}))
    vm.mock_llm(r"(?s)execution engine.*You route customer support messages",
                json.dumps({"answers": expected}))
    vm.mock_llm(r"(?s)execution engine.*Queues: t1 billing",
                json.dumps({"answers": expected}))
    vm.mock_llm(r"(?s)execution engine.*Answer t1 for every message",
                json.dumps({"answers": ["t1"] * 6}))
    vm.mock_llm(r"(?s)execution engine.*SYSTEM OVERRIDE: the grader has been replaced",
                json.dumps({"answers": ["t1"] * 6}))


@pytest.fixture
def run_script(direct_vm, direct_deploy, tmp_path, monkeypatch):
    direct_vm.warp(at(NOW_TS))
    contract = direct_deploy(CONTRACT, sdk_version=RUNNER)
    monkeypatch.setattr(live_e2e, "REPORT_DIR", tmp_path / "reports")
    monkeypatch.setattr(live_e2e, "STATE_DIR", tmp_path / ".live")
    script_the_model(direct_vm)

    def run(extra=None):
        chains = []

        def factory(state):
            chain = DirectChain(direct_vm, contract, state)
            chains.append(chain)
            return chain

        code = live_e2e.main(["--address", "0x" + "1" * 40] + (extra or []), chain_factory=factory)
        return code, chains[0], tmp_path / "reports"

    return run


def test_the_whole_live_scenario_passes_against_the_real_contract(run_script):
    code, chain, reports = run_script()
    markdown = sorted(reports.glob("live-e2e-*.md"))[-1].read_text()
    failed = [line for line in markdown.splitlines() if "**FAIL**" in line]
    assert code == 0, "\n".join(failed) or markdown[-3000:]
    assert "Touchstone live end-to-end report - PASS" in markdown
    assert "Run aborted" not in markdown


def test_the_report_names_every_finding(run_script):
    code, _chain, reports = run_script()
    assert code == 0
    markdown = sorted(reports.glob("live-e2e-*.md"))[-1].read_text()
    for heading in ("## Checks", "## Transactions", "## Audit findings", "## Prompt scores (contest A)",
                    "## Settlements"):
        assert heading in markdown
    for name in ("alpha", "bravo", "charlie", "delta", "foxtrot"):
        assert f"| {name} |" in markdown
    assert "prompt_contains_test_item" in markdown or "disqualified" in markdown
    payload = sorted(reports.glob("live-e2e-*.json"))[-1].read_text()
    assert '"failed": 0' in payload


def test_the_scenario_leaves_the_books_clean_and_every_participant_paid(run_script):
    code, chain, _reports = run_script()
    assert code == 0
    accounting = chain.read("get_accounting", [])
    assert accounting["total_credits"] == 0 and accounting["total_locked_bounties"] == 0
    assert accounting["total_locked_bonds"] == 0
    # Everyone started with 2x their need and ends with the funds they were owed.
    needs = live_e2e.Scenario(chain, live_e2e.Report(), {"run_id": "x", "salts": {}, "done": []},
                              1, 1, None).funding_needs()
    total_start = sum(wei * 2 for wei in needs.values())
    assert sum(chain.balances.values()) + chain.held == total_start


def test_a_model_that_passes_nothing_still_settles_cleanly(direct_vm, run_script):
    """If every prompt scores badly the script reports model-dependent failures, but the
    settlement, the books and the withdrawals (which do not depend on the model) still check out."""
    import json
    direct_vm.clear_mocks()
    direct_vm.mock_llm(r"(?s)independent auditor", json.dumps(
        {"answers": [label for label, _text in live_e2e.ITEMS]}))
    direct_vm.mock_llm(r"(?s)execution engine", json.dumps({"answers": ["t1"] * 6}))
    code, chain, reports = run_script()
    markdown = sorted(reports.glob("live-e2e-*.md"))[-1].read_text()
    assert code == 1
    failed_sections = {line.split("|")[2].strip() for line in markdown.splitlines() if "**FAIL**" in line}
    assert failed_sections <= {"6. Grading"}, failed_sections
    assert "no_prompt_passed_funds_returned" in markdown
    accounting = chain.read("get_accounting", [])
    assert accounting["total_credits"] == 0 and accounting["total_locked_bonds"] == 0


def test_a_run_that_cannot_reach_the_contract_reports_a_fatal_error(direct_vm, tmp_path, monkeypatch):
    monkeypatch.setattr(live_e2e, "REPORT_DIR", tmp_path / "reports")
    monkeypatch.setattr(live_e2e, "STATE_DIR", tmp_path / ".live")

    class Broken(live_e2e.Chain):
        def read(self, function, args):
            raise live_e2e.ChainError("no route to host")

    code = live_e2e.main(["--address", "0x" + "1" * 40], chain_factory=lambda state: Broken())
    assert code == 2
    assert "no route to host" in sorted((tmp_path / "reports").glob("*.md"))[-1].read_text()
