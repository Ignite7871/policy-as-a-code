"""Gate 1 detector coverage and Gate 3 exact comparison. Offline: no LLM calls."""
from __future__ import annotations

import copy
import os
from pathlib import Path

os.environ["LLM_PROVIDER"] = "mock"
os.environ["DATABASE_URL"] = ""
os.environ["SUPABASE_URL"] = ""
os.environ["SUPABASE_SERVICE_KEY"] = ""

import pytest  # noqa: E402

from app.policy import golden  # noqa: E402
from app.policy.equivalence import compare  # noqa: E402
from app.policy.extract import _validate  # noqa: E402
from app.policy.gates import detector_coverage, gate_independent  # noqa: E402

GOLDEN = [golden.POLICY_A, golden.POLICY_B, golden.POLICY_C]
POLICY_A_PDF = Path(__file__).resolve().parents[2] / "samples" / "policies" / "policy_a_table.pdf"
CHECK_MARK = "Independently of any other reading"


def _ir(g: dict):
    return _validate(copy.deepcopy(g))


def _edit(g: dict, fn) -> object:
    d = copy.deepcopy(g)
    fn(d)
    return _validate(d)


def _rule(d: dict, rid: str) -> dict:
    return next(r for r in d["rules"] if r["rule_id"] == rid)


def _logic(ir, rid):
    els = ir.element_map()
    r = next(x for x in ir.rules if x.rule_id == rid)
    return [sorted(t.value for e in c for t in els[e].entity_types) for c in r.all_of]


# ---------------------------------------------------------------------------- gate 1: detector coverage
@pytest.mark.parametrize("g", GOLDEN, ids=["policyA", "policyB", "policyC"])
def test_golden_rules_have_full_detector_coverage(g):
    problems, _ = detector_coverage(_ir(g))
    assert problems == []


def test_column_name_only_elements_are_a_warning_not_a_failure():
    problems, warnings = detector_coverage(_ir(golden.POLICY_A))
    assert problems == []
    assert any("employee_id" in w and "column name only" in w for w in warnings)


def test_dropped_concept_fails():
    """DI-07 names a sort code; if the extraction loses it, that part of the rule would never fire."""
    def drop(d):
        _rule(d, "DI-07")["all_of"] = [["bank_account", "payment_card"]]
        for e in d["elements"]:
            if e["id"] == "bank_account":
                e["field_aliases"] = ["bank_account"]
    problems, _ = detector_coverage(_edit(golden.POLICY_A, drop))
    assert any("DI-07" in p and "sort code" in p for p in problems)


def test_free_text_element_with_undetectable_types_fails():
    def gender_only(d):
        for e in d["elements"]:
            if e["scope"] == "free_text":
                e["entity_types"] = ["GENDER"]  # only ever recognised from a column name
    problems, _ = detector_coverage(_edit(golden.POLICY_A, gender_only))
    assert any("free_text_identifiers" in p and "never match" in p for p in problems)


def test_free_text_threshold_above_detectable_types_fails():
    def too_many(d):
        for e in d["elements"]:
            if e["scope"] == "free_text":
                e["entity_types"] = ["EMAIL", "PHONE"]
                e["min_distinct"] = 3
    problems, _ = detector_coverage(_edit(golden.POLICY_B, too_many))
    assert any("needs 3 kinds" in p for p in problems)


# ---------------------------------------------------------------------------- gate 3: exact comparison
@pytest.mark.parametrize("g", GOLDEN, ids=["policyA", "policyB", "policyC"])
def test_identical_readings_pass(g):
    res, _ = gate_independent(_ir(g), _ir(g))
    assert res.passed, res.problems
    assert res.details["judgements"] == [] and res.details["method"] == "exact-v2"


def _and_reading(d):
    _rule(d, "DI-07")["all_of"] = [["bank_account"], ["sort_code"], ["payment_card"]]


