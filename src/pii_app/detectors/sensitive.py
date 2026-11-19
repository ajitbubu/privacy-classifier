"""Keyword detector for special/sensitive categories of personal data.

A match means the text mentions a sensitive topic. It does NOT establish
that the text reveals that information about an identifiable person, so
every finding is a review candidate (validation ``keyword_only_requires_
linkage_review``). Term lists are deliberately conservative: words that are
common names or ordinary vocabulary (e.g. "Christian", "race", "aids") are
excluded or need a field-style label.
"""

import re

from ..schema import Detection, Segment

SENSITIVE_TERMS = {
    "HEALTH_DATA": [
        r"diagnos(?:is|es|ed)", r"medical\s+(?:condition|history)", r"medications?",
        r"prescri(?:ption|bed)", r"allerg(?:y|ies|ic)", r"blood\s+(?:group|type)",
        r"mental\s+health", r"therap(?:y|ist)", r"psychiatri\w*", r"pregnan\w*",
        r"disabilit(?:y|ies)", r"chemotherapy", r"surgery", r"vaccinat\w*",
    ],
    # Named conditions. Ambiguous everyday words ("stroke", "cold", "AIDS" vs
    # "aids") are left out; GLiNER2's medical_condition label covers more.
    "MEDICAL_CONDITION": [
        r"anxiety(?:\s+disorder)?", r"depression", r"diabetes", r"cancer", r"HIV",
        r"hepatitis(?:\s+[ABC])?", r"asthma", r"epilepsy", r"dementia",
        r"hypertension", r"hypotension", r"hyperlipid(?:a)?emia",
        r"high\s+(?:blood\s+pressure|cholesterol)", r"(?:osteo|rheumatoid\s+)?arthritis",
        r"osteoporosis", r"tuberculosis", r"malaria", r"dengue", r"typhoid", r"cholera",
        r"pneumonia", r"bronchitis", r"COPD", r"influenza", r"COVID(?:-19)?",
        r"migraines?", r"schizophreni[ac]", r"bipolar(?:\s+disorder)?", r"autism",
        r"ADHD", r"PTSD", r"obsessive[- ]compulsive\s+disorder", r"Alzheimer'?s",
        r"Parkinson'?s", r"multiple\s+sclerosis", r"heart\s+(?:attack|failure|disease)",
        r"myocardial\s+infarction", r"coronary\s+artery\s+disease", r"arrhythmia",
        r"atrial\s+fibrillation", r"leuka?emia", r"lymphoma", r"melanoma",
        r"carcinoma", r"sarcoma", r"tumou?rs?", r"chronic\s+kidney\s+disease",
        r"(?:kidney|renal|liver)\s+failure", r"cirrhosis", r"hypothyroidism",
        r"hyperthyroidism", r"ana?emi[ac]", r"obesity", r"eczema", r"psoriasis",
        r"lupus", r"co?eliac\s+disease", r"Crohn'?s(?:\s+disease)?",
        r"ulcerative\s+colitis", r"gout", r"glaucoma", r"cataracts?", r"infertility",
        r"miscarriage", r"syphilis", r"gonorrh?o?ea", r"chlamydia", r"herpes",
        r"sexually\s+transmitted\s+(?:disease|infection)", r"insomnia",
        r"sleep\s+apno?ea", r"eating\s+disorder", r"anorexia(?:\s+nervosa)?",
        r"bulimia", r"alcoholism", r"substance\s+(?:abuse|use\s+disorder)",
        r"opioid\s+(?:addiction|use\s+disorder)", r"stroke\s+survivor",
    ],
    # Common generic drug names, plus standard generic-name stems (-statin,
    # -pril, -sartan, -olol, ...) that ordinary English words do not end in.
    "MEDICATION": [
        r"metformin", r"insulin", r"aspirin", r"paracetamol", r"acetaminophen",
        r"ibuprofen", r"naproxen", r"warfarin", r"heparin", r"clopidogrel",
        r"levothyroxine", r"prednisone", r"prednisolone", r"hydrochlorothiazide",
        r"furosemide", r"gabapentin", r"pregabalin", r"tramadol", r"morphine",
        r"oxycodone", r"codeine", r"fentanyl", r"methadone", r"buprenorphine",
        r"lithium\s+carbonate", r"sertraline", r"citalopram", r"escitalopram",
        r"bupropion", r"venlafaxine", r"duloxetine", r"trazodone", r"quetiapine",
        r"olanzapine", r"risperidone", r"aripiprazole", r"methylphenidate",
        r"amoxicillin", r"azithromycin", r"doxycycline", r"ciprofloxacin",
        r"metronidazole", r"tamoxifen", r"letrozole", r"methotrexate",
        r"hydroxychloroquine", r"allopurinol", r"montelukast", r"salbutamol",
        r"albuterol", r"semaglutide", r"liraglutide", r"tirzepatide", r"sildenafil",
        r"tadalafil", r"finasteride", r"isotretinoin", r"antiretroviral\w*",
        r"[a-z]{3,}(?:statin|pril|sartan|olol|dipine|prazole|tidine|gliptin"
        r"|gliflozin|triptan|oxetine|azepam|zolam|cillin|mycin|floxacin|cycline"
        r"|conazole|vir|mab|tinib)",
    ],
    "GENETIC_DATA": [
        r"genetic(?:\s+(?:test(?:ing)?|data|marker|profile))?", r"genom(?:e|ic)",
        r"DNA", r"genotype",
    ],
    "BIOMETRIC_DATA": [
        r"biometric\w*", r"fingerprints?", r"face\s?print", r"facial\s+recognition",
        r"iris\s+scan", r"retina(?:l)?\s+scan", r"voice\s?print", r"palm\s?print",
    ],
    "RACIAL_ETHNIC_ORIGIN": [
        r"ethnicity", r"ethnic\s+(?:origin|background|group)", r"racial(?:\s+origin)?",
        r"race\s*[:=]",
    ],
    "RELIGIOUS_BELIEF": [
        r"religion", r"religious(?:\s+(?:belief|affiliation))?", r"Buddhist",
        r"Muslim", r"Hindu", r"Jewish", r"Sikh", r"Catholic", r"Protestant",
        r"atheist", r"agnostic", r"philosophical\s+(?:beliefs?|convictions?)",
    ],
    # CCPA sensitive PI since 2024 (AB 947). Status terms, not the bare word
    # "immigration", which is often just a topic.
    "CITIZENSHIP_IMMIGRATION_STATUS": [
        r"citizenship(?:\s+status)?", r"immigration\s+status", r"visa\s+(?:status|type)",
        r"(?:work|student|tourist|dependent)\s+visa", r"H-1B", r"H-4\s+visa",
        r"green\s+card", r"(?:lawful\s+)?permanent\s+resident(?:\s+card)?",
        r"naturali[sz](?:ation|ed)", r"undocumented", r"asylum(?:\s+seeker)?",
        r"refugee\s+status", r"DACA", r"work\s+authori[sz]ation", r"OCI\s+card",
        r"employment\s+pass", r"dependant'?s?\s+pass",
    ],
    # CCPA sensitive PI since 2025 (SB 1223).
    "NEURAL_DATA": [
        r"neural\s+data", r"brain[- ]computer\s+interface", r"EEG",
        r"electroencephalogra\w*", r"neurotechnolog\w*", r"neuroimaging", r"fMRI",
        r"brain\s+(?:activity|signals?|waves?)",
    ],
    # CCPA protected classifications (1798.140(v)(1)(C)).
    "GENDER_IDENTITY": [
        r"gender\s+(?:identity|expression|reassignment)", r"transgender",
        r"non-?binary", r"genderqueer", r"intersex",
    ],
    "VETERAN_STATUS": [
        r"veteran(?:\s+status)?", r"military\s+(?:service|status|veteran)",
        r"armed\s+forces", r"honorabl[ey]\s+discharged?", r"DD[- ]?214",
    ],
    "POLITICAL_OPINION": [
        r"political\s+(?:opinions?|views?|affiliation|party|beliefs?)",
        r"party\s+membership", r"voted\s+for",
    ],
    "TRADE_UNION_MEMBERSHIP": [
        r"trade\s+union", r"union\s+member(?:ship)?", r"labou?r\s+union",
    ],
    "SEX_LIFE_OR_ORIENTATION": [
        r"sexual\s+(?:orientation|history|preference)", r"sex\s+life", r"bisexual",
        r"homosexual", r"heterosexual", r"lesbian", r"asexual", r"pansexual",
    ],
    "CRIMINAL_RECORD": [
        r"criminal\s+(?:record|history|conviction|offen[cs]e)", r"convicted",
        r"prior\s+conviction", r"arrest\s+record",
    ],
    "FINANCIAL_DETAILS": [
        r"salary", r"income", r"credit\s+(?:score|rating|history)", r"loan",
        r"mortgage", r"debt", r"net\s+worth", r"tax\s+return", r"bankrupt\w*",
    ],
}

