# Held-out policy set: protocol

The three example policies in `samples/policies/` were written for this project, and the product was developed
against them, so scores on them are not an unseen test. This folder defines a held-out set that is **never tuned against**. The rules below are agreed
before anyone runs a model on these policies.

## Rules

1. **Real and public.** Each policy is a real, publicly published document. `SOURCES.md` records its URL, the date
   it was downloaded, and its licence or copyright status. Documents that may not be redistributed are kept in
   `datasets/raw/heldout/` (not committed); only their source details are committed.
2. **Covers what is hard.** The set includes at least:
   * one table-format policy (e.g. a university data classification standard),
   * one prose policy,
   * one policy with combination rules ("name in combination with ...") or qualifier rules ("where linkable").
3. **Hand-checked rules first, then frozen.** For each policy, the expected rule set is written by hand **before any
   model is run on it**, ideally by a teammate, or at least checked by one. The file is then frozen: its git commit
   is recorded in `SOURCES.md`, and it is not edited after model results are seen. A genuine mistake found later is
   fixed in a new, separately dated file, and the README reports both scores.
4. **Never tuned against.** No prompt, vocabulary (`backend/app/policy/vocab.py`), detector or gate change may be
   made because of results on these policies. If one is made anyway, the README says so, next to the scores, with
   the date and the change, and the affected policy no longer counts as held out.
5. **Decisions agreed up front.** These policies use their own outcomes (protection levels, "notify", "restricted").
   How each outcome maps to PASS / FLAG / BLOCK is written into the hand-checked rule set before any model runs.
6. **Vocabulary decided up front.** Identifier types the product does not have yet (e.g. US Social Security number)
   are either added to the product **before** the first held-out run, or the policies are scored as they are, and
   missing types are reported as coverage failures. Which of the two was chosen is recorded here.

## Decisions (fill in before the first run)

* Policies chosen: _not yet_
* Hand-checked by: _not yet_
* Frozen at commit: _not yet_
* Outcome mapping: _not yet_
* Missing identifier types: _not yet decided (add before the first run, or report as coverage failures)_