def test_or_read_as_and_by_the_check_keeps_the_broader_or():
    """The real bug, made by the check model: "bank account, sort code, card number" read as all three together.
    A broader BLOCK trigger is the safe side, so the main extraction's OR is kept and the judgement recorded."""
    res, out = gate_independent(_ir(golden.POLICY_A), _edit(golden.POLICY_A, _and_reading))
    assert res.passed, res.problems
    j = res.details["judgements"]
    assert [x["rule_id"] for x in j] == ["DI-07"] and j[0]["kept"] == "broader" and j[0]["from"] == "main extraction"
    assert _logic(out, "DI-07") == [["BANK_ACCOUNT", "PAYMENT_CARD", "SORT_CODE"]]
    assert "with only" in j[0]["text"] and "the rule fires" in j[0]["text"]


def test_or_read_as_and_by_the_main_extraction_takes_the_check_reading():
    main = _edit(golden.POLICY_A, _and_reading)
    res, out = gate_independent(main, _ir(golden.POLICY_A))
    assert res.passed, res.problems
    assert res.details["judgements"][0]["from"] == "check model"
    assert _logic(out, "DI-07") == [["BANK_ACCOUNT", "PAYMENT_CARD", "SORT_CODE"]]
    # the adopted reading reuses the main extraction's elements, so their full field names are kept
    assert {e.id for e in out.elements} == {e.id for e in main.elements}


def test_postcode_ambiguity_publishes_broader_reading_with_judgement():
    """DI-04: the check model reads "address OR postcode"; flagging more is the safe side for a FLAG rule."""
    check = _edit(golden.POLICY_A, lambda d: _rule(d, "DI-04").update(all_of=[["home_address", "postcode"]]))
    res, out = gate_independent(_ir(golden.POLICY_A), check)
    assert res.passed, res.problems
    j = res.details["judgements"][0]
    assert j["rule_id"] == "DI-04" and j["kept"] == "broader"
    assert "postcode" in j["text"] and "published with the broader reading" in j["text"]
    assert _logic(out, "DI-04") == [["POSTAL_ADDRESS", "POSTCODE"]]


def test_readings_that_differ_both_ways_fail():
    """Like a timestamp read as a date of birth: neither reading contains the other."""
    check = _edit(golden.POLICY_A, lambda d: _rule(d, "LK-01").update(all_of=[["full_name"], ["phone_number"]]))
    main = _ir(golden.POLICY_A)
    res, out = gate_independent(main, check)
    assert not res.passed and out.rules == main.rules
    assert any(p.startswith("LK-01") and "differ both ways" in p for p in res.problems)


def _pass_rule(d):
    d["rules"].append({"rule_id": "OK-01", "category": "OTHER", "title": "Postcode only", "all_of": [["postcode"]],
                       "decision": "PASS", "source_text": "OK-01 postcode only PASS"})


def _broad_pass_rule(d):
    _pass_rule(d)
    _rule(d, "OK-01")["all_of"] = [["postcode", "home_address"]]


def test_pass_rules_keep_the_narrower_reading():
    """A rule that leads to PASS lets data through, so the reading that fires on less data wins."""
    narrow, broad = _edit(golden.POLICY_A, _pass_rule), _edit(golden.POLICY_A, _broad_pass_rule)
    res, _ = gate_independent(narrow, broad)
    assert res.passed, res.problems
    j = res.details["judgements"][0]
    assert j["kept"] == "narrower" and j["from"] == "main extraction"
    res2, out2 = gate_independent(broad, narrow)
    assert res2.passed and res2.details["judgements"][0]["from"] == "check model"
    assert _logic(out2, "OK-01") == [["POSTCODE"]]


def test_broader_reading_is_not_adopted_when_priority_could_downgrade():
    """If the policy ranks PASS above FLAG, firing a FLAG rule more often is not automatically safer."""
    def odd(d):
        d["decision_priority"] = ["BLOCK", "PASS", "FLAG"]

    def odd_broad(d):
        odd(d)
        _rule(d, "DI-04")["all_of"] = [["home_address", "postcode"]]
    res, _ = gate_independent(_edit(golden.POLICY_A, odd), _edit(golden.POLICY_A, odd_broad))
    assert not res.passed and any(p.startswith("DI-04") for p in res.problems)


