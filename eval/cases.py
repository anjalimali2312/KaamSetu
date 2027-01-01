"""Twenty hand-labelled (profile, job) cases for the match evaluation.

Labels follow the product rules: any unmet blocking requirement -> not_eligible;
else any unmet fixable requirement -> prepare; else ready. Organisations and
tender sentences below are fictional demo data.
"""


def _person(name, trade, years, largest, turnover, capital, **ready):
    readiness = {
        "udyam": False, "gst": False, "pan": True, "bank_account": True, "fssai": False,
        "certificates": [], "annual_turnover_lakh": turnover, "working_capital_lakh": capital,
    }
    readiness.update(ready)
    return {
        "name": name,
        "trade": trade,
        "capability": {
            "trade": trade, "years_experience": years, "team_size": 4,
            "equipment": [], "past_clients": ["demo clients"],
            "largest_past_job_lakh": largest,
        },
        "readiness": readiness,
    }


def _job(title, work, requirements, source=""):
    return {
        "source_text": source,
        "card": {
            "title": title, "work_type": work, "quantity": "", "location": "Pune",
            "deadline": "", "budget_rs": None, "requirements": requirements,
            "money": {"emd_rs": 0, "emd_exempt_if_udyam": False, "payment_days": 30},
        },
    }


def _req(n, **fields):
    row = {"id": f"r{n}", "name": "", "threshold": None, "source_quote": "", "text": "", "severity": "fixable"}
    row.update(fields)
    return row


_UNIFORM = (
    "DEMO TENDER NOTICE - Supply of 1,200 school uniform sets. "
    "Bidders must be registered on the Udyam portal. "
    "Bidders must hold a valid GST registration. "
    "The bidder's annual turnover in the last financial year must be at least Rs 3 lakh. "
    "The bidder must have at least 3 years of experience in garment manufacturing."
)
_GATES = (
    "DEMO TENDER NOTICE - Annual maintenance of steel gates. "
    "The bidder's average annual turnover must be at least Rs 15 lakh. "
    "The bidder must have at least 5 years of experience in steel fabrication. "
    "The bidder must have completed at least one similar work of value Rs 5 lakh or more. "
    "The supervisor must hold a valid welding skill certificate."
)
_TURNOVER = "The bidder's annual turnover in the last financial year must be at least Rs 3 lakh."


