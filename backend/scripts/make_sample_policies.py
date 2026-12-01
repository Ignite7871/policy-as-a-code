"""Write the three example policy PDFs in samples/policies/.

The policies are fictional examples written for this project. Their content follows public law and guidance
(UK GDPR Art. 4(1) identifiers and Art. 9/10 special categories; the HIPAA Safe Harbor identifier list and the
date of birth + postcode + gender quasi-identifier), and each uses a different document style, because the layout
is part of what the extractor has to cope with:

    policy_a_table.pdf        rules in tables, with governance items that are not data rules
    policy_b_prose.pdf        rules written as paragraphs
    policy_c_conditional.pdf  numbered IF ... THEN ... conditions, without rule IDs

The hand-checked rule sets for these documents are in app/policy/golden.py; keep both in step.

    uv run python scripts/make_sample_policies.py
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fpdf import FPDF
from fpdf.fonts import FontFace

OUT = Path(__file__).resolve().parents[2] / "samples" / "policies"
FOOTER = "Fictional example policy written for the Policy-as-Code project. Not the policy of any real organisation."


class Doc(FPDF):
    def __init__(self, title: str):
        super().__init__(format="A4")
        self.title_text = title
        self.set_margins(18, 18, 18)
        self.set_auto_page_break(True, 20)

    def footer(self):
        self.set_y(-14)
        self.set_font("Helvetica", "I", 7)
        self.set_text_color(110)
        self.cell(0, 5, FOOTER, align="L")
        self.cell(0, 5, str(self.page_no()), align="R")
        self.set_text_color(0)

    def h1(self, text: str):
        self.set_font("Helvetica", "B", 16)
        self.multi_cell(0, 8, text)
        self.ln(1)

    def h2(self, text: str):
        self.ln(3)
        self.set_font("Helvetica", "B", 12)
        self.multi_cell(0, 6, text)
        self.ln(1)

    def para(self, text: str, size: float = 10):
        self.set_font("Helvetica", "", size)
        self.multi_cell(0, 5, text)
        self.ln(1.5)

    def table(self, header: list[str], rows: list[list[str]], widths: tuple[int, ...]):
        self.set_font("Helvetica", "", 9)
        with super().table(col_widths=widths, headings_style=FontFace(emphasis="BOLD", fill_color=(225, 232, 240)),
                           line_height=5, text_align="LEFT") as t:
            for r in [header, *rows]:
                row = t.row()
                for c in r:
                    row.cell(c)
        self.ln(2)


# ---------------------------------------------------------------------------- policy A: tables
def policy_a() -> Doc:
    d = Doc("Training Data Privacy Standard")
    d.add_page()
    d.h1("Example Research Lab\nTraining Data Privacy Standard")
    d.para("Document reference: TDPS 2026.1    Version: 1.0    Owner: Data Protection Office (fictional)")
    d.h2("1. Purpose and scope")
    d.para("This standard decides which records may be used to train or evaluate machine learning models. It applies "
           "to every dataset, whether structured tables or free text, before it enters a training pipeline. It follows "
           "the definitions of personal data (UK GDPR Article 4(1)), special category data (Article 9) and criminal "
           "offence data (Article 10).")
    d.h2("2. Decisions")
    d.para("Each record receives one decision. PASS: the record may be used as it is. FLAG: the record may be used only "
           "after the flagged values are masked, tokenised, generalised or removed. BLOCK: the record must not be used "
           "until the data is removed or an exception is approved. Where several rules apply to the same record, BLOCK "
           "takes precedence over FLAG, and FLAG takes precedence over PASS. A record that matches no rule is PASS.")
    d.para("Remediation methods: removal, masking, tokenisation, generalisation, anonymisation.")

    d.h2("3. Direct identifiers")
    d.table(["ID", "Data element", "Example field names", "Decision"], [
        ["DI-01", "Full name", "first_name, last_name, full_name, customer_name", "FLAG"],
        ["DI-02", "Personal email address", "email, personal_email", "FLAG"],
        ["DI-03", "Phone number", "phone, mobile, phone_number", "FLAG"],
        ["DI-04", "Home address (street and house)", "address, home_address, street_address", "FLAG"],
        ["DI-05", "National Insurance number", "ni_number, nino", "BLOCK"],
        ["DI-06", "Passport or driving licence number", "passport_number, driving_licence_number", "BLOCK"],
        ["DI-07", "Bank account number, sort code or payment card number", "bank_account, sort_code, card_number", "BLOCK"],
        ["DI-08", "Online identifier, where it can be linked to a person", "ip_address, device_id, cookie_id, user_id", "FLAG"],
    ], (14, 52, 82, 22))

    d.h2("4. Special category and criminal offence data")
    d.table(["ID", "Data element", "Example field names", "Decision"], [
        ["SC-01", "Health data, including disability", "diagnosis, medical_condition, medication, disability", "BLOCK"],
        ["SC-02", "Racial or ethnic origin", "ethnicity, race", "BLOCK"],
        ["SC-03", "Religious or philosophical beliefs", "religion, belief", "BLOCK"],
        ["SC-04", "Political opinions", "political_view, party_affiliation", "BLOCK"],
        ["SC-05", "Trade union membership", "union_member, trade_union", "BLOCK"],
        ["SC-06", "Genetic or biometric data", "fingerprint, face_template, dna_profile", "BLOCK"],
        ["SC-07", "Sex life or sexual orientation", "sexual_orientation", "BLOCK"],
        ["SC-08", "Criminal convictions and offences", "criminal_record, conviction", "BLOCK"],
    ], (14, 52, 82, 22))

    d.h2("5. Linkable combinations")
    d.para("Some values are harmless on their own but identify a person when they appear together in one record.")
    d.table(["ID", "Combination", "Decision"], [
        ["LK-01", "Full name together with date of birth", "FLAG"],
        ["LK-02", "Full name together with a home address or a postcode", "FLAG"],
        ["LK-03", "Full name together with a phone number or a personal email address", "FLAG"],
        ["LK-04", "Date of birth, postcode and gender, all three together", "FLAG"],
        ["LK-05", "Employee ID with department and job role, where the employee can be identified", "FLAG"],
        ["LK-06", "Customer ID with account activity details, where the customer can be re-identified", "FLAG"],
        ["LK-07", "Free-text fields (comments, notes, feedback, description) that contain any personal identifier", "FLAG"],
    ], (14, 134, 22))

    d.h2("6. Governance requirements")
    d.para("These requirements apply to the process around the data. They are not data classification rules.")
    d.table(["ID", "Requirement"], [
        ["GOV-01", "Every training dataset has a named owner who is responsible for its use."],
        ["GOV-02", "Datasets are scanned against this standard before each training run, not only once."],
        ["GOV-03", "Scan results, decisions and remediation steps are kept in an audit log for six years."],
        ["GOV-04", "Raw personal data is never copied into experiment tracking tools or model cards."],
        ["GOV-05", "An exception allows a blocked record to be used only when it is recorded in the exception "
                   "register with an approval reference and an expiry date. Such records are labelled EXCEPTION APPROVED."],
        ["GOV-06", "This standard is reviewed every twelve months."],
    ], (16, 154))
    return d


# ---------------------------------------------------------------------------- policy B: prose
B_SECTIONS = [
    ("1. Purpose", [
        "This policy governs the release of health research records for model training at the Example Health "
        "Research Institute (a fictional organisation). It draws on the de-identification approach of the HIPAA "
        "Safe Harbor method: direct identifiers and sensitive facts are removed or controlled, and so are "
        "combinations of ordinary attributes that are known to single people out.",
        "Every record is classified as PASS, FLAG or BLOCK. A flagged record may be released only after the "
        "flagged values are masked, tokenised, generalised, pseudonymised or removed. A blocked record is not "
        "released. When more than one rule applies, BLOCK outranks FLAG and FLAG outranks PASS; a record that no "
        "rule applies to is PASS. Exceptions approved in the exception register turn a BLOCK into EXCEPTION APPROVED.",
    ]),
    ("2. Identifying details", [
        "HR-01. A username or account handle (fields such as username, account_handle or screen_name) identifies "
        "a person online. Such records are flagged.",
        "HR-02. A date of birth (date_of_birth, dob, birth_date) is flagged.",
        "HR-03. A personal web address, such as a personal_website or profile_url, is flagged where it is linked "
        "to an individual.",
        "HR-04. A vehicle registration number (vehicle_registration, number_plate) is flagged.",
        "HR-05. Precise location, such as gps_coordinates or precise_location, is flagged where it is linked to "
        "an individual.",
        "HR-06. Next-of-kin details (next_of_kin_name, next_of_kin_phone) are flagged.",
        "HR-07. A tax identification number (tax_id, taxpayer_number) is blocked.",
        "HR-08. A passport or other travel document number (passport_number, travel_document_id) is blocked.",
    ]),
    ("3. Sensitive information", [
        "HS-01. Mental health information, including mental_health_status, psychiatric_history and therapy_notes, "
        "is blocked.",
        "HS-02. Sexual orientation (sexual_orientation) is blocked.",
        "HS-03. Criminal offence information (criminal_record, conviction, alleged_offence) is blocked.",
        "HS-04. Financial hardship information, such as debt_status, arrears or insolvency, is blocked.",
        "HS-05. Immigration status (visa_status, immigration_status, asylum_status) is blocked.",
        "HS-06. Genetic test results (genetic_test_result, dna_profile) are blocked.",
        "HS-07. Disability adjustments made for a person (reasonable_adjustment, accommodation_need) are blocked.",
    ]),
    ("4. Combinations that single people out", [
        "Ordinary attributes can identify a person when they occur together in one record. The following "
        "combinations are flagged when every listed part is present.",
        "HQ-01. Full name (full_name) together with employer and job_title.",
        "HQ-02. Date of birth together with postcode and gender. These three attributes together are known to "
        "identify most people in a population.",
        "HQ-03. An employee_number together with a supervisor_name and a work_site.",
        "HQ-04. A patient_reference together with a visit_timestamp and a clinic_name.",
        "HQ-05. A username together with an email_domain and an organisation.",
        "HQ-06. A vehicle registration number together with a postcode.",
        "HQ-07. A location_history together with a device_id.",
        "HQ-08. Free text (free_text, clinician_notes) that contains two or more different personal identifiers.",
    ]),
]


def policy_b() -> Doc:
    d = Doc("Health Research Data Release Policy")
    d.add_page()
    d.h1("Example Health Research Institute\nHealth Research Data Release Policy")
    d.para("Policy number: HRDR 7    Version: 2.1")
    for head, paras in B_SECTIONS:
        d.h2(head)
        for p in paras:
            d.para(p)
    return d


# ---------------------------------------------------------------------------- policy C: numbered conditions
C_LINES = [
    "IF the record contains a person's full name THEN BLOCK.",
    "IF the record contains a personal email address THEN FLAG.",
    "IF the record contains a personal phone number THEN BLOCK.",
    "IF the record contains a home address THEN FLAG.",
    "IF the record contains a passport number THEN BLOCK.",
    "IF the record contains a bank account number or a payment card number THEN BLOCK.",
    "IF the record contains an IP address that can be attributed to an individual THEN FLAG.",
    "IF the record contains medical diagnosis, treatment or disability information THEN BLOCK.",
    "IF the record contains ethnicity or racial origin THEN FLAG.",
    "IF the record contains religion or belief THEN BLOCK.",
    "IF the record contains political opinion THEN FLAG.",
    "IF the record contains biometric or genetic information THEN BLOCK.",
    "IF the record contains a full name AND a date of birth THEN FLAG.",
    "IF the record contains a full name AND a personal email address THEN BLOCK.",
    "IF the record contains a date of birth AND a postcode AND a gender THEN BLOCK.",
    "IF the record contains an employee ID AND a department AND a role, and the employee can be re-identified, THEN FLAG.",
    "IF a blocked record is covered by an approved exception in the exception register THEN mark it EXCEPTION APPROVED.",
    "IF none of the conditions above applies THEN PASS.",
]


def policy_c() -> Doc:
    d = Doc("Customer Analytics Data Rules")
    d.add_page()
    d.h1("Customer Analytics Data Rules")
    d.para("Example Retail Group (fictional), analytics team. Conditional rule format, revision 4.")
    d.para("Apply every condition below to each record. When several conditions apply, BLOCK outranks FLAG and FLAG "
           "outranks PASS.")
    d.ln(2)
    for i, line in enumerate(C_LINES, 1):
        d.para(f"{i:02d}. {line}", size=10.5)
    return d


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, make in (("policy_a_table.pdf", policy_a), ("policy_b_prose.pdf", policy_b),
                       ("policy_c_conditional.pdf", policy_c)):
        doc = make()
        doc.set_creation_date(datetime(2026, 12, 1, tzinfo=timezone.utc))  # same bytes on every run
        doc.output(str(OUT / name))
        print("wrote", OUT / name)


if __name__ == "__main__":
    main()