def test_split_and_merged_elements_are_equivalent():
    """One element with three detector types == three elements in one OR clause."""
    def split(d):
        d["elements"] = [e for e in d["elements"] if e["id"] != "online_identifier"] + [
            {"id": "ip", "label": "IP address", "field_aliases": ["ip_address"], "entity_types": ["IP_ADDRESS"]},
            {"id": "dev", "label": "Device ID", "field_aliases": ["device_id"], "entity_types": ["DEVICE_ID"]},
            {"id": "uid", "label": "User ID", "field_aliases": ["user_id", "cookie_id"], "entity_types": ["ONLINE_ID"]},
        ]
        _rule(d, "DI-08")["all_of"] = [["ip", "dev", "uid"]]
    res, _ = gate_independent(_ir(golden.POLICY_A), _edit(golden.POLICY_A, split))
    assert res.passed and not res.details["judgements"], res.problems


def test_renamed_column_only_concept_is_equivalent():
    def rename(d):
        for e in d["elements"]:
            if e["id"] == "employee_id":
                e.update(id="staff_number", label="Employee number", field_aliases=["employee_number"])
        for r in d["rules"]:
            r["all_of"] = [["staff_number" if x == "employee_id" else x for x in c] for c in r["all_of"]]
    res, _ = gate_independent(_ir(golden.POLICY_A), _edit(golden.POLICY_A, rename))
    assert res.passed and not res.details["judgements"], res.problems


def test_decision_missing_rule_and_priority_differences_fail():
    def change(d):
        _rule(d, "DI-01")["decision"] = "BLOCK"
        d["rules"] = [r for r in d["rules"] if r["rule_id"] != "DI-02"]
        d["decision_priority"] = ["FLAG", "BLOCK", "PASS"]
    res, _ = gate_independent(_ir(golden.POLICY_A), _edit(golden.POLICY_A, change))
    text = " | ".join(res.problems)
    assert "DI-01: decision differs" in text
    assert "DI-02" in text and "no rule" in text
    assert "decision priority differs" in text


def test_compare_counts_every_combination():
    res = compare(_ir(golden.POLICY_A), _ir(golden.POLICY_A))
    assert res.compared == len(golden.POLICY_A["rules"]) and res.combinations > res.compared


# ---------------------------------------------------------------------------- check model: trusted only, batched
def test_check_never_falls_back_to_an_untrusted_model(monkeypatch):
    from app.config import settings
    from app.llm import ChainClient, LLMUnavailable, ScriptedClient

    def fake(name):
        c = ScriptedClient(lambda *a: {"ok": name})
        c.name = name
        return c

    groq, gemini = fake("groq"), fake("gemini")
    chain = ChainClient([groq, gemini])
    trusted = f"groq:{settings.groq_verifier_model}"
    monkeypatch.setattr(type(settings), "check_models", property(lambda self: [trusted]))
    assert chain.generate_json("s", "p", model="verifier") == {"ok": "groq"}

    def down(*a, **k):
        raise LLMUnavailable("rate limited")

    groq.generate_json = down
    with pytest.raises(LLMUnavailable):
        chain.generate_json("s", "p", model="verifier")
    assert gemini.calls == []  # Gemini (Flash-Lite as configured) is never asked to check
    assert chain.generate_json("s", "p") == {"ok": "gemini"}  # ordinary calls still fall back


def test_long_policy_is_checked_in_batches_and_merged():
    from app.llm import ScriptedClient
    from app.policy.extract import extract_check
    from app.policy.mock_llm import _handler
    from app.policy.parse import parse_policy

    parsed = parse_policy("p1.pdf", POLICY_A_PDF.read_bytes())
    llm = ScriptedClient(_handler)
    check = extract_check(llm, parsed)
    assert len(llm.calls) == 2  # 29 IDs do not fit one free-tier answer
    assert "covers ONLY these IDs" in llm.calls[0][1] and "<document>" in llm.calls[0][1]
    res, _ = gate_independent(_ir(golden.POLICY_A), check)
    assert res.passed and not res.details["judgements"], res.problems


# ---------------------------------------------------------------------------- compile
def _compile_with_check(check_ir: dict):
    from app.llm import ScriptedClient
    from app.policy.compile import compile_policy
    from app.policy.mock_llm import _handler
    from app.policy.parse import parse_policy

    parsed = parse_policy("p1.pdf", POLICY_A_PDF.read_bytes())

    def handler(system, prompt, temperature):
        if CHECK_MARK in prompt:
            return copy.deepcopy(check_ir)
        return _handler(system, prompt, temperature)

    llm = ScriptedClient(handler)
    return compile_policy(parsed, llm), llm


