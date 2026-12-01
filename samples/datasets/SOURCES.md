# Real sample datasets: sources and licences

The scanner is tested and demonstrated only on real, publicly released data, never on synthetic data.
These files are small slices; `backend/scripts/eval_real_datasets.py` downloads the full datasets into
`datasets/raw/` (not committed) and scores the scanner on all of them.

| File | What it is | Source | Licence |
|---|---|---|---|
| `titanic.csv` | All 1,309 passengers of the Titanic: name, sex, age, ticket, cabin, home town … | Vanderbilt University Department of Biostatistics, `titanic3` (https://hbiostat.org/data) | Public data set |
| `adult.csv` | 2,000 of 48,842 records from the 1994 US census (race, sex, occupation, marital status …) | Becker, B. & Kohavi, R. (1996). Adult. UCI Machine Learning Repository. https://doi.org/10.24432/C5XW20 | CC BY 4.0 |
| `diabetes.csv` | 2,000 of 101,766 de-identified US hospital encounters (race, gender, ICD-9 diagnoses, lab results, medication) | Clore, J., Cios, K., DeShazo, J. & Strack, B. (2014). Diabetes 130-US Hospitals for Years 1999–2008. UCI Machine Learning Repository. https://doi.org/10.24432/C5230J | CC BY 4.0 |
| `tab.jsonl` | 15 European Court of Human Rights judgments with human annotations of every personal identifier | Pilán, I., Lison, P., Øvrelid, L., Papadopoulou, A., Sánchez, D. & Batet, M. (2022). The Text Anonymization Benchmark (TAB). Computational Linguistics 48(4). https://github.com/NorskRegnesentral/text-anonymization-benchmark | MIT (below) |
| `tab_paragraphs.csv` | The same 15 TAB judgments, one row per non-empty paragraph (276 rows), text unchanged; built by `app.datasets.tab_paragraph_rows`. Only some paragraphs hold personal data, so scans give mixed results | As `tab.jsonl` | MIT (below) |

Slices were drawn with a fixed seed (20261126) and are otherwise unchanged. Column names with `.` or `-`
were rewritten with `_` (e.g. `home.dest` → `home_dest`).

## TAB licence

The MIT License (MIT)

Copyright (C) 2021-2026 Norsk Regnesentral

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
documentation files (the "Software"), to deal in the Software without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and
to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions
of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO
THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF
CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER
DEALINGS IN THE SOFTWARE.