CASES = [
    {
        "id": "c01",
        "expected_label": "ready",
        "note": "Six years of tailoring meets a 2-year uniform job.",
        "entrepreneur": _person("Asha More", "tailoring", 6, 1, 3.5, 0.5),
        "job": _job("School uniforms: 300 sets", "tailoring", [
            _req(1, type="experience", threshold=2, severity="blocking",
                 text="At least 2 years of uniform stitching experience"),
        ]),
    },
    {
        "id": "c02",
        "expected_label": "prepare",
        "note": "GST is missing and can still be obtained.",
        "entrepreneur": _person("Asha More", "tailoring", 6, 1, 3.5, 0.5),
        "job": _job("Hospital staff scrubs: 150 sets", "tailoring", [
            _req(1, type="registration", name="gst", text="GST invoice required"),
        ]),
    },
    {
        "id": "c03",
        "expected_label": "prepare",
        "note": "Turnover and years are met; Udyam and GST are fixable gaps.",
        "entrepreneur": _person("Asha More", "tailoring", 6, 1, 3.5, 0.5),
        "job": _job("TENDER (demo): 1,200 uniforms", "tailoring", [
            _req(1, type="registration", name="udyam", text="Udyam registration",
                 source_quote="Bidders must be registered on the Udyam portal"),
            _req(2, type="registration", name="gst", text="Valid GST registration",
                 source_quote="Bidders must hold a valid GST registration"),
            _req(3, type="turnover", threshold=3, severity="blocking",
                 text="Annual turnover of at least Rs 3 lakh",
                 source_quote="The bidder's annual turnover in the last financial year must be at least Rs 3 lakh"),
            _req(4, type="experience", threshold=3, severity="blocking",
                 text="At least 3 years of experience",
                 source_quote="The bidder must have at least 3 years of experience in garment manufacturing"),
        ], _UNIFORM),
    },
    {
        "id": "c04",
        "expected_label": "not_eligible",
        "note": "Turnover and past-work value are both below the tender.",
        "entrepreneur": _person("Ramesh Kale", "fabrication", 12, 2, 4, 0.3),
        "job": _job("TENDER (demo): steel gate maintenance", "fabrication", [
            _req(1, type="turnover", threshold=15, severity="blocking",
                 text="Average annual turnover of at least Rs 15 lakh",
                 source_quote="The bidder's average annual turnover must be at least Rs 15 lakh"),
            _req(2, type="experience", threshold=5, severity="blocking",
                 text="At least 5 years of experience in steel fabrication",
                 source_quote="The bidder must have at least 5 years of experience in steel fabrication"),
            _req(3, type="past_work_value", threshold=5, severity="blocking",
                 text="One similar completed work of Rs 5 lakh or more",
                 source_quote="The bidder must have completed at least one similar work of value Rs 5 lakh or more"),
            _req(4, type="certificate", name="welding", text="Valid welding skill certificate",
                 source_quote="The supervisor must hold a valid welding skill certificate"),
        ], _GATES),
    },
    {
        "id": "c05",
        "expected_label": "ready",
        "note": "No eligibility requirements on a private gate repair.",
        "entrepreneur": _person("Ramesh Kale", "fabrication", 12, 2, 4, 0.3),
        "job": _job("Main gate grill and shutter repair", "fabrication", []),
    },
    {
        "id": "c06",
        "expected_label": "ready",
        "note": "Twelve years meets a 3-year fabrication ask.",
        "entrepreneur": _person("Ramesh Kale", "fabrication", 12, 2, 4, 0.3),
        "job": _job("Staircase railing: 40 metres", "fabrication", [
            _req(1, type="experience", threshold=3, severity="blocking",
                 text="At least 3 years of fabrication experience"),
        ]),
    },
    {
        "id": "c07",
        "expected_label": "prepare",
        "note": "Only GST is missing on a fabrication job.",
        "entrepreneur": _person("Ramesh Kale", "fabrication", 12, 2, 4, 0.3),
        "job": _job("School compound gate fabrication", "fabrication", [
            _req(1, type="registration", name="gst", text="GST invoice required"),
        ]),
    },
    {
        "id": "c08",
        "expected_label": "ready",
        "note": "Catering job with no checklist.",
        "entrepreneur": _person("Lata Shinde", "catering", 5, 0.4, 2, 0.2),
        "job": _job("Event lunch for 150 guests", "catering", []),
    },
    {
        "id": "c09",
        "expected_label": "prepare",
        "note": "FSSAI is missing and is fixable.",
        "entrepreneur": _person("Lata Shinde", "catering", 5, 0.4, 2, 0.2),
        "job": _job("Daily office tiffin supply", "catering", [
            _req(1, type="registration", name="fssai", text="FSSAI registration required"),
        ]),
    },
    {
        "id": "c10",
        "expected_label": "not_eligible",
        "note": "One year of experience against a two-year minimum.",
        "entrepreneur": _person("Nita Pawar", "tailoring", 1, 0.4, 1, 0.2),
        "job": _job("School uniforms: 80 sets", "tailoring", [
            _req(1, type="experience", threshold=2, severity="blocking",
                 text="At least 2 years of experience"),
        ]),
    },
    {
        "id": "c11",
        "expected_label": "ready",
        "note": "Experience exactly equal to the threshold counts as met.",
        "entrepreneur": _person("Nita Pawar", "tailoring", 2, 0.4, 1, 0.2),
        "job": _job("School uniforms: 80 sets", "tailoring", [
            _req(1, type="experience", threshold=2, severity="blocking",
                 text="At least 2 years of experience"),
        ]),
    },
    {
        "id": "c12",
        "expected_label": "ready",
        "note": "Turnover exactly Rs 3 lakh meets a Rs 3 lakh clause.",
        "entrepreneur": _person("Asha More", "tailoring", 6, 1, 3, 0.5),
        "job": _job("Small uniform tender", "tailoring", [
            _req(1, type="turnover", threshold=3, severity="blocking",
                 text="Annual turnover of at least Rs 3 lakh", source_quote=_TURNOVER),
        ], "DEMO TENDER NOTICE. " + _TURNOVER),
    },
    {
        "id": "c13",
        "expected_label": "not_eligible",
        "note": "Turnover of 2.9 lakh is just short of 3 lakh.",
        "entrepreneur": _person("Asha More", "tailoring", 6, 1, 2.9, 0.5),
        "job": _job("Small uniform tender", "tailoring", [
            _req(1, type="turnover", threshold=3, severity="blocking",
                 text="Annual turnover of at least Rs 3 lakh", source_quote=_TURNOVER),
        ], "DEMO TENDER NOTICE. " + _TURNOVER),
    },
    {
        "id": "c14",
        "expected_label": "not_eligible",
        "note": "Largest past job is 2 lakh against a 5 lakh similar-work clause.",
        "entrepreneur": _person("Ramesh Kale", "fabrication", 12, 2, 20, 1),
        "job": _job("Gate package", "fabrication", [
            _req(1, type="past_work_value", threshold=5, severity="blocking",
                 text="One similar completed work of Rs 5 lakh or more",
                 source_quote="The bidder must have completed at least one similar work of value Rs 5 lakh or more"),
        ], "The bidder must have completed at least one similar work of value Rs 5 lakh or more."),
    },
    {
        "id": "c15",
        "expected_label": "ready",
        "note": "Largest past job exactly meets the similar-work clause.",
        "entrepreneur": _person("Ramesh Kale", "fabrication", 12, 5, 20, 1),
        "job": _job("Gate package", "fabrication", [
            _req(1, type="past_work_value", threshold=5, severity="blocking",
                 text="One similar completed work of Rs 5 lakh or more",
                 source_quote="The bidder must have completed at least one similar work of value Rs 5 lakh or more"),
        ], "The bidder must have completed at least one similar work of value Rs 5 lakh or more."),
    },
    {
        "id": "c16",
        "expected_label": "prepare",
        "note": "Welding certificate is the only gap.",
        "entrepreneur": _person("Ramesh Kale", "fabrication", 12, 5, 20, 1, certificates=[]),
        "job": _job("Welding job", "fabrication", [
            _req(1, type="certificate", name="welding", text="Valid welding skill certificate",
                 source_quote="The supervisor must hold a valid welding skill certificate"),
        ], "The supervisor must hold a valid welding skill certificate."),
    },
    {
        "id": "c17",
        "expected_label": "ready",
        "note": "A welding certificate on the profile satisfies the clause.",
        "entrepreneur": _person("Ramesh Kale", "fabrication", 12, 5, 20, 1, certificates=["ITI welding"]),
        "job": _job("Welding job", "fabrication", [
            _req(1, type="certificate", name="welding", text="Valid welding skill certificate",
                 source_quote="The supervisor must hold a valid welding skill certificate"),
        ], "The supervisor must hold a valid welding skill certificate."),
    },
    {
        "id": "c18",
        "expected_label": "not_eligible",
        "note": "A blocking experience gap wins even though GST is also missing.",
        "entrepreneur": _person("Nita Pawar", "tailoring", 1, 0.2, 1, 0.1, gst=False),
        "job": _job("Large uniform order", "tailoring", [
            _req(1, type="experience", threshold=5, severity="blocking", text="At least 5 years of experience"),
            _req(2, type="registration", name="gst", text="GST invoice required"),
        ]),
    },
    {
        "id": "c19",
        "expected_label": "ready",
        "note": "An unknown requirement type is not treated as a failure.",
        "entrepreneur": _person("Asha More", "tailoring", 6, 1, 3.5, 0.5),
        "job": _job("Uniform stitching", "tailoring", [
            _req(1, type="other", text="Preference for local suppliers", severity="fixable"),
        ]),
    },
    {
        "id": "c20",
        "expected_label": "prepare",
        "note": "GST is missing, and the attached clause is not in the tender so it must be blanked.",
        "entrepreneur": _person("Asha More", "tailoring", 6, 1, 3.5, 0.5),
        "job": _job("Clinic coats", "tailoring", [
            _req(1, type="registration", name="gst", text="Valid GST registration",
                 source_quote="This clause was invented by the model"),
        ], "Bidders must hold a valid GST registration."),
    },
]