def test_compile_does_not_publish_when_readings_differ():
    wrong = copy.deepcopy(golden.POLICY_A)
    _rule(wrong, "LK-01")["all_of"] = [["full_name"], ["phone_number"]]
    res, llm = _compile_with_check(wrong)
    assert not res.published and res.attempts == 2
    g3 = next(g for g in res.gates if g.gate.startswith("3"))
    assert not g3.passed and any("LK-01" in p for p in g3.problems)
    checks = [p for _, p in llm.calls if CHECK_MARK in p]
    assert len(checks) == 2  # one batched check reading, reused by the second attempt


def test_compile_publishes_broader_reading_and_records_it():
    broader = copy.deepcopy(golden.POLICY_A)
    _rule(broader, "DI-04")["all_of"] = [["home_address", "postcode"]]
    res, _ = _compile_with_check(broader)
    assert res.published, res.error
    assert [j["rule_id"] for j in res.judgements] == ["DI-04"]
    assert _logic(res.ir, "DI-04") == [["POSTAL_ADDRESS", "POSTCODE"]]


def test_typed_element_is_broader_than_its_column_only_reading():
    """A column-only supervisor_name read as any person's name (it still matches the supervisor_name column too).
    That reading contains the column-only one, so it is a judgement (keep the broader FLAG trigger), not a failure."""
    def typed(d):
        for e in d["elements"]:
            if e["id"] == "supervisor_name":
                e["entity_types"] = ["PERSON_NAME"]
    res, out = gate_independent(_edit(golden.POLICY_B, typed), _ir(golden.POLICY_B))
    assert res.passed, res.problems
    j = res.details["judgements"]
    assert [x["rule_id"] for x in j] == ["HQ-03"] and j[0]["kept"] == "broader"


# ---------------------------------------------------------------------------- safeguards on automatic judgements
def _timestamp_as_dob(keep_field_name: bool):
    """A real extraction error seen during development: a transaction timestamp read as a date of birth.
    Here: HQ-04's visit_timestamp."""
    def edit(d):
        for e in d["elements"]:
            if e["id"] == "visit_timestamp":
                e["entity_types"] = ["DATE_OF_BIRTH"]
                if not keep_field_name:
                    e.update(label="Date of birth", field_aliases=["date_of_birth", "dob"])
    return edit


@pytest.mark.parametrize("keep_field_name", [True, False], ids=["typed-but-kept-column", "replaced"])
def test_timestamp_read_as_dob_still_fails(keep_field_name):
    """A wrong detector type is a different reading, never an accepted 'broader' one, even when the element
    still carries the visit_timestamp column name."""
    main = _edit(golden.POLICY_B, _timestamp_as_dob(keep_field_name))
    res, out = gate_independent(main, _ir(golden.POLICY_B))
    assert not res.passed
    assert any(p.startswith("HQ-04") for p in res.problems), res.problems
    assert not any(j["rule_id"] == "HQ-04" for j in res.details["judgements"])


def test_combination_rule_losing_an_and_condition_fails():
    """LK-02 is name AND (address OR postcode); a reading without the name is broader but a different rule."""
    check = _edit(golden.POLICY_A, lambda d: _rule(d, "LK-02").update(all_of=[["home_address", "postcode"]]))
    res, _ = gate_independent(_ir(golden.POLICY_A), check)
    assert not res.passed
    assert any(p.startswith("LK-02") and "drops a combination condition" in p for p in res.problems)


def test_too_many_judgements_fail_the_gate():
    """An extractor that keeps over-broadening must not publish behind a stack of judgement boxes."""
    def broaden(d):
        n = 0
        for r in d["rules"]:
            if r["category"] == "PII" and len(r["all_of"]) == 1 and "postcode" not in r["all_of"][0] and n < 5:
                r["all_of"] = [r["all_of"][0] + ["postcode"]]
                n += 1
    main = _ir(golden.POLICY_B)
    res, out = gate_independent(main, _edit(golden.POLICY_B, broaden))
    assert len(res.details["judgements"]) == 5
    assert not res.passed and any("needed an automatic judgement" in p and "at most 4" in p for p in res.problems)
    assert out.rules == main.rules  # nothing adopted when the gate fails


