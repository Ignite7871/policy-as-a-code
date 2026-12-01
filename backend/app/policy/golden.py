"""Hand-checked rule sets for the three example policies in samples/policies/.

The policies are fictional examples written for this project (scripts/make_sample_policies.py writes the PDFs);
their content follows public law and guidance, not any organisation's own policy. Keep these rule sets in step with
that script.

Used for (a) regression tests in CI, (b) measuring LLM extraction accuracy (scripts/eval_extraction.py),
(c) expected decisions on the real datasets (scripts/eval_real_datasets.py) and (d) the offline mock LLM, so the
product runs without an API key.
"""
from __future__ import annotations

from .schema import PolicyIR

FREE_TEXT_TYPES = [
    "PERSON_NAME", "EMAIL", "PHONE", "POSTAL_ADDRESS", "POSTCODE", "NI_NUMBER", "PASSPORT_NUMBER",
    "DRIVING_LICENCE", "BANK_ACCOUNT", "SORT_CODE", "PAYMENT_CARD", "IP_ADDRESS", "DATE_OF_BIRTH",
]


def _el(id, label, aliases=(), types=(), scope="any", min_distinct=1):
    return {"id": id, "label": label, "field_aliases": list(aliases), "entity_types": list(types),
            "scope": scope, "min_distinct": min_distinct}


def _r(rule_id, category, title, all_of, decision, source, qualifier="", remediation=""):
    return {"rule_id": rule_id, "category": category, "title": title, "all_of": all_of, "decision": decision,
            "source_text": source, "qualifier": qualifier, "remediation": remediation}


