"""Policy compilation: parse -> extract x N -> vote -> gates -> publish (or keep the last good version)."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Callable

from ..config import settings
from ..llm import LLMClient, LLMError, LLMUnavailable
from .extract import ExtractionError, extract_check, extract_once, vote
from .gates import GateResult, expected_ids, gate_behaviour, gate_independent, gate_structure, run_tests_with_engine
from .parse import ParsedPolicy
from .schema import PolicyIR

log = logging.getLogger(__name__)


@dataclass
class CompileResult:
    published: bool
    ir: PolicyIR | None
    gates: list[GateResult] = field(default_factory=list)
    attempts: int = 0
    error: str = ""
    vote: dict = field(default_factory=dict)

    @property
    def judgements(self) -> list[dict]:
        """Ambiguities the gates resolved automatically (shown in the UI and written to the audit log)."""
        return [j for g in self.gates for j in g.details.get("judgements", [])]


def _agreement_gate(rep, runs_ok: int) -> GateResult:
    ok = runs_ok >= 2
    notes = []
    for rid in rep.majority:
        notes.append(f"{rid}: runs disagreed, majority reading kept")
    for rid in rep.resolved_strict:
        notes.append(f"{rid}: no majority, strictest reading kept")
    for rid in rep.dropped:
        notes.append(f"{rid}: seen in a minority of runs and not in the document, dropped")
    if rep.dropped_ignored:
        notes.append("Set-aside IDs not in the document, dropped: " + ", ".join(rep.dropped_ignored))
    return GateResult(
        gate="2 · Agreement",
        passed=ok,
        summary=(f"{runs_ok} extraction runs · {len(rep.unanimous)} rules identical in every run · "
                 f"{len(rep.majority)} by majority · {len(rep.resolved_strict)} resolved to the stricter reading"),
        problems=[] if ok else [f"Only {runs_ok} extraction run(s) succeeded; at least 2 are needed to compare"],
        warnings=notes,
        details={"disagreements": rep.disagreements},
    )


def compile_policy(
    parsed: ParsedPolicy,
    llm: LLMClient,
    progress: Callable[[float, str], None] = lambda p, m: None,
    max_attempts: int = 2,
) -> CompileResult:
    try:
        return _compile(parsed, llm, progress, max_attempts)
    except LLMUnavailable as e:
        progress(1.0, "LLM unavailable")
        return CompileResult(published=False, ir=None, error=f"LLM unavailable, nothing was published: {e}")


def _compile(parsed, llm, progress, max_attempts) -> CompileResult:
    feedback = ""
    check: PolicyIR | None = None
    result = CompileResult(published=False, ir=None)
    n_runs = max(1, settings.extraction_runs)
    for attempt in range(1, max_attempts + 1):
        result.attempts = attempt
        base = (attempt - 1) / max_attempts
        span = 1 / max_attempts

        # Stage 02: independent extraction runs
        irs: list[PolicyIR] = []
        errors: list[str] = []
        for i in range(n_runs):
            progress(base + span * (0.05 + 0.5 * i / n_runs), f"Extracting rules (run {i + 1} of {n_runs})")
            try:
                irs.append(extract_once(llm, parsed, i, feedback))
            except LLMUnavailable:
                if len(irs) < 2:
                    raise
                break  # enough runs to vote; carry on with what we have
            except (ExtractionError, LLMError) as e:
                errors.append(str(e))
        if not irs:
            result.error = "Every extraction run failed: " + " | ".join(errors)[:1500]
            feedback = result.error
            continue

        ir, rep = vote(irs, set(parsed.source_ids), expected_ids(parsed))
        result.vote = {"unanimous": rep.unanimous, "majority": rep.majority, "strict": rep.resolved_strict, "dropped": rep.dropped,
                       "dropped_ignored": rep.dropped_ignored}
        gates = [gate_structure(ir, parsed), _agreement_gate(rep, len(irs))]

        progress(base + span * 0.65, "Gate 3: independent extraction by a second model")
        try:
            if check is None:  # it never sees the first model's output or feedback, so one reading serves every attempt
                check = extract_check(llm, parsed)
            g3, resolved = gate_independent(ir, check)
            gates.append(g3)
            if resolved is not ir:  # an ambiguous rule took the check model's reading: re-run the structure checks
                ir = resolved
                gates[0] = gate_structure(ir, parsed)
        except LLMUnavailable:
            raise
        except (ExtractionError, LLMError) as e:
            gates.append(GateResult("3 · Independent check", False, "The check model's extraction failed", [str(e)[:300]]))

        progress(base + span * 0.8, "Gate 4: behaviour tests")
        g4 = None
        for _ in range(2):  # generated tests can be noisy: one fresh set before blaming the rules
            try:
                g4 = gate_behaviour(ir, llm, run_tests_with_engine)
            except LLMUnavailable:
                raise
            except LLMError as e:
                g4 = GateResult("4 · Behaviour tests", False, "Test generation failed", [str(e)[:300]])
            if g4.passed:
                break
        gates.append(g4)

        result.ir, result.gates = ir, gates
        if all(g.passed for g in gates):
            result.published = True
            result.error = ""
            progress(1.0, "All gates passed")
            return result

        failed = [p for g in gates if not g.passed for p in g.problems]
        for g in gates:  # every reason on its own line, typed where the gate gives a type
            if g.passed:
                continue
            typed = g.details.get("reasons") or [{"kind": "problem", "text": p} for p in g.problems]
            for f in typed:
                log.info("attempt %s · gate %s FAILED · %s · %s", attempt, g.gate, f.get("kind", "problem"), f.get("text", f))
            for j in g.details.get("judgements", []):
                log.info("attempt %s · gate %s · judgement (not adopted, gate failed) · %s", attempt, g.gate, j["text"])
        feedback = "\n".join(f"- {p}" for p in failed[:30])
        result.error = "Gates failed: " + "; ".join(failed)[:1500]
        log.info("attempt %s failed gates: %s", attempt, result.error)
    progress(1.0, "Gates failed; previous rule set stays active")
    return result