def test_failures_are_typed_so_a_disagreement_and_the_cap_can_be_told_apart():
    """A run can fail on a disagreement AND on the cap at once; both reasons must be recorded separately."""
    def both(d):
        _timestamp_as_dob(True)(d)
        n = 0
        for r in d["rules"]:
            if r["category"] == "PII" and len(r["all_of"]) == 1 and "postcode" not in r["all_of"][0] and n < 5:
                r["all_of"] = [r["all_of"][0] + ["postcode"]]
                n += 1
    res, _ = gate_independent(_edit(golden.POLICY_B, both), _ir(golden.POLICY_B))
    kinds = {(f["kind"], f["rule_id"]) for f in res.details["reasons"]}
    assert ("disagreement", "HQ-04") in kinds
    assert ("judgement_cap", "") in kinds
    assert len(res.details["reasons"]) == len(res.problems)


def test_failure_logging_handles_every_gate(caplog):
    """Gate 4 keeps failed test records under its own key; logging every reason must not trip over them."""
    import logging

    from app.llm import ScriptedClient
    from app.policy.compile import compile_policy
    from app.policy.mock_llm import _handler
    from app.policy.parse import parse_policy

    def handler(system, prompt, temperature):
        if system.startswith("You write test records"):
            return {"tests": [{"rule_id": "DI-01", "should_fire": True, "record": {"product": "x"}, "why": "bad"}]}
        return _handler(system, prompt, temperature)

    caplog.set_level(logging.INFO, logger="app.policy.compile")
    res = compile_policy(parse_policy("p1.pdf", POLICY_A_PDF.read_bytes()), ScriptedClient(handler))
    assert not res.published
    assert any("gate 4" in r.getMessage() and "FAILED" in r.getMessage() for r in caplog.records)


def test_loose_label_words_do_not_merge_concepts():
    """'Location history' and 'Work location' share a word but are different column-only concepts."""
    from app.policy.equivalence import build_atoms

    def loc(d):
        d["elements"].append({"id": "work_location", "label": "Work location", "field_aliases": ["work_location"]})
    a, b = _edit(golden.POLICY_B, loc), _edit(golden.POLICY_B, loc)
    atoms = build_atoms(a, b)
    assert atoms.of[("a", "location_history")] != atoms.of[("b", "work_location")]
    assert atoms.of[("a", "location_history")] == atoms.of[("b", "location_history")]
    assert atoms.of[("a", "work_location")] == atoms.of[("b", "work_location")]


def test_completed_check_batches_are_reused(tmp_path, monkeypatch):
    """After a rate limit, a retry only runs the batches that did not finish."""
    from app.config import settings
    from app.llm import LLMUnavailable, ScriptedClient
    from app.policy.extract import extract_check
    from app.policy.mock_llm import _handler
    from app.policy.parse import parse_policy

    monkeypatch.setattr("app.policy.extract._cache_dir", lambda: tmp_path / "check_cache")
    parsed = parse_policy("p1.pdf", POLICY_A_PDF.read_bytes())
    calls = {"n": 0}

    def handler(system, prompt, temperature):
        calls["n"] += 1
        if calls["n"] == 2:
            raise LLMUnavailable("rate limited")
        return _handler(system, prompt, temperature)

    llm = ScriptedClient(handler)
    llm.name = "groq"  # behave like a real provider, so the cache is used
    with pytest.raises(LLMUnavailable):
        extract_check(llm, parsed)
    assert len(list((tmp_path / "check_cache").glob("*.json"))) == 1
    calls["n"] = 10
    extract_check(llm, parsed)
    assert calls["n"] == 11  # only batch 2 was asked again