# --------------------------------------------------------------------------- policy A: tables (UK GDPR based)
_A_ELEMENTS = [
    _el("full_name", "Full name", ["first_name", "last_name", "full_name", "customer_name"], ["PERSON_NAME"]),
    _el("personal_email", "Personal email address", ["email", "personal_email"], ["EMAIL"]),
    _el("phone_number", "Phone number", ["phone", "mobile", "phone_number"], ["PHONE"]),
    _el("home_address", "Home address", ["address", "home_address", "street_address"], ["POSTAL_ADDRESS"]),
    _el("ni_number", "National Insurance number", ["ni_number", "nino"], ["NI_NUMBER"]),
    _el("passport_number", "Passport number", ["passport_number"], ["PASSPORT_NUMBER"]),
    _el("driving_licence_number", "Driving licence number", ["driving_licence_number"], ["DRIVING_LICENCE"]),
    _el("bank_account", "Bank account number", ["bank_account"], ["BANK_ACCOUNT"]),
    _el("sort_code", "Sort code", ["sort_code"], ["SORT_CODE"]),
    _el("payment_card", "Payment card number", ["card_number"], ["PAYMENT_CARD"]),
    _el("online_identifier", "Online identifier", ["ip_address", "device_id", "cookie_id", "user_id"],
        ["IP_ADDRESS", "DEVICE_ID", "ONLINE_ID"]),
    _el("health", "Health data, including disability", ["diagnosis", "medical_condition", "medication", "disability"], ["HEALTH"]),
    _el("ethnicity", "Racial or ethnic origin", ["ethnicity", "race"], ["ETHNICITY"]),
    _el("religion", "Religious or philosophical beliefs", ["religion", "belief"], ["RELIGION"]),
    _el("political_opinion", "Political opinions", ["political_view", "party_affiliation"], ["POLITICAL_OPINION"]),
    _el("trade_union", "Trade union membership", ["union_member", "trade_union"], ["TRADE_UNION"]),
    _el("biometric_genetic", "Genetic or biometric data", ["fingerprint", "face_template", "dna_profile"], ["BIOMETRIC_GENETIC"]),
    _el("sexual_orientation", "Sex life or sexual orientation", ["sexual_orientation"], ["SEXUAL_ORIENTATION"]),
    _el("criminal_record", "Criminal convictions and offences", ["criminal_record", "conviction"], ["CRIMINAL_RECORD"]),
    _el("date_of_birth", "Date of birth", ["date_of_birth", "dob", "birth_date"], ["DATE_OF_BIRTH"]),
    _el("postcode", "Postcode", ["postcode", "post_code"], ["POSTCODE"]),
    _el("gender", "Gender", ["gender", "sex"], ["GENDER"]),
    _el("employee_id", "Employee ID", ["employee_id"]),
    _el("department", "Department", ["department"]),
    _el("job_role", "Job role", ["job_role", "role"]),
    _el("customer_id", "Customer ID", ["customer_id"]),
    _el("account_activity", "Account activity details", ["account_activity"]),
    _el("free_text_identifiers", "Free-text fields containing a personal identifier",
        ["comments", "notes", "feedback", "description"], FREE_TEXT_TYPES, scope="free_text"),
]
_RB = "Block until the data is removed or an exception is approved"
_A_RULES = [
    _r("DI-01", "PII", "Full name", [["full_name"]], "FLAG", "DI-01 Full name first_name, last_name, full_name, customer_name FLAG"),
    _r("DI-02", "PII", "Personal email address", [["personal_email"]], "FLAG", "DI-02 Personal email address email, personal_email FLAG"),
    _r("DI-03", "PII", "Phone number", [["phone_number"]], "FLAG", "DI-03 Phone number phone, mobile, phone_number FLAG"),
    _r("DI-04", "PII", "Home address", [["home_address"]], "FLAG",
       "DI-04 Home address (street and house) address, home_address, street_address FLAG"),
    _r("DI-05", "PII", "National Insurance number", [["ni_number"]], "BLOCK", "DI-05 National Insurance number ni_number, nino BLOCK", remediation=_RB),
    _r("DI-06", "PII", "Passport or driving licence number", [["passport_number", "driving_licence_number"]], "BLOCK",
       "DI-06 Passport or driving licence number passport_number, driving_licence_number BLOCK", remediation=_RB),
    _r("DI-07", "PII", "Bank account number, sort code or payment card number", [["bank_account", "sort_code", "payment_card"]], "BLOCK",
       "DI-07 Bank account number, sort code or payment card number bank_account, sort_code, card_number BLOCK", remediation=_RB),
    _r("DI-08", "PII", "Online identifier", [["online_identifier"]], "FLAG",
       "DI-08 Online identifier, where it can be linked to a person ip_address, device_id, cookie_id, user_id FLAG",
       qualifier="where it can be linked to a person"),
    _r("SC-01", "SPII", "Health data, including disability", [["health"]], "BLOCK", "SC-01 Health data, including disability diagnosis, medical_condition, medication, disability BLOCK"),
    _r("SC-02", "SPII", "Racial or ethnic origin", [["ethnicity"]], "BLOCK", "SC-02 Racial or ethnic origin ethnicity, race BLOCK"),
    _r("SC-03", "SPII", "Religious or philosophical beliefs", [["religion"]], "BLOCK", "SC-03 Religious or philosophical beliefs religion, belief BLOCK"),
    _r("SC-04", "SPII", "Political opinions", [["political_opinion"]], "BLOCK", "SC-04 Political opinions political_view, party_affiliation BLOCK"),
    _r("SC-05", "SPII", "Trade union membership", [["trade_union"]], "BLOCK", "SC-05 Trade union membership union_member, trade_union BLOCK"),
    _r("SC-06", "SPII", "Genetic or biometric data", [["biometric_genetic"]], "BLOCK", "SC-06 Genetic or biometric data fingerprint, face_template, dna_profile BLOCK"),
    _r("SC-07", "SPII", "Sex life or sexual orientation", [["sexual_orientation"]], "BLOCK", "SC-07 Sex life or sexual orientation sexual_orientation BLOCK"),
    _r("SC-08", "SPII", "Criminal convictions and offences", [["criminal_record"]], "BLOCK", "SC-08 Criminal convictions and offences criminal_record, conviction BLOCK"),
    _r("LK-01", "CPII", "Full name + date of birth", [["full_name"], ["date_of_birth"]], "FLAG", "LK-01 Full name together with date of birth FLAG"),
    _r("LK-02", "CPII", "Full name + home address or postcode", [["full_name"], ["home_address", "postcode"]], "FLAG",
       "LK-02 Full name together with a home address or a postcode FLAG"),
    _r("LK-03", "CPII", "Full name + phone number or personal email", [["full_name"], ["phone_number", "personal_email"]], "FLAG",
       "LK-03 Full name together with a phone number or a personal email address FLAG"),
    _r("LK-04", "CPII", "Date of birth + postcode + gender", [["date_of_birth"], ["postcode"], ["gender"]], "FLAG",
       "LK-04 Date of birth, postcode and gender, all three together FLAG"),
    _r("LK-05", "CPII", "Employee ID + department + job role", [["employee_id"], ["department"], ["job_role"]], "FLAG",
       "LK-05 Employee ID with department and job role, where the employee can be identified FLAG",
       qualifier="where the employee can be identified"),
    _r("LK-06", "CPII", "Customer ID + account activity details", [["customer_id"], ["account_activity"]], "FLAG",
       "LK-06 Customer ID with account activity details, where the customer can be re-identified FLAG",
       qualifier="where the customer can be re-identified"),
    _r("LK-07", "CPII", "Free text containing a personal identifier", [["free_text_identifiers"]], "FLAG",
       "LK-07 Free-text fields (comments, notes, feedback, description) that contain any personal identifier FLAG"),
]
POLICY_A = {
    "policy_id": "TDPS 2026.1", "policy_name": "Training Data Privacy Standard", "version": "1.0",
    "decision_priority": ["BLOCK", "FLAG", "PASS"], "default_decision": "PASS", "exception_decision": "EXCEPTION APPROVED",
    "elements": _A_ELEMENTS, "rules": _A_RULES,
    "ignored_ids": [f"GOV-{i:02d}" for i in range(1, 7)],
    "remediation_methods": ["removal", "masking", "tokenisation", "generalisation", "anonymisation"],
}

