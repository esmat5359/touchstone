import hashlib

import pytest


EXTRA_ACCOUNT_BALANCE = 10**21  # 1000 GEN: far more than any test deposits plus v0.6 tx fees


@pytest.fixture
def actors(direct_accounts, direct_vm):
    """Ten framework accounts plus funded deterministic extras.

    genlayer-test 0.30.0 charges transaction fees against the sender's native balance, and only
    the ten framework accounts start funded, so any further account used in a test is funded
    here; otherwise a test fails on fees instead of on contract logic.
    """
    extra = [hashlib.sha256(f"touchstone-extra-{i}".encode()).digest()[:20] for i in range(6)]
    for account in extra:
        direct_vm.deal(account, EXTRA_ACCOUNT_BALANCE)
    return list(direct_accounts) + extra


@pytest.fixture(autouse=True)
def _llm_answers_arrive_as_text(monkeypatch):
    """Deliver mocked LLM answers as text, exactly as GenVM v0.4 does on the network.

    With ``response_format="json"`` the v0.4 SDK receives the model answer as a JSON *string*
    and parses it itself. genlayer-test 0.30.0 pre-parses a JSON mock into a dict, which the
    SDK rejects ("JSON result is not text"), so every run would fail with a malformed model
    output. Returning the mock unchanged keeps the contract's real decode path under test.
    """
    from gltest.direct import wasi_mock

    def handle(vm, data):
        prompt = data.get("prompt", "")
        response = vm._match_llm_mock(prompt)
        if response is not None:
            return {"ok": response}
        return original(vm, data)

    original = wasi_mock._handle_llm_request
    monkeypatch.setattr(wasi_mock, "_handle_llm_request", handle)
    yield