# ---------------------------------------------------------------------------- extraction cache, second provider
def test_valid_extraction_is_reused_and_invalid_is_not(tmp_path, monkeypatch):
    from app.llm import ScriptedClient
    from app.policy.extract import ExtractionError, extract_once
    from app.policy.mock_llm import _handler
    from app.policy.parse import parse_policy

    monkeypatch.setattr("app.policy.extract._extract_cache_dir", lambda: tmp_path / "extract_cache")
    parsed = parse_policy("p1.pdf", POLICY_A_PDF.read_bytes())
    llm = ScriptedClient(_handler)
    llm.name = "groq"  # behave like a real provider, so the cache is used
    first = extract_once(llm, parsed, 0)
    again = extract_once(llm, parsed, 0)
    assert len(llm.calls) == 1 and again == first  # same prompt and temperature: no second call
    extract_once(llm, parsed, 1)
    assert len(llm.calls) == 2  # another variant is a different run
    extract_once(llm, parsed, 0, feedback="HQ-04 is wrong")
    assert len(llm.calls) == 3  # feedback changes the prompt

    bad = ScriptedClient(lambda *a: {"rules": "not a list"})
    bad.name = "groq"
    monkeypatch.setattr("app.policy.extract._extract_cache_dir", lambda: tmp_path / "bad_cache")
    with pytest.raises(ExtractionError):
        extract_once(bad, parsed, 0)
    assert not list((tmp_path / "bad_cache").glob("*.json"))


def test_extraction_cache_is_off_for_mock_and_when_disabled(tmp_path, monkeypatch):
    import dataclasses

    from app.config import settings
    from app.llm import ScriptedClient
    from app.policy import extract

    monkeypatch.setattr("app.policy.extract._extract_cache_dir", lambda: tmp_path / "c")
    assert extract._extract_cache_path(ScriptedClient(lambda *a: {}), "p", 0.0) is None  # name "mock"
    off = dataclasses.replace(settings, extract_cache=False)
    monkeypatch.setattr("app.config.settings", off)
    real = ScriptedClient(lambda *a: {})
    real.name = "groq"
    assert extract._extract_cache_path(real, "p", 0.0) is None


def test_cerebras_is_trusted_for_checks_only_with_a_key():
    import dataclasses

    from app.config import settings

    without = dataclasses.replace(settings, cerebras_api_key="", check_models_env="")
    with_key = dataclasses.replace(settings, cerebras_api_key="k", check_models_env="")
    assert not any(m.startswith("cerebras:") for m in without.check_models)
    assert f"cerebras:{settings.cerebras_verifier_model}" in with_key.check_models
    assert with_key.check_models[0].startswith("groq:")  # Groq stays first


def test_openai_compatible_client_uses_its_own_check_model_and_budget():
    import httpx

    from app.llm import OpenAICompatClient

    sent = []

    def reply(request):
        sent.append(__import__("json").loads(request.content))
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": '{"ok": 1}'}}]})

    c = OpenAICompatClient("cerebras", "https://example.invalid/v1", "k", ["gpt-oss-120b", "qwen-3.8-27b"],
                           verifier_model="qwen-3.8-27b", tpm=30000)
    c._http = httpx.Client(transport=httpx.MockTransport(reply))
    assert c.generate_json("s", "p", model="verifier") == {"ok": 1}
    assert sent[-1]["model"] == "qwen-3.8-27b"
    c.generate_json("s", "p")
    assert sent[-1]["model"] == "gpt-oss-120b" and sent[-1]["reasoning_effort"] == "low"
    assert sent[-1]["max_completion_tokens"] == 16384  # 30k budget: capped answer size, not the 8k Groq limit


# ---------------------------------------------------------------------------- set-aside IDs must exist in the document
def test_invented_set_aside_ids_are_dropped_by_the_vote_and_failed_by_gate_1():
    from app.policy.extract import vote
    from app.policy.gates import expected_ids, gate_structure
    from app.policy.parse import parse_policy

    parsed = parse_policy("p1.pdf", POLICY_A_PDF.read_bytes())
    good = _ir(golden.POLICY_A)
    confused = _ir(golden.POLICY_A).model_copy(update={"ignored_ids": good.ignored_ids + ["R-01", "R-02"]})
    ir, rep = vote([good, confused, good], set(parsed.source_ids), expected_ids(parsed))
    assert ir.ignored_ids == sorted(good.ignored_ids) and rep.dropped_ignored == ["R-01", "R-02"]
    assert gate_structure(ir, parsed).passed

    res = gate_structure(confused, parsed)  # reaching gate 1 any other way still fails
    assert not res.passed and any("R-01, R-02" in p for p in res.problems)