# --------------------------------------------------------------------------- policy B: prose (HIPAA Safe Harbor based)
_B_ELEMENTS = [
    _el("username", "Username or account handle", ["username", "account_handle", "screen_name"], ["ONLINE_ID"]),
    _el("date_of_birth", "Date of birth", ["date_of_birth", "dob", "birth_date"], ["DATE_OF_BIRTH"]),
    _el("personal_url", "Personal web address", ["personal_website", "profile_url"], ["URL"]),
    _el("vehicle_registration", "Vehicle registration number", ["vehicle_registration", "number_plate"], ["VEHICLE_REG"]),
    _el("precise_location", "Precise location", ["gps_coordinates", "precise_location"], ["GEO_COORDINATES"]),
    _el("next_of_kin", "Next-of-kin details", ["next_of_kin_name", "next_of_kin_phone"]),
    _el("tax_id", "Tax identification number", ["tax_id", "taxpayer_number"], ["TAX_ID"]),
    _el("travel_document", "Passport or travel document number", ["passport_number", "travel_document_id"], ["PASSPORT_NUMBER"]),
    _el("mental_health", "Mental health information", ["mental_health_status", "psychiatric_history", "therapy_notes"], ["HEALTH"]),
    _el("sexual_orientation", "Sexual orientation", ["sexual_orientation"], ["SEXUAL_ORIENTATION"]),
    _el("criminal_record", "Criminal offence information", ["criminal_record", "conviction", "alleged_offence"], ["CRIMINAL_RECORD"]),
    _el("financial_hardship", "Financial hardship information", ["debt_status", "arrears", "insolvency"], ["FINANCIAL_HARDSHIP"]),
    _el("immigration_status", "Immigration status", ["visa_status", "immigration_status", "asylum_status"], ["IMMIGRATION_STATUS"]),
    _el("genetic_test", "Genetic test results", ["genetic_test_result", "dna_profile"], ["BIOMETRIC_GENETIC"]),
    _el("disability_adjustment", "Disability adjustments", ["reasonable_adjustment", "accommodation_need"], ["HEALTH"]),
    _el("full_name", "Full name", ["full_name"], ["PERSON_NAME"]),
    _el("employer", "Employer", ["employer"]),
    _el("job_title", "Job title", ["job_title"]),
    _el("postcode", "Postcode", ["postcode"], ["POSTCODE"]),
    _el("gender", "Gender", ["gender"], ["GENDER"]),
    _el("employee_number", "Employee number", ["employee_number"]),
    _el("supervisor_name", "Supervisor name", ["supervisor_name"]),
    _el("work_site", "Work site", ["work_site"]),
    _el("patient_reference", "Patient reference", ["patient_reference"]),
    _el("visit_timestamp", "Visit timestamp", ["visit_timestamp"]),
    _el("clinic_name", "Clinic name", ["clinic_name"]),
    _el("email_domain", "Email domain", ["email_domain"]),
    _el("organisation", "Organisation", ["organisation"]),
    _el("location_history", "Location history", ["location_history"]),
    _el("device_id", "Device identifier", ["device_id"], ["DEVICE_ID"]),
    _el("free_text_multi", "Free text with two or more personal identifiers", ["free_text", "clinician_notes"],
        FREE_TEXT_TYPES, scope="free_text", min_distinct=2),
]
_LINKED = "where it is linked to an individual"
_B_RULES = [
    _r("HR-01", "PII", "Username or account handle", [["username"]], "FLAG",
       "HR-01. A username or account handle (fields such as username, account_handle or screen_name) identifies a person online. Such records are flagged."),
    _r("HR-02", "PII", "Date of birth", [["date_of_birth"]], "FLAG", "HR-02. A date of birth (date_of_birth, dob, birth_date) is flagged."),
    _r("HR-03", "PII", "Personal web address", [["personal_url"]], "FLAG",
       "HR-03. A personal web address, such as a personal_website or profile_url, is flagged where it is linked to an individual.", qualifier=_LINKED),
    _r("HR-04", "PII", "Vehicle registration number", [["vehicle_registration"]], "FLAG",
       "HR-04. A vehicle registration number (vehicle_registration, number_plate) is flagged."),
    _r("HR-05", "PII", "Precise location", [["precise_location"]], "FLAG",
       "HR-05. Precise location, such as gps_coordinates or precise_location, is flagged where it is linked to an individual.", qualifier=_LINKED),
    _r("HR-06", "PII", "Next-of-kin details", [["next_of_kin"]], "FLAG", "HR-06. Next-of-kin details (next_of_kin_name, next_of_kin_phone) are flagged."),
    _r("HR-07", "PII", "Tax identification number", [["tax_id"]], "BLOCK", "HR-07. A tax identification number (tax_id, taxpayer_number) is blocked."),
    _r("HR-08", "PII", "Passport or travel document number", [["travel_document"]], "BLOCK",
       "HR-08. A passport or other travel document number (passport_number, travel_document_id) is blocked."),
    _r("HS-01", "SPII", "Mental health information", [["mental_health"]], "BLOCK",
       "HS-01. Mental health information, including mental_health_status, psychiatric_history and therapy_notes, is blocked."),
    _r("HS-02", "SPII", "Sexual orientation", [["sexual_orientation"]], "BLOCK", "HS-02. Sexual orientation (sexual_orientation) is blocked."),
    _r("HS-03", "SPII", "Criminal offence information", [["criminal_record"]], "BLOCK",
       "HS-03. Criminal offence information (criminal_record, conviction, alleged_offence) is blocked."),
    _r("HS-04", "SPII", "Financial hardship information", [["financial_hardship"]], "BLOCK",
       "HS-04. Financial hardship information, such as debt_status, arrears or insolvency, is blocked."),
    _r("HS-05", "SPII", "Immigration status", [["immigration_status"]], "BLOCK",
       "HS-05. Immigration status (visa_status, immigration_status, asylum_status) is blocked."),
    _r("HS-06", "SPII", "Genetic test results", [["genetic_test"]], "BLOCK", "HS-06. Genetic test results (genetic_test_result, dna_profile) are blocked."),
    _r("HS-07", "SPII", "Disability adjustments", [["disability_adjustment"]], "BLOCK",
       "HS-07. Disability adjustments made for a person (reasonable_adjustment, accommodation_need) are blocked."),
    _r("HQ-01", "CPII", "Full name + employer + job title", [["full_name"], ["employer"], ["job_title"]], "FLAG",
       "HQ-01. Full name (full_name) together with employer and job_title."),
    _r("HQ-02", "CPII", "Date of birth + postcode + gender", [["date_of_birth"], ["postcode"], ["gender"]], "FLAG",
       "HQ-02. Date of birth together with postcode and gender."),
    _r("HQ-03", "CPII", "Employee number + supervisor + work site", [["employee_number"], ["supervisor_name"], ["work_site"]], "FLAG",
       "HQ-03. An employee_number together with a supervisor_name and a work_site."),
    _r("HQ-04", "CPII", "Patient reference + visit timestamp + clinic", [["patient_reference"], ["visit_timestamp"], ["clinic_name"]], "FLAG",
       "HQ-04. A patient_reference together with a visit_timestamp and a clinic_name."),
    _r("HQ-05", "CPII", "Username + email domain + organisation", [["username"], ["email_domain"], ["organisation"]], "FLAG",
       "HQ-05. A username together with an email_domain and an organisation."),
    _r("HQ-06", "CPII", "Vehicle registration + postcode", [["vehicle_registration"], ["postcode"]], "FLAG",
       "HQ-06. A vehicle registration number together with a postcode."),
    _r("HQ-07", "CPII", "Location history + device identifier", [["location_history"], ["device_id"]], "FLAG",
       "HQ-07. A location_history together with a device_id."),
    _r("HQ-08", "CPII", "Free text with two or more personal identifiers", [["free_text_multi"]], "FLAG",
       "HQ-08. Free text (free_text, clinician_notes) that contains two or more different personal identifiers."),
]
POLICY_B = {
    "policy_id": "HRDR 7", "policy_name": "Health Research Data Release Policy", "version": "2.1",
    "decision_priority": ["BLOCK", "FLAG", "PASS"], "default_decision": "PASS", "exception_decision": "EXCEPTION APPROVED",
    "elements": _B_ELEMENTS, "rules": _B_RULES, "ignored_ids": [],
    "remediation_methods": ["masking", "tokenisation", "generalisation", "pseudonymisation", "removal"],
}

