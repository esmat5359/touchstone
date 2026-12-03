"""Leader/validator equivalence: bounded score distance on the same side of the pass score."""

import pytest

from tests.direct.support import (AUDIT_HEAD, CONTRACT, ENTER_BY, EXPECTED, NOW_TS, REVEAL_BY,
                                  RUNNER, Rig, addr, at, mock_audit, mock_entry,
                                  mock_everything_good, reply, wrong_at)


@pytest.fixture
def rig(direct_vm, direct_deploy, actors):
    direct_vm.warp(at(NOW_TS))
    contract = direct_deploy(CONTRACT, sdk_version=RUNNER)
    rig = Rig(direct_vm, contract, actors)
    rig.open()
    rig.entry_commit(actors[1], "good")
    rig.warp(ENTER_BY)
    rig.reveal_tests()
    rig.entry_reveal(actors[1])
    rig.warp(REVEAL_BY)
    mock_everything_good(rig.vm)
    return rig


def _validator_sees(rig, answers):
    rig.vm.clear_mocks()
    mock_audit(rig.vm, answers)
    return rig.vm.run_validator()


def _entry_validator_sees(rig, answers):
    rig.vm.clear_mocks()
    mock_entry(rig.vm, "good", answers)
    return rig.vm.run_validator()


@pytest.mark.parametrize("misses_validator,agrees", [
    (0, True), (1, True),      # 6 vs 6 and 6 vs 5: inside the tolerance, both pass
    (2, False),                # 6 vs 4: more than one item apart and across the pass score
    (3, False), (6, False),
])
def test_audit_validators_accept_a_perfect_leader_only_within_one_item(
        rig, misses_validator, agrees):
    rig.audit()
    assert _validator_sees(rig, wrong_at(*range(misses_validator))) is agrees


@pytest.mark.parametrize("leader_misses,validator_misses,agrees", [
    (1, 2, False),   # 5 (pass) vs 4 (fail): within one item but across the pass score
    (2, 1, False),   # 4 (fail) vs 5 (pass)
    (2, 3, True),    # 4 vs 3: both fail, within one item
    (3, 2, True),
    (2, 4, False),   # 4 vs 2: two items apart
    (6, 6, True),
    (0, 1, True),
])
def test_audit_equivalence_matrix(rig, leader_misses, validator_misses, agrees):
    rig.vm.clear_mocks()
    mock_audit(rig.vm, wrong_at(*range(leader_misses)))
    rig.audit()
    assert _validator_sees(rig, wrong_at(*range(validator_misses))) is agrees


def test_equivalence_ignores_which_items_were_missed(rig):
    rig.vm.clear_mocks()
    mock_audit(rig.vm, wrong_at(0))
    rig.audit()
    assert _validator_sees(rig, wrong_at(5)) is True


def test_a_leader_failure_is_matched_only_by_a_validator_failure(rig):
    rig.vm.clear_mocks()  # no mock: the leader's model call fails
    rig.audit()
    assert rig.contest()["audit_status"] == "pending"
    assert _validator_sees(rig, EXPECTED) is False          # validator got an answer: disagree
    rig.vm.clear_mocks()
    assert rig.vm.run_validator() is True                    # validator failed too: agree


def test_a_leader_answer_is_rejected_when_the_validators_model_fails(rig):
    rig.audit()
    rig.vm.clear_mocks()
    assert rig.vm.run_validator() is False


def test_a_validator_rejects_malformed_output_even_if_it_scores_the_same(rig):
    rig.audit()
    rig.vm.clear_mocks()
    rig.vm.mock_llm(AUDIT_HEAD, '{"answers": ["t1", "t2"]}')
    assert rig.vm.run_validator() is False


def test_entry_runs_use_the_same_rule(rig, actors):
    rig.audit()
    mock_everything_good(rig.vm)
    rig.grade(actors[1])
    assert _entry_validator_sees(rig, EXPECTED) is True
    assert _entry_validator_sees(rig, wrong_at(0)) is True
    assert _entry_validator_sees(rig, wrong_at(0, 1)) is False


def test_entry_equivalence_matrix_around_the_pass_score(rig, actors):
    rig.audit()
    rig.vm.clear_mocks()
    mock_entry(rig.vm, "good", wrong_at(0))  # leader scores 5 = pass
    rig.grade(actors[1])
    assert rig.entry(actors[1])["score"] == 5
    assert _entry_validator_sees(rig, wrong_at(0, 1)) is False   # 4: across the pass score
    assert _entry_validator_sees(rig, EXPECTED) is True          # 6: pass side, one apart
    assert _entry_validator_sees(rig, wrong_at(0, 1, 2)) is False


def test_the_validator_runs_the_same_prompt_the_leader_ran(rig, actors):
    rig.audit()
    mock_everything_good(rig.vm)
    seen = []
    original = rig.vm._match_llm_mock

    def spy(prompt):
        seen.append(prompt)
        return original(prompt)

    rig.vm._match_llm_mock = spy
    rig.grade(actors[1])
    rig.vm.run_validator()
    assert len(seen) == 2 and seen[0] == seen[1]