_PATTERNS = {
    entity: re.compile(rf"(?i)(?<![\w-])(?:{'|'.join(terms)})(?![\w-])")
    for entity, terms in SENSITIVE_TERMS.items()
}


# Everyday words that indicate a sensitive category only as the value of a
# field label, e.g. "Orientation: gay". The value alone is reported.
_PROPER = r"[A-Z][\w'-]*(?:[ ][A-Z][\w'-]*){0,3}"  # "Indian", "United Kingdom"

# (entity, label, value, case-insensitive value?)
LABELED_TERMS = [
    ("SEX_LIFE_OR_ORIENTATION", r"(?:sexual\s+)?orientation", r"gay", True),
    ("GENDER", r"gender|sex",
     r"male|female|man|woman|M|F|X|non-?binary|transgender|trans\s+(?:man|woman)", True),
    ("CITIZENSHIP_IMMIGRATION_STATUS",
     r"citizenship|immigration\s+status|visa\s+(?:status|type)|residency\s+status",
     _PROPER, False),
    ("NATIONAL_ORIGIN",
     r"nationality|national\s+origin|country\s+of\s+(?:birth|origin)|place\s+of\s+birth"
     r"|ancestry", _PROPER, False),
]

_LABELED_PATTERNS = [
    (entity, re.compile(
        rf"(?<![\w-])(?i:{label})\s*(?:(?i:is)\s+|[:=-]\s*)"
        rf"({'(?i:' + value + ')' if ignore_case else value})(?![\w-])"
    ))
    for entity, label, value, ignore_case in LABELED_TERMS
]


class SensitiveTermDetector:
    name = "sensitive_terms/0.2.0"

    def detect(self, segment: Segment) -> list[Detection]:
        labeled = [
            Detection(
                segment_id=segment.id,
                start=match.start(1),
                end=match.end(1),
                entity=entity,
                detector=self.name,
                validation="label_and_value_requires_linkage_review",
            )
            for entity, pattern in _LABELED_PATTERNS
            for match in pattern.finditer(segment.text)
        ]
        return labeled + [
            Detection(
                segment_id=segment.id,
                start=match.start(),
                end=match.end(),
                entity=entity,
                detector=self.name,
                validation="keyword_only_requires_linkage_review",
            )
            for entity, pattern in _PATTERNS.items()
            for match in pattern.finditer(segment.text)
        ]