# --------------------------------------------------------------------------- policy C: numbered IF/THEN conditions
_C_ELEMENTS = [
    _el("full_name", "Full name", ["full_name", "name", "first_name", "last_name", "customer_name"], ["PERSON_NAME"]),
    _el("personal_email", "Personal email address", ["email", "personal_email"], ["EMAIL"]),
    _el("phone_number", "Personal phone number", ["phone", "phone_number", "mobile"], ["PHONE"]),
    _el("home_address", "Home address", ["address", "home_address"], ["POSTAL_ADDRESS"]),
    _el("passport_number", "Passport number", ["passport_number"], ["PASSPORT_NUMBER"]),
    _el("bank_account", "Bank account number", ["bank_account", "account_number"], ["BANK_ACCOUNT"]),
    _el("payment_card", "Payment card number", ["card_number", "credit_card_number"], ["PAYMENT_CARD"]),
    _el("ip_address", "IP address", ["ip_address"], ["IP_ADDRESS"]),
    _el("health", "Medical diagnosis, treatment or disability", ["diagnosis", "treatment", "disability", "medical_condition"], ["HEALTH"]),
    _el("ethnicity", "Ethnicity or racial origin", ["ethnicity", "race"], ["ETHNICITY"]),
    _el("religion", "Religion or belief", ["religion", "belief"], ["RELIGION"]),
    _el("political_opinion", "Political opinion", ["political_opinion", "political_view"], ["POLITICAL_OPINION"]),
    _el("biometric_genetic", "Biometric or genetic information", ["biometric_data", "genetic_data", "fingerprint"], ["BIOMETRIC_GENETIC"]),
    _el("date_of_birth", "Date of birth", ["date_of_birth", "dob"], ["DATE_OF_BIRTH"]),
    _el("postcode", "Postcode", ["postcode"], ["POSTCODE"]),
    _el("gender", "Gender", ["gender"], ["GENDER"]),
    _el("employee_id", "Employee ID", ["employee_id"]),
    _el("department", "Department", ["department"]),
    _el("role", "Role", ["role", "job_title"]),
]
_C_RULES = [
    _r("R-01", "PII", "Full name", [["full_name"]], "BLOCK", "01. IF the record contains a person's full name THEN BLOCK."),
    _r("R-02", "PII", "Personal email address", [["personal_email"]], "FLAG", "02. IF the record contains a personal email address THEN FLAG."),
    _r("R-03", "PII", "Personal phone number", [["phone_number"]], "BLOCK", "03. IF the record contains a personal phone number THEN BLOCK."),
    _r("R-04", "PII", "Home address", [["home_address"]], "FLAG", "04. IF the record contains a home address THEN FLAG."),
    _r("R-05", "PII", "Passport number", [["passport_number"]], "BLOCK", "05. IF the record contains a passport number THEN BLOCK."),
    _r("R-06", "PII", "Bank account or payment card number", [["bank_account", "payment_card"]], "BLOCK",
       "06. IF the record contains a bank account number or a payment card number THEN BLOCK."),
    _r("R-07", "PII", "IP address attributable to an individual", [["ip_address"]], "FLAG",
       "07. IF the record contains an IP address that can be attributed to an individual THEN FLAG.",
       qualifier="can be attributed to an individual"),
    _r("R-08", "SPII", "Medical diagnosis, treatment or disability", [["health"]], "BLOCK",
       "08. IF the record contains medical diagnosis, treatment or disability information THEN BLOCK."),
    _r("R-09", "SPII", "Ethnicity or racial origin", [["ethnicity"]], "FLAG", "09. IF the record contains ethnicity or racial origin THEN FLAG."),
    _r("R-10", "SPII", "Religion or belief", [["religion"]], "BLOCK", "10. IF the record contains religion or belief THEN BLOCK."),
    _r("R-11", "SPII", "Political opinion", [["political_opinion"]], "FLAG", "11. IF the record contains political opinion THEN FLAG."),
    _r("R-12", "SPII", "Biometric or genetic information", [["biometric_genetic"]], "BLOCK",
       "12. IF the record contains biometric or genetic information THEN BLOCK."),
    _r("R-13", "CPII", "Full name + date of birth", [["full_name"], ["date_of_birth"]], "FLAG",
       "13. IF the record contains a full name AND a date of birth THEN FLAG."),
    _r("R-14", "CPII", "Full name + personal email address", [["full_name"], ["personal_email"]], "BLOCK",
       "14. IF the record contains a full name AND a personal email address THEN BLOCK."),
    _r("R-15", "CPII", "Date of birth + postcode + gender", [["date_of_birth"], ["postcode"], ["gender"]], "BLOCK",
       "15. IF the record contains a date of birth AND a postcode AND a gender THEN BLOCK."),
    _r("R-16", "CPII", "Employee ID + department + role", [["employee_id"], ["department"], ["role"]], "FLAG",
       "16. IF the record contains an employee ID AND a department AND a role, and the employee can be re-identified, THEN FLAG.",
       qualifier="the employee can be re-identified"),
]
POLICY_C = {
    "policy_id": "", "policy_name": "Customer Analytics Data Rules", "version": "4",
    "decision_priority": ["BLOCK", "FLAG", "PASS"], "default_decision": "PASS", "exception_decision": "EXCEPTION APPROVED",
    "elements": _C_ELEMENTS, "rules": _C_RULES, "ignored_ids": ["R-17", "R-18"], "remediation_methods": [],
}

GOLDEN = {"A": POLICY_A, "B": POLICY_B, "C": POLICY_C}
ALL = (POLICY_A, POLICY_B, POLICY_C)
# a phrase that appears only in each document, used to recognise it
_MARKERS = (("Training Data Privacy Standard", POLICY_A), ("Health Research Data Release Policy", POLICY_B),
            ("Customer Analytics Data Rules", POLICY_C))


def golden_for_text(text: str) -> PolicyIR | None:
    for marker, g in _MARKERS:
        if marker in text:
            return PolicyIR.model_validate(g)
    return None
