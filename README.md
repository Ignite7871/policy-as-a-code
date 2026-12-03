# Policy-as-Code: verified PII rules for AI training data

[![CI](https://github.com/Ignite7871/policy-as-a-code/actions/workflows/ci.yml/badge.svg)](https://github.com/Ignite7871/policy-as-a-code/actions/workflows/ci.yml)
[![Live demo](https://img.shields.io/badge/live%20demo-vercel.app-2ea44f)](https://policy-as-a-code.vercel.app)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue)](LICENSE)

**Live demo:** https://policy-as-a-code.vercel.app (start with the *How it works* tab). Every visitor gets a private
workspace automatically: no sign-up, and no one else sees what you upload.

Organisations write their rules for personal data in AI training sets as prose: *"block any record that holds a
bank account number OR a sort code OR a card number"*. This project turns such a policy document (PDF, Word, or even
a phone photo) into executable rules with an LLM, **proves the translation kept the policy's meaning**, and then
scans datasets record by record: **PASS**, **FLAG** (fixed automatically) or **BLOCK**, with an approved dataset and
an audit trail at the end. No step waits for a person.

## The problem it solves

LLMs are good at reading policies and quietly bad at keeping their logic. Typical failures: *"bank account OR sort
code OR card number"* becomes **AND**, so a record holding only a card number passes a rule that should block it; a
`visit_timestamp` column is read as a *date of birth*; and running the same extraction twice gives different rules.
An LLM asked to *judge* the output ("does this look right?") lets such errors through.

So the pipeline doesn't trust any single LLM answer. Four automated gates must pass before a rule set is published:

```mermaid
flowchart LR
    A[Policy document<br/>PDF / DOCX / image] --> B[Parse + OCR]
    B --> C[LLM extracts typed rules<br/>3 independent runs]
    C --> G1{Gate 1<br/>structure +<br/>detector coverage}
    G1 --> G2{Gate 2<br/>runs agree<br/>majority vote}
    G2 --> G3{Gate 3<br/>second model family<br/>extracts independently;<br/>logic compared on every<br/>input combination}
    G3 --> G4{Gate 4<br/>behaviour tests<br/>from the source text}
    G4 -->|all pass| P[Publish rule set vN]
    G1 & G2 & G3 & G4 -->|any fails| K[Keep last good version]
    D[Dataset<br/>CSV / XLSX / Parquet] --> S[Detect PII<br/>regex, checksums, NER]
    P --> E[Deterministic evaluation]
    S --> E
    E --> R[PASS / FLAG / BLOCK<br/>+ auto-remediation<br/>+ append-only audit log]
```

Gate 3 is the core idea. Rules are typed (`all_of` = AND of OR-clauses), so instead of asking a model whether two
rule sets "look the same", the system checks them **exactly** over every combination of data types and reports a
counterexample: *"with only sort code present, the main reading fires but the check model's does not."*

## Results at a glance

All dataset evaluation uses **real, publicly released datasets**; no synthetic data. The policies are three
fictional example policies written for this project (below).

| What was measured | Result |
|---|---|
| LLM rule extraction vs hand-checked rules (3 example policies, 62 rules, one run each) | 59/62 identical. C published with all gates passing; A and B were refused by a gate (A: a scanner limit on column-only concepts; B: the models disagreed on one rule). Gate 3 also caught the check model reading 3 OR lists as AND ([details](#llm-extraction-on-the-example-policies)) |
| Record decisions on Titanic, UCI Adult, UCI Diabetes (151,917 real records) | 100% correct under all 3 example policies, under 1 s per scan |
| Person names in real court judgments (TAB, dev split never used for tuning) | 93.7% of mentions found; 7.3% still readable after redaction |
| Same data + same rule version | Same verdicts every time (evaluation is deterministic; the LLM only sees policy text) |
| Workspaces | Each visitor's policies, scans, exceptions and audit log are private (tested: another user gets 404 on every id) |
| Test suite | 66 offline tests (mock LLM), run on every push by CI |

**Honest limits** (details further down): the example policies were written alongside the product, so they are not
an unseen test set (a held-out protocol is in [`samples/heldout/PROTOCOL.md`](samples/heldout/PROTOCOL.md)). Gate 3
cannot catch a mistake that both models make the same way. The shared free LLM tier allows only a few policy compiles
a day (visitors can add their own free keys to lift that), though scans use no LLM at all.

## Screenshots

**A scan result:** every record gets PASS, FLAG (fixed automatically) or BLOCK, with the rule that fired and why.

![Scan result: 276 court-judgment paragraphs, 147 PASS, 87 FLAG (85 fixed automatically), 42 BLOCK](docs/screenshots/scan-result.png)

**Scan history** across the real public datasets, and **policies** with their published, versioned rule sets:

![Scan history: Titanic, UCI Adult, UCI Diabetes and court-judgment paragraphs scanned under one policy](docs/screenshots/scans.png)

![Policies page: three example policies and their published rule sets](docs/screenshots/policies.png)

## Try it in two minutes

1. Open the [live demo](https://policy-as-a-code.vercel.app). Your browser gets its own empty, private workspace.
2. **Policies**: click **Add** on an example policy (instant, hand-checked rules), or download its PDF and upload it to
   watch the LLM extraction and the four gates run. Uploads share a small free LLM quota; to skip it, paste a free
   [Groq key](https://console.groq.com/keys) into the **Your own Groq API key** field under the upload box.
3. **How it works**: start a live scan of a real public dataset and follow it through the system, with the audit
   feed and the API calls shown as they happen.
4. **Scans**: open the result: per-record verdicts, which rule fired and why, and downloads of the approved dataset,
   the evidence file and the manifest.
5. **Audit log**: every action in your workspace, append-only (the database rejects updates and deletes), with no
   raw PII stored.

## The example policies

Three fictional policies, written for this project and labelled as such on every page
(`backend/scripts/make_sample_policies.py` writes the PDFs to `samples/policies/`). Each uses a different layout,
because the layout is part of what the extractor has to cope with. Their content follows public law and guidance.

| Policy | Layout | Based on | Rules | Also tests |
|---|---|---|---:|---|
| A. Training Data Privacy Standard | tables | UK GDPR Art. 4(1) identifiers, Art. 9 and 10 special categories | 23 | OR lists, combinations, free text, 6 governance items that are not data rules |
| B. Health Research Data Release Policy | prose paragraphs | HIPAA Safe Harbor identifiers; date of birth + postcode + gender | 23 | column-only concepts, a timestamp next to a date of birth, "two or more identifiers" in free text |
| C. Customer Analytics Data Rules | numbered IF/THEN lines, no rule IDs | the same categories with different priorities | 16 | rules named by number, non-rule lines, stricter decisions (a full name is BLOCK) |

Their hand-checked rule sets are in `backend/app/policy/golden.py`. They are used for regression tests, for scoring
the LLM extraction, for expected decisions on the real datasets, for the offline mock LLM, and for the **Add**
button, which publishes an example without an LLM (marked "hand-checked example rule set, no LLM used").

## Tech stack

FastAPI · Polars · spaCy · RapidOCR · React + TypeScript (Vite) · Postgres + Auth + object storage (Supabase) ·
Docker · Render (API) · Vercel (web app). LLMs: gpt-oss-120b (extraction) and Qwen 3.8 27B (independent check) on
Groq, Gemini as a backup when run locally.

---

# Technical details

## Run it locally (Windows)

```powershell
cd product
.\start.ps1          # builds the frontend, serves everything at http://localhost:8000
# or, for development with hot reload:
.\start-dev.ps1      # backend :8000 (API docs at /docs), frontend :5173
```

Needs Python 3.12 with [uv](https://docs.astral.sh/uv/) and Node 20+. Settings live in
`backend/.env` (see `backend/.env.example`). Never commit `.env`. Without Supabase settings, everything runs in
one shared local workspace with SQLite and local files.

Tests (offline, no API key needed): `cd backend; uv run pytest`

## How it works

```
POLICY (rarely)                                      DATASET (every scan)
PDF/DOCX/image ─▶ parse (OCR) ─▶ LLM rules ×3 ─▶ vote  CSV/XLSX/Parquet ─▶ profile columns
                 ─▶ 4 automated gates ─▶ publish v N              ─▶ detect PII (regex, checksums,
                      (fail ⇒ last good version stays)               keyword lists, spaCy names)
                                   │                               ─▶ evaluate rules as code
                                   └───── verified rule set ──────▶ ─▶ remediate FLAG, re-scan
                                                                   ─▶ approved data + evidence
```

* **Policies can be PDF, Word, text, or a photo/scan** (PNG, JPG, WEBP, TIFF, or a scanned PDF with no text layer).
  Images are read with OCR (RapidOCR) on this server, not by the LLM, so the text the gates check against is
  exactly what is on the page.
* **The LLM only ever sees policy text.** Dataset records are processed on this server only.
* **Rules are typed** (`all_of` = AND of OR-clauses), so "card OR sort code" can't silently become AND.
* **Four gates replace a human reviewer:**
  1. **Structure and detector coverage:** every rule ID in the document is accounted for, and source text is checked
     against the document. Every part of every rule must be findable by some detector: publishing fails if a rule's
     text names a data type (say, "sort code") that none of its elements can detect, or if an element can never match
     (for example, free text that must hold 3 kinds of identifier when only 2 of its kinds can be detected).
  2. **Agreement:** three extraction runs must agree. A majority wins; otherwise the stricter reading is kept and logged.
  3. **Independent check:** a second model from a different family extracts the rules on its own, into the same
     format. The two rule sets are then compared on every combination of data types, so "any of" vs "all of" is
     caught exactly, with a counterexample ("with only sort code present, the rules fire but the check model's
     reading does not"). Decision priority and the default decision must match too. Long policies are checked in
     batches of rule IDs (each batch sees the whole document) so every answer fits Groq's free per-minute limit.
     * **When the policy is ambiguous:** if one reading is *proven* (on every combination) to contain the other, the
       safe one is published: the broader reading for FLAG and BLOCK rules (a broader trigger can never downgrade a
       BLOCK, because BLOCK ranks higher), the narrower one for anything that leads to PASS. This is recorded as a
       judgement in the audit log and the scan manifest, and shown on the policy page, e.g. *"DI-04 published with
       the broader reading (home address OR postcode): with only postcode present, the rule fires."* If the policy's
       priority order could let a broader trigger lower a decision, or the readings differ both ways, the gate fails.
       Limits, so "broader is safe" can't become a loophole: a combination rule that would lose an AND condition
       fails; more judgements than 15% of the rules fails the whole gate; and a typed element only counts as broader
       than a column if that column's name fits the type ("supervisor_name" fits a person's name; "visit_timestamp"
       never fits a date of birth). Every failure reason is logged with its type (`disagreement`, `judgement_cap`,
       `combination_condition_dropped`, ...).
     * **No weaker fallback:** only models listed in `CHECK_MODELS` (default: Qwen on Groq) may run the check. If none
       is available, the gate fails and nothing is published. A weaker model that repeats the main extractor's
       mistake would agree with it, which is worse than no check.
  4. **Behaviour tests:** example records written from the source text alone must get the expected result.
* **Evaluation is deterministic:** the same data and rule version always give the same verdict.
* **Exceptions** are granted outside the product (for example by a data protection officer), recorded in the
  exception register, and checked automatically on every scan.
* **The audit log is append-only:** the database rejects updates and deletes, and it never stores raw PII values.

## Private workspaces

* The web app signs each browser in to Supabase **anonymously** (no form, no email) and sends the access token with
  every API call. The API verifies it with the project's published signing keys (or `SUPABASE_JWT_SECRET` for
  projects on the legacy shared secret) and uses the user id as the workspace.
* Every policy, scan, exception and audit event carries its workspace (`owner_id`), and every query is filtered by
  it. Asking for another workspace's policy, scan, record or file returns 404, the same as an id that doesn't exist.
* The database tables have row-level security switched on with no policies, so the public Supabase key in the web
  app cannot read them directly; all data goes through the API. The file bucket is private.
* The workspace lives in the browser's storage: clearing the site's data starts a new, empty workspace.
* Free LLM capacity is shared, so each workspace may upload `POLICY_UPLOADS_PER_DAY` policies a day (default 3).
  Adding an example uses no LLM and doesn't count.
* **Own API key:** a visitor can instead compile on their own free Groq key (Groq, because Gate 3's trusted check
  model runs there). The key stays in the browser's local storage and is sent only with policy uploads, as the
  `X-Groq-Key` header. The server checks it with one model-list call, uses it for that upload only, and never stores
  it: it is blanked out of error messages and of every server log line while the job runs. Such uploads don't count
  toward the daily limit (`tests/test_own_keys.py`). The API also accepts an optional `X-Gemini-Key` backup, but the
  web app doesn't offer it, because Gemini refuses calls from the live server's region (see below).
* With `AUTH=none` (the default without `SUPABASE_URL`), everyone shares the workspace `local`.

## Layout

| Path | What |
|---|---|
| `backend/app/policy/` | parsing, LLM extraction, voting, gates, hand-checked rule sets of the example policies |
| `backend/app/detect/` | column profiling, regex/checksum/lexicon detectors, spaCy NER |
| `backend/app/engine/` | rule evaluation, exceptions, explanations, remediation |
| `backend/app/pipeline.py` | background jobs (compile policy, scan dataset), example policies |
| `backend/app/store.py` | database (SQLite or Postgres), every query scoped to a workspace |
| `backend/app/auth.py` | verifies Supabase access tokens; the user id is the workspace |
| `backend/app/main.py` | REST API (+ serves the built frontend when it isn't hosted separately) |
| `backend/app/datasets.py` | real public datasets: sources, licences, hand column annotations, independent expected decisions |
| `backend/scripts/make_sample_policies.py` | writes the three example policy PDFs |
| `backend/scripts/eval_extraction.py` | compile the example policies with the real LLM and score against the hand-checked rules |
| `backend/scripts/eval_real_datasets.py` | score the scanner on the full real datasets (downloaded to `datasets/raw/`, not committed) |
| `frontend/` | React + TypeScript (Vite) web app |
| `samples/policies/` | the three example policy PDFs |
| `samples/datasets/` | small slices of the real datasets, with sources and licences in `SOURCES.md` |

## LLM: Groq first, Gemini as backup

`LLM_PROVIDER` is a fallback chain (default `groq,gemini`). A provider with no key, not running, or
out of quota is skipped.

**On the live demo the chain is Groq only.** It runs on Render's Singapore region, and Gemini's API answers calls
from there with "User location is not supported". The Gemini backup works when you run the app yourself from a
supported location.

* **Groq (first choice):** free hosted open-weight models. gpt-oss-120b extracts the rules, and Qwen 3.8 27B, a
  different model family, runs the independent check (Gate 3).
* **Gemini free tier:** each model allows only about **20 requests a day**, and `GEMINI_MODELS` lists
  models to fall back on. One policy compile uses about **5–7 requests** (3 extractions, 1 for the independent check,
  1–2 for test generation).
* **Ollama (optional, local only):** add `ollama` to the chain to run a local open-weight model on your own GPU.
  It doesn't work on Render's free servers.
* The header of the web app shows the model in use and which providers are down or out of quota.
* Scanning datasets uses **no** LLM calls, so the quota only limits how many policies can be compiled.
* `LLM_PROVIDER=mock` answers from the hand-checked rule sets of the three example policies. It's used by the tests
  and for demos when the quota is used up.

## Measured so far

**Real data only, no synthetic data.** The scanner is scored on publicly released research datasets (sources
and licences in `samples/datasets/SOURCES.md`). Expected decisions come from hand annotations of what each column
holds, taken from each dataset's documentation, and the hand-checked rule sets, computed by a separate simple
evaluator, so the scanner is never graded against itself. Run `uv run python scripts/eval_real_datasets.py`.

| Real dataset | Records | Decisions correct (policies A / B / C) | Scan time per policy |
|---|---:|---|---:|
| Titanic passenger list (real names, "Allen, Miss. Elisabeth Walton") | 1,309 | 100% / 100% / 100% | under 1 s |
| UCI Adult, 1994 US census (race, sex, occupation; `?` = missing) | 48,842 | 100% / 100% / 100% | under 1 s |
| UCI Diabetes 130-US hospitals (race, ICD-9 diagnoses, lab results) | 101,766 | 100% / 100% / 100% | under 1 s |

Free text, **TAB**: real European Court of Human Rights judgments in which annotators marked every personal
identifier. Results on both of its evaluation splits:

| TAB split | Judgments | Person mentions found | Still readable after redaction | Detected names that are real person mentions |
|---|---:|---:|---:|---:|
| test | 127 | 92.2% (883 / 958) | 6.5% | 87.6% |
| dev (never used for tuning) | 127 | 93.7% (970 / 1,035) | 7.3% | 89.3% |

Direct person identifiers (the people a judgment is about) are caught 223/226 (test) and 234/243 (dev).
What still slips through is mostly bare surnames in lists ("composed of Judges Raimondi, Nicolaou, Bianku").

Student essays, **Kaggle "The Learning Agency Lab - PII Data Detection"** (6,807 real essays; downloaded locally
with your Kaggle token, never committed or deployed). The essays are real writing, but the organisers replaced each
student's personal data with realistic stand-ins (generated in Faker formats) before release, so the names, emails
and phone numbers themselves are not real; this set is reported separately from the fully real ones above.

| Label | Annotated | Found | Still readable after redaction |
|---|---:|---:|---:|
| Student names | 1,365 | 69.7% | 35.1% |
| Personal URLs | 110 | 100% | 0% |
| Emails | 39 | 100% | 0% |
| Phone numbers | 6 | 83% | 17% |
| ID numbers (no matching type in the example policies) | 78 | 8% | 92% |

Names are the weak spot: most of the misses are a name standing alone on an essay's header line ("Khairul Rahman"
under the title), with no title or label to anchor it and too little context for the small spaCy model.

**Larger spaCy models** (`SPACY_MODEL`; measured 2026-11-26, same scanner otherwise):

| | `en_core_web_sm` (default) | `en_core_web_md` | `en_core_web_lg` |
|---|---:|---:|---:|
| Kaggle student names found / still readable | 69.7% / 35.1% | **89.0% / 15.2%** | 82.8% / 23.5% |
| Kaggle detected names that are student names | 11.5% | 24.2% | 25.2% |
| TAB names still readable (test / dev) | 6.5% / 7.3% | 4.7% / 5.7% | 4.7% / 4.8% |
| Model memory | +121 MB | +319 MB | +687 MB |
| Server memory after scanning 300 essays | 292 MB | 495 MB | – |

The medium model is the best choice where there is memory for it (about 1 GB), but it does not fit Render's free
512 MB server, which stays on the small model. To use it elsewhere: `uv pip install` the
[en_core_web_md 3.8.0 wheel](https://github.com/explosion/spacy-models/releases/download/en_core_web_md-3.8.0/en_core_web_md-3.8.0-py3-none-any.whl)
and set `SPACY_MODEL=en_core_web_md` (an unknown name falls back to the small model).

The real data found gaps that made-up data never showed, now fixed: a column called just `name` with titled names
was read as free text (147 Titanic passengers unflagged); `?` was counted as a value (42 patients wrongly treated as
having ethnicity data); titled names such as "Mr Kamil Prus" or "Ms A.M. Chisholm" were missed in text (22% of TAB
person mentions still readable after redaction, now 6.5–7.3%).

### LLM extraction on the example policies

Real LLM runs (Groq gpt-oss-120b extracting, Qwen 3.8 27B checking), scored against the hand-checked rule sets with
the exact comparison. Run `uv run python scripts/eval_extraction.py`; the free tier allows only a few runs a day, so
each line is a single run and weak evidence on its own.

| Policy | Rules | Same logic as hand-checked | Same decision | Published? | Run |
|---|---:|---:|---:|---|---|
| A (tables) | 23 | 23 | 23 | no: Gate 4 failed (see below) | 2026-12-01 |
| B (prose) | 23 | 20 | 23 | no: Gate 3 refused it (see below) | 2026-12-01 |
| C (IF/THEN) | 16 | 16 | 16 | **yes**, all four gates passed on the first attempt | 2026-12-01 |

What the policy A run showed:
* **The extraction was exact**: all 23 rules matched the hand-checked logic and decisions, and all six governance
  items (GOV-01 to GOV-06) were set aside as non-rules. Two of the three runs agreed on every rule.
* **Gate 3 caught the check model making the motivating error.** Qwen read three OR lists as AND (DI-06 passport OR
  driving licence, DI-07 bank account OR sort code OR card, DI-08 IP address OR device ID OR online ID). Because the
  OR reading is proven to contain the AND reading and these are BLOCK/FLAG rules, the gate kept the OR reading and
  recorded three judgements, instead of publishing the narrower rules.
* **Gate 4 failed, so nothing was published**, for reasons that are real limits of the scanner rather than
  extraction errors. LK-06 ("customer ID with account activity details") never fired on the LLM-written test records,
  because "account activity" is a column-only concept that matches only a column named `account_activity`, not
  `last_purchase_date` or `last_login`. Other test records expected a work email or a fax number not to count; the
  detectors find any email and any phone number. These are left as found: changing the vocabulary to pass this
  policy's tests would be tuning on the policy that is used to score it.

What the policy B run showed:
* **Gate 3 refused a rule set that was wrong**, which is its job. For HQ-07 ("location history together with a
  device ID") the two models' readings differed both ways: one read location history as GPS coordinates. Neither
  reading contains the other, so there was no safe side to choose, and nothing was published (two attempts).
* Two further rules would have needed judgements: HR-06 ("next-of-kin details") read more broadly as any person's
  name or phone number, and HQ-05 read with an email address alongside the email domain. Column-only concepts like
  these are where the models disagree most; they need concept types, which wait for the held-out policies.

Policy C (numbered IF/THEN lines, no rule IDs) went through cleanly: three identical runs, the check model agreed
on all 50 input combinations, all 48 generated behaviour tests passed, and the published rules equal the
hand-checked ones.

### Other measurements and known limits

* **What Gate 3 cannot catch:** errors both models make the same way. If gpt-oss and Qwen both read "next-of-kin
  details" as any person's name or phone, the readings agree and the gate passes. Fixing this needs data types for
  such concepts, and those wait for held-out policies.
* **Column-only concepts** (no detector type) are matched between the two readings by field names and label words.
  That is a stopgap: a bare label such as "Location" could still be joined with "Work location". The proper fix is
  to match them by type and vocabulary once concept types exist.
* All words that decide whether a column name fits a detector type live in `backend/app/policy/vocab.py`, not in
  code, so any change to them is visible in one place.
* Memory: spaCy reads text in batches of at most 30,000 characters (very long texts are split). Before, it read
  256 texts at a time, and scanning 300 long essays briefly took **3.4 GB**; it now peaks at 324 MB.
* Policy photos and scans: OCR recovers every rule ID of the example policies from page images and from image-only
  PDFs. It takes about 8 s per page on a laptop CPU and needs about 200 MB extra memory while it runs; Render's free
  server has a fraction of one CPU, so expect a few minutes for a multi-page scan there.
* Free-tier LLM capacity is the bottleneck: Groq's free tier caps tokens per minute and per hour, so expect a few
  policy compiles a day across all users, unless visitors use their own keys. Scanning datasets uses no LLM calls.

## Deploying: frontend on Vercel, API on Render, data on Supabase (all free)

```
Browser ──▶ Vercel (static React app; never sleeps, deploys in ~30 s)
   │            └── Supabase Auth: anonymous sign-in, one private workspace per browser
   └──────▶ Render web service (Docker: FastAPI; the image still contains the web app, so it also runs alone)
                 ├── Groq (gpt-oss-120b + Qwen)   ◀── policy text only
                 ├── Supabase Postgres  ◀── rule sets, runs, exceptions, append-only audit log (per workspace)
                 └── Supabase Storage   ◀── approved datasets, evidence, manifests (private bucket)
```

1. **Supabase** (supabase.com, free): create a project in region *Southeast Asia (Singapore)*.
   * *Connect → Session pooler*: copy the connection string (it has `pooler.supabase.com` in it; Render needs
     IPv4), and put your database password into it. This is `DATABASE_URL`.
   * *Project Settings → API Keys*: copy the Project URL (`SUPABASE_URL`), the **secret** key
     (`SUPABASE_SERVICE_KEY`, server only, never in the frontend) and the **publishable** key (for the web app).
   * *Authentication → Sign In / Providers*: turn on **Allow anonymous sign-ins**.
   * The tables, the append-only trigger, row-level security and the private `pac-files` bucket are created
     automatically on first start.
2. **Groq** (console.groq.com, free): create an API key (`GROQ_API_KEY`).
3. **Render** (render.com, free): *New → Blueprint*, pick this repository. Render reads `render.yaml` and
   asks for the secret values: `GROQ_API_KEY`, `GEMINI_API_KEY`, `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_SERVICE_KEY`.
4. Open `https://<service>.onrender.com/api/health`: it shows `"database": "postgres"`, `"file_storage": "supabase"`
   and `"auth": "supabase"`.
5. **Vercel** (vercel.com, free Hobby plan): *Add New → Project*, import this repository, set **Root Directory** to
   `frontend` (it reads `frontend/vercel.json`), and add the environment variables
   `VITE_API_BASE=https://<service>.onrender.com`, `VITE_SUPABASE_URL` (the Project URL) and
   `VITE_SUPABASE_PUBLISHABLE_KEY` (the publishable key; it is public by design). Deploy.
6. Back on Render (*Environment*), set `FRONTEND_URL` to the Vercel address, so visits to the Render address are sent
   to the Vercel app, and `CORS_ORIGIN_REGEX` to `https://policy-as-(a-)?code[a-z0-9-]*\.vercel\.app`, which lets the
   Vercel production and preview addresses call the API (change it if your Vercel project has another name).
7. On Render (*Settings → Build Filters*), include only `backend/**`, `samples/**`, `Dockerfile` and
   `.dockerignore`, so frontend and README changes deploy on Vercel only.
8. **Keep it awake, from Supabase itself** (no other service needed). In Supabase's *SQL Editor*, run:

   ```sql
   create extension if not exists pg_cron;
   create extension if not exists pg_net;
   -- every 10 minutes: keep Render awake; /api/system (called without a sign-in) also queries this database
   select cron.schedule('keep-render-awake', '*/10 * * * *',
     $$ select net.http_get(url := 'https://<service>.onrender.com/api/system', timeout_milliseconds := 60000) $$);
   -- daily: keep only a week of the job's run history
   select cron.schedule('trim-cron-history', '0 3 * * *',
     $$ delete from cron.job_run_details where end_time < now() - interval '7 days' $$);
   ```

   To stop it: `select cron.unschedule('keep-render-awake'); select cron.unschedule('trim-cron-history');`
   Called without a sign-in, `/api/system` returns only general status (no workspace data), after a real query to
   the database, so the Supabase project stays active too.

Steps 6 and 7 are also written in `render.yaml`, but Render applies that file only to services created from it as a
Blueprint and kept in sync, so on an existing service set them in the dashboard. While the API is asleep, the web
app shows a "waking the server" notice and fills in by itself once it answers.

Free-tier limits to know about:
* Render free: 512 MB RAM and a shared CPU, and it **sleeps after 15 minutes idle** (the first request after that takes
  about a minute). The Supabase job (step 8) calls it every 10 minutes, so it stays awake; one always-on service
  fits in Render's 750 free hours a month.
  A scan running when the server restarts is marked "interrupted"; start it again. Keep datasets to tens of thousands
  of rows here; the 10-lakh-row target needs a bigger instance.
* Supabase free: 500 MB database and 1 GB file storage. The project **pauses after a week without activity**
  (resume it from the dashboard); the step 8 job keeps it active. Anonymous sign-ins are rate limited per IP address
  (30 an hour by default).
* Groq free: per-minute token limits. A policy compile may pause for up to a minute between calls, and it
  falls back to Gemini when Groq's limit is reached (only outside Render's Singapore region; see the LLM section).

## Licence

The code is released under the [MIT License](LICENSE). The sample datasets in `samples/datasets/` keep their own
licences (CC BY 4.0 for the UCI sets, MIT for TAB, and so on), listed with their sources in
[`samples/datasets/SOURCES.md`](samples/datasets/SOURCES.md).
