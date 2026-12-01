"""Compile the example policies with the configured LLM and compare against the hand-checked rule sets.

    uv run python scripts/eval_extraction.py            # all three example policies
    uv run python scripts/eval_extraction.py A          # just policy A
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import logging  # noqa: E402

from app.llm import get_llm  # noqa: E402
from app.policy.compile import compile_policy  # noqa: E402
from app.policy.extract import _rule_sig  # noqa: E402
from app.policy.golden import golden_for_text  # noqa: E402
from app.policy.parse import parse_policy  # noqa: E402

SAMPLES = Path(__file__).resolve().parents[2] / "samples" / "policies"


PDF = {"A": "policy_a_table.pdf", "B": "policy_b_prose.pdf", "C": "policy_c_conditional.pdf"}


def main(which: list[str]) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    for n in ("httpx", "httpx2", "google_genai"):
        logging.getLogger(n).setLevel(logging.WARNING)
    llm = get_llm()
    out = {}
    for n in which:
        path = SAMPLES / PDF[n]
        parsed = parse_policy(path.name, path.read_bytes())
        t0 = time.time()
        res = compile_policy(parsed, llm, progress=lambda p, m: print(f"  [{n}] {p:4.0%} {m}", flush=True))
        gold = golden_for_text(parsed.text)
        if res.ir:  # keep the candidate rule set and gate details for later analysis (data/ is not committed)
            out_dir = Path(__file__).resolve().parents[1] / "data" / "eval_logs"
            out_dir.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y-%m-%d_%H%M")
            (out_dir / f"{stamp}_policy{n}_ruleset.json").write_text(json.dumps({
                "published": res.published, "ir": json.loads(res.ir.model_dump_json()),
                "gates": [g.to_dict() for g in res.gates]}, indent=1), encoding="utf-8")
        print(f"\n=== policy {n}: published={res.published} attempts={res.attempts} ({time.time() - t0:.0f}s)")
        for g in res.gates:
            print(f"  {'PASS' if g.passed else 'FAIL'} {g.gate}: {g.summary}")
            for f in g.details.get("reasons") or [{"kind": "problem", "text": p} for p in g.problems]:
                print(f"       FAIL [{f.get('kind', 'problem')}] {f.get('text', f)}")  # every reason, typed
            for j in g.details.get("judgements", []):
                print(f"       judgement ({'adopted' if g.passed else 'not adopted: gate failed'}): {j['text']}")
            for w in g.warnings:
                if not any(w == j["text"] for j in g.details.get("judgements", [])):
                    print(f"       note: {w[:300]}")
        if res.ir and gold:
            g_rules = {r.rule_id: r for r in gold.rules}
            x_rules = {r.rule_id: r for r in res.ir.rules}
            ge, xe = gold.element_map(), res.ir.element_map()
            exact = [rid for rid in g_rules if rid in x_rules and _rule_sig(g_rules[rid], ge) == _rule_sig(x_rules[rid], xe)]
            dec = [rid for rid in g_rules if rid in x_rules and g_rules[rid].decision == x_rules[rid].decision]
            print(f"  golden: {len(exact)}/{len(g_rules)} rules identical in logic, {len(dec)}/{len(g_rules)} same decision")
            for rid in g_rules:
                if rid not in x_rules:
                    print(f"       missing {rid}")
                elif rid not in exact:
                    def d(r, els):
                        return r.decision + " " + " AND ".join("(" + "|".join(sorted(t.value for e in c for t in els[e].entity_types) or c) + ")" for c in r.all_of)
                    print(f"       {rid}: gold {d(g_rules[rid], ge)}  vs  got {d(x_rules[rid], xe)}")
            from app.policy.equivalence import compare

            eq = compare(gold, res.ir)
            print(f"  golden, exact comparison: {len(eq.identical)}/{len(g_rules)} rules give the same result "
                  "on every combination of data")
            for dd in eq.diffs:
                print(f"       {dd.rule_id}: {dd.problem}")
            out[n] = {"published": res.published, "identical": len(exact), "equivalent": len(eq.identical),
                      "total": len(g_rules)}
    print(json.dumps(out))


if __name__ == "__main__":
    main([a.upper() for a in sys.argv[1:]] or ["A", "B", "C"])
