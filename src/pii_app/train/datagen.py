"""Synthetic training data for the model (gap T28a).

    privacy-scan datagen --n 5000 --hard-negative-ratio 0.25 --seed 1 --out data/synthetic/train.jsonl

One JSON document per line:

    {"doc_id": "s-000001", "source_type": "email", "text": "...",
     "spans": [{"start": 5, "end": 16, "label": "person"}],
     "meta": {"lang": "en", "synthetic": true, "family": "email", "hard_negative": false}}

Offsets are Python character offsets into "text"; labels are GLiNER2 label names. A hard
negative has no spans: it holds what the stock model mistakes for personal data (the
benign corpus, gap T31). Every value is generated here; nothing is read from any source.

Kept apart from the evaluation corpora in data/gold and data/benign: other templates and word lists, and
the output is never written under a gold directory. English only.
"""

import json
import random
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

FIRST = ["Nora", "Idris", "Camila", "Mateus", "Sunita", "Farid", "Greta", "Tomasz", "Aiko",
         "Bongani", "Elif", "Rahul", "Maeve", "Yusuf", "Linh", "Oksana", "Dmitri", "Zainab"]
LAST = ["Verma", "Castillo", "Olsen", "Petrov", "Nakamura", "Mbeki", "Demir", "Kowalski",
        "Fernandez", "Ghosh", "Byrne", "Aziz", "Tran", "Hoffman", "Banerjee", "Solberg"]
STREETS = ["Canal Street", "Birch Lane", "Temple Road", "Harbour Row", "Juniper Close",
           "Market Square", "Old Mill Lane", "Cedar Drive"]
ORGANISATIONS = ["Barclay Logistics", "Hamilton Foods", "Lloyd Marine", "Carnegie Library",
                 "Franklin Institute", "Nelson Timber", "Curie Laboratories", "Raleigh Cycles"]
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
# gap T34: values for the labels beyond names, addresses, dates and accounts.
NATIONALITIES = ["Ghanaian", "Finnish", "Chilean", "Thai", "Moroccan", "Polish"]
COUNTRIES = ["Ghana", "Finland", "Chile", "Thailand", "Morocco", "Poland"]
WORDS = ["anchor", "willow", "silver", "comet", "amber", "ridge", "falcon", "meadow"]
RELIGIONS = ["Muslim", "Methodist", "Jain", "Orthodox Christian", "Baha'i"]
ETHNICITIES = ["Zulu", "Punjabi", "Sami", "Hmong", "Catalan"]
CONDITIONS = ["migraine", "eczema", "coeliac disease", "glaucoma", "sciatica"]
MEDICATIONS = ["amoxicillin", "omeprazole", "sertraline", "atorvastatin", "naproxen"]
UNIONS = ["Nurses Guild", "Postal Workers Union", "Miners Federation"]
PARTIES = ["the Centre Party", "the Social Democrats", "the Conservative Party"]
STATUSES = ["refugee", "work permit holder", "naturalised citizen"]
# Without the article: the value is "2016 caution for trespass" (gap T36).
OFFENCES = ["2016 caution for trespass", "2020 conviction for burglary",
            "2012 fine for vandalism"]
ALIASES = ["Ghost", "Ace", "Tiny", "Blue"]
# gap T67: places named with no person in sight (a depot, a port, where goods ship from)
TRADE_CITIES = ["Rotterdam", "Gdansk", "Tampere", "Durban", "Valencia", "Osaka", "Halifax", "Antwerp"]

# Directories that hold evaluation (gold) data: never written to, never trained on.
GOLD_DIRECTORIES = (("data", "gold"), ("data", "benign"), ("tests", "fixtures"))  # gap T35b, T35c


class Doc:
    """Text built piece by piece, recording the exact span of each labelled value."""

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.length = 0
        self.spans: list[dict[str, Any]] = []

    def t(self, text: str) -> "Doc":
        self.parts.append(text)
        self.length += len(text)
        return self

    def s(self, label: str, value: str) -> "Doc":
        self.spans.append({"start": self.length, "end": self.length + len(value), "label": label})
        return self.t(value)

    def address(self, pieces: list[tuple[str | None, str]]) -> "Doc":
        """A whole address and, inside it, each labelled part. The stock model reports
        the parts; a model trained on the whole address alone stops doing so."""
        start = self.length
        for label, text in pieces:
            if label is None:
                self.t(text)
            else:
                self.s(label, text)
        self.spans.append({"start": start, "end": self.length, "label": "address"})
        return self

    @property
    def text(self) -> str:
        return "".join(self.parts)


class Values:
    """Generated values; every call draws from the one seeded generator."""

    def __init__(self, rng: random.Random) -> None:
        self.r = rng

    def person(self) -> str:
        return f"{self.r.choice(FIRST)} {self.r.choice(LAST)}"

    def email(self, person: str) -> str:
        first, last = person.lower().split()
        return f"{first}.{last}{self.r.randint(1, 99)}@example.{self.r.choice(['org', 'net'])}"

    def username(self, person: str) -> str:
        first, last = person.lower().split()
        return f"{first[0]}{last}{self.r.randint(10, 99)}"

    def phone(self) -> str:
        return self.r.choice([
            f"({self.r.randint(200, 989)}) 555-01{self.r.randint(10, 99)}",
            f"+44 20 7946 0{self.r.randint(100, 999)}",
            f"+91 {self.r.choice('6789')}{self.r.randint(1000, 9999)} {self.r.randint(10000, 99999)}",
        ])

    def address(self) -> list[tuple[str | None, str]]:
        """(label or None for a separator, text) pieces of one address."""
        street = ("street_address", f"{self.r.randint(1, 320)} {self.r.choice(STREETS)}")
        return self.r.choice([
            [street, (None, ", "), ("city", "Nagpur"), (None, " "),
             ("postal_code", f"4400{self.r.randint(10, 99)}")],
            [street, (None, ", "), ("city", "Portland"), (None, ", "),
             ("state_or_region", "OR"), (None, " "), ("postal_code", f"972{self.r.randint(10, 99)}")],
            [street, (None, ", "), ("city", "Bristol"), (None, " "),
             ("postal_code", f"BS{self.r.randint(1, 9)} {self.r.randint(1, 9)}DJ")],
        ])

    def day(self, first_year: int, last_year: int) -> str:
        year = self.r.randint(first_year, last_year)
        month, dom = self.r.randint(1, 12), self.r.randint(1, 28)
        return self.r.choice([f"{dom} {MONTHS[month - 1]} {year}", f"{year}-{month:02d}-{dom:02d}",
                              f"{MONTHS[month - 1]} {dom}, {year}", f"{dom:02d}/{month:02d}/{year}"])

    def digits(self, count: int) -> str:
        return str(self.r.randint(1, 9)) + "".join(
            str(self.r.randint(0, 9)) for _ in range(count - 1))

    def account(self) -> str:
        return self.r.choice([self.digits(self.r.randint(10, 14)), f"ACC-{self.digits(8)}"])

    def passport(self) -> str:
        return f"{self.r.choice('ABCDEFGHJKLMNPRSTUVWXYZ')}{self.digits(7)}"

    def card(self, valid: bool = True) -> str:
        """16 digits in groups of four; valid: passes the Luhn check, otherwise fails it."""
        while True:
            value = "4" + "".join(str(self.r.randint(0, 9)) for _ in range(15))
            if _luhn(value) == valid:
                return " ".join(value[i:i + 4] for i in range(0, 16, 4))

    def iban(self) -> str:
        bban = "".join(self.r.choice("ABCDEFGHJKLMNPRSTUVWXYZ") for _ in range(4)) + self.digits(14)
        numeric = "".join(str(int(char, 36)) for char in bban + "GB00")
        value = f"GB{98 - int(numeric) % 97:02d}{bban}"
        return " ".join(value[i:i + 4] for i in range(0, len(value), 4))

    def routing(self) -> str:
        """Nine digits that pass the ABA checksum."""
        while True:
            value = self.digits(9)
            d = [int(char) for char in value]
            if (3 * (d[0] + d[3] + d[6]) + 7 * (d[1] + d[4] + d[7]) + d[2] + d[5] + d[8]) % 10 == 0:
                return value

    def secret(self, length: int) -> str:
        return "".join(self.r.choice("abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789")
                       for _ in range(length))

    def hexes(self, count: int) -> str:
        return "".join(self.r.choice("0123456789abcdef") for _ in range(count))

    def uuid(self) -> str:
        return (f"{self.hexes(8)}-{self.hexes(4)}-4{self.hexes(3)}-"
                f"b{self.hexes(3)}-{self.hexes(12)}")

    def version(self) -> str:
        return f"{self.r.randint(1, 12)}.{self.r.randint(0, 30)}.{self.r.randint(0, 60)}"

    def timestamp(self) -> str:
        return (f"{self.r.randint(2023, 2026)}-{self.r.randint(1, 12):02d}-"
                f"{self.r.randint(1, 28):02d}T{self.r.randint(0, 23):02d}:"
                f"{self.r.randint(0, 59):02d}:{self.r.randint(0, 59):02d}Z")


def _luhn(value: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(value)):
        digit = int(char)
        if index % 2:
            digit = digit * 2 - 9 if digit > 4 else digit * 2
        total += digit
    return total % 10 == 0


# --- Documents with a person in them --------------------------------------------------------

def _email(v: Values) -> tuple[str, Doc]:
    sender, recipient = v.person(), v.person()
    return "email", (
        Doc().t("From: ").s("person", sender).t(" <").s("email", v.email(sender)).t(">\nTo: ")
        .s("person", recipient).t("\nSubject: Updated contact details\n\nHello,\n\n")
        .t("Please use my new number, ").s("phone_number", v.phone())
        .t(", from next week. My postal address is now ").address(v.address())
        .t(".\n\nBest regards,\n").s("person", sender).t("\n"))


def _ticket(v: Values) -> tuple[str, Doc]:
    customer = v.person()
    return "file", (
        Doc().t(f"Ticket #{v.digits(5)} opened {v.timestamp()}\nCustomer: ").s("person", customer)
        .t("\nLogin: ").s("username", v.username(customer)).t("\nCallback number: ")
        .s("phone_number", v.phone()).t("\nIssue: cannot sign in since the last update. ")
        .t("Identity checked against date of birth ").s("date_of_birth", v.day(1950, 2004))
        .t(".\nNext contact agreed for ").s("date", v.day(2025, 2026)).t(".\n"))


def _plain_address(v: Values) -> str:
    """gap T67: an address of the same forms as a person's, unlabelled: an organisation's."""
    return "".join(text for _, text in v.address())


def _invoice(v: Values) -> tuple[str, Doc]:
    customer = v.person()
    # gap T67: the supplier's own address is not personal data; the customer's is
    return "file", (
        Doc().t(f"{v.r.choice(ORGANISATIONS)}, {_plain_address(v)}\n")
        .t(f"Invoice {v.digits(6)}\nBill to: ").s("person", customer).t("\n")
        .address(v.address()).t("\nPaid with card ").s("card_number", v.card())
        .t(f".\nItems: {v.r.randint(1, 9)} x standard service plan.\n")
        .t("Refunds go to account ").s("account_number", v.account()).t(".\n"))


def _contract(v: Values) -> tuple[str, Doc]:
    tenant = v.person()
    return "file", (
        Doc().t("This agreement is made between ").t(v.r.choice(ORGANISATIONS))
        .t(' ("the Landlord") and ').s("person", tenant).t(", born ")
        .s("date_of_birth", v.day(1950, 2004)).t(", holder of passport ")
        .s("passport_number", v.passport()).t(", residing at ").address(v.address())
        .t(' ("the Tenant"). The tenancy begins on ').s("date", v.day(2025, 2026))
        .t(" and runs for twelve months.\n"))


def _csv(v: Values) -> tuple[str, Doc]:
    doc = Doc().t("full_name,email,phone,date_of_birth,account\n")
    for _ in range(v.r.randint(3, 6)):
        person = v.person()
        (doc.s("person", person).t(",").s("email", v.email(person)).t(",")
         .s("phone_number", v.phone()).t(",").s("date_of_birth", v.day(1950, 2004)).t(",")
         .s("account_number", v.account()).t("\n"))
    return "file", doc


def _log(v: Values) -> tuple[str, Doc]:
    doc = Doc()
    for _ in range(v.r.randint(3, 5)):
        person = v.person()
        (doc.t(f"{v.timestamp()} INFO login ok user=").s("username", v.username(person))
         .t(" email=").s("email", v.email(person))
         .t(f" status={v.r.choice([200, 201, 302])} duration={v.r.randint(5, 900)}ms\n"))
    return "file", doc


def _chat(v: Values) -> tuple[str, Doc]:
    customer = v.person()
    return "file", (
        Doc().t("agent: Thanks for waiting. Who am I speaking with?\ncustomer: This is ")
        .s("person", customer).t(".\nagent: And your date of birth, for security?\ncustomer: ")
        .s("date_of_birth", v.day(1950, 2004)).t("\nagent: Where should we send the letter?\n")
        .t("customer: To ").address(v.address()).t(", please.\nagent: Done. We will call ")
        .s("phone_number", v.phone()).t(" on ").s("date", v.day(2025, 2026))
        # gap T77: an account named in a chat (lora-6 lost one when asked with every label)
        .t(" to confirm the transfer from account ").s("account_number", v.account()).t(".\n"))


def _identity(v: Values) -> tuple[str, Doc]:
    first, last = v.r.choice(FIRST), v.r.choice(LAST)
    return "file", (
        Doc().t("Applicant details\nGiven name: ").s("first_name", first).t("\nFamily name: ")
        .s("last_name", last).t("\nCitizenship: ").s("nationality", v.r.choice(NATIONALITIES))
        .t("\nLives in: ").s("country", v.r.choice(COUNTRIES)).t("\nNational identity no. ")
        .s("national_id_number", f"ID{v.digits(10)}").t("\nDriver's licence no. ")
        .s("drivers_license_number", f"{v.r.choice('ABCDEFGH')}{v.digits(3)}-{v.digits(4)}-{v.digits(4)}")
        # gap T77: an EIN's shape; the SSN shape (3-2-4) taught the model SSNs were tax IDs
        .t("\nTaxpayer number: ").s("tax_id", f"{v.digits(2)}-{v.digits(7)}")
        .t("\n"))


# gap T77: identifiers the model mistyped (lora-5 calibration): Indian IDs read as accounts, an
# SSN as a tax ID, a UPI handle as a username, a vehicle number as a driving licence. Each is
# labelled by the model's own label for its kind (national_id_number, tax_id, account_number);
# a UPI handle and a vehicle number have no label of the model's and are left unlabelled (the
# rules find them by their own types). No bare reference numbers beside them: shaped like an
# account number and unlabelled, they cost lora-6 an account the model had found before.
STATES = ["MH", "KA", "DL", "TN", "GJ", "WB"]
BANKS = ["okhdfc", "oksbi", "ybl", "paytm", "okicici"]


def _vehicle(v: Values) -> str:
    return f"{v.r.choice(STATES)}{v.r.randint(1, 50):02d}{v.r.choice('ABCDEFGHJK')}{v.r.choice('ABCDEFGHJK')}{v.digits(4)}"


def _india_kyc(v: Values) -> tuple[str, Doc]:
    person = v.person()
    first = person.split()[0].lower()
    aadhaar = f"{v.r.randint(2, 9)}{v.digits(3)} {v.digits(4)} {v.digits(4)}"
    abha = f"{v.digits(2)}-{v.digits(4)}-{v.digits(4)}-{v.digits(4)}" if v.r.random() < 0.5 else v.digits(14)
    pan = "".join(v.r.choice("ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(3)) + "P" + person.split()[1][0].upper() \
        + v.digits(4) + v.r.choice("ABCDEFGHJKLMNPQRSTUVWXYZ")
    return "file", (
        Doc().t("Onboarding checklist for ").s("person", person).t("\nPAN card: ").s("tax_id", pan)
        .t("\nAadhaar ref: ").s("national_id_number", aadhaar)
        .t("\nEPF UAN ").s("national_id_number", v.digits(12))
        .t("\nHealth account (ABHA): ").s("national_id_number", abha)
        .t("\nCentral KYC id ").s("national_id_number", v.digits(14))
        .t("\nSalary account ").s("account_number", v.account())
        .t(f"\nPayments to UPI handle {first}{v.r.randint(1, 99)}@{v.r.choice(BANKS)}"
           f"\nCar registration {_vehicle(v)}\n"))


def _us_tax(v: Values) -> tuple[str, Doc]:
    person = v.person()
    doc = Doc().t("W-9 received from ").s("person", person).t(".\nSSN: ") \
        .s("national_id_number", f"{v.r.randint(100, 665)}-{v.digits(2)}-{v.digits(4)}")
    if v.r.random() < 0.5:
        doc.t("\nEmployer EIN ").s("tax_id", f"{v.digits(2)}-{v.digits(7)}")
    else:
        doc.t("\nITIN ").s("tax_id", f"9{v.digits(2)}-7{v.digits(1)}-{v.digits(4)}")
    return "file", doc.t(".\n")


def _fleet(v: Values) -> tuple[str, Doc]:
    """No personal data: vehicles and job references of a depot."""
    lines = [f"{_vehicle(v)} serviced, job {v.digits(12)}" for _ in range(v.r.randint(2, 4))]
    return "file", Doc().t(f"Depot log, {v.r.choice(TRADE_CITIES)}\n" + "\n".join(lines) + "\n")


def _payment(v: Values) -> tuple[str, Doc]:
    return "file", (
        Doc().t("Standing order set up. Card ").s("card_number", v.card()).t(" (valid to ")
        .s("card_expiry", f"{v.r.randint(1, 12):02d}/{v.r.randint(2027, 2031)}").t(", CVV ")
        .s("card_cvv", v.digits(3)).t(") is charged monthly.\nPayouts are sent to ")
        .s("iban", v.iban()).t(", routing ").s("routing_number", v.routing()).t(".\n"))


def _access(v: Values) -> tuple[str, Doc]:
    person = v.person()
    return "file", (
        Doc().t("New starter account\nuser id: ").s("username", v.username(person))
        .t("\ninitial password: ")
        .s("password", f"{v.r.choice(WORDS)}{v.r.randint(10, 99)}{v.r.choice(WORDS).title()}#")
        .t("\nservice token: ").s("api_key", f"tok_{v.secret(28)}").t("\nallowed from ")
        .s("ip_address", f"198.51.100.{v.r.randint(1, 254)}").t(" only\n"))


def _health(v: Values) -> tuple[str, Doc]:
    return "file", (
        Doc().t("Clinic summary. The patient is a ").s("age", str(v.r.randint(18, 85)))
        .t("-year-old ").s("gender", v.r.choice(["woman", "man", "non-binary person"]))
        .t(" of ").s("ethnicity", v.r.choice(ETHNICITIES)).t(" background, ")
        .s("religion", v.r.choice(RELIGIONS)).t(" by faith.\nHistory of ")
        .s("medical_condition", v.r.choice(CONDITIONS)).t("; currently taking ")
        .s("medication", v.r.choice(MEDICATIONS)).t(".\nBelongs to the ")
        .s("trade_union_membership", v.r.choice(UNIONS)).t(". Served as an ")
        .s("veteran_status", v.r.choice(["air force veteran", "army reservist"])).t(".\n"))


def _case(v: Values) -> tuple[str, Doc]:
    return "file", (
        Doc().t("Background check notes\nVotes for ").s("political_affiliation", v.r.choice(PARTIES))
        .t(". Describes self as ").s("sexual_orientation", v.r.choice(["lesbian", "straight", "queer"]))
        .t(".\nResidence basis: ").s("citizenship_or_immigration_status", v.r.choice(STATUSES))
        .t(".\nPolice record shows a ").s("criminal_record", v.r.choice(OFFENCES))
        .t(".\nAlso goes by ").s("alias", f"{v.r.choice(ALIASES)} {v.r.choice(LAST)}").t(".\n"))


# --- Hard negatives: no person, no span -----------------------------------------------------

def _http_log(v: Values) -> tuple[str, Doc]:
    lines = [f"{v.timestamp()} INFO request_id={v.uuid()} "
             f"status={v.r.choice([200, 204, 301, 400, 404, 500, 503])} "
             f"port={v.r.choice([80, 443, 8080])} duration={v.r.randint(1, 900)}ms"
             for _ in range(v.r.randint(3, 6))]
    return "file", Doc().t("\n".join(lines) + f"\ncommit {v.hexes(40)} deployed\n")


def _orders(v: Values) -> tuple[str, Doc]:
    return "file", Doc().t(
        f"Order {v.r.randint(100, 899)}-{v.r.randint(10, 99)}-{v.r.randint(1000, 9999)} for "
        f"{v.r.choice(ORGANISATIONS)}.\nPart PN-{v.digits(5)}, quantity {v.r.randint(1, 400)}.\n"
        f"Batch reference {v.card(valid=False)}.\nTracking {v.digits(12)}, "
        f"ticket #{v.digits(4)}.\n")


def _release(v: Values) -> tuple[str, Doc]:
    return "file", Doc().t(
        f"Release {v.version()} replaces {v.version()}.\nShipped on {v.r.choice(WEEKDAYS)}; "
        f"the next build is due on {v.r.choice(WEEKDAYS)}.\nBuild {v.digits(8)} fixes issue "
        f"#{v.digits(4)}.\n")


def _settings(v: Values) -> tuple[str, Doc]:
    return "file", Doc().t(
        f"MAX_RETRIES={v.r.randint(1, 9)}\nTIMEOUT_MS={v.r.randint(500, 9000)}\n"
        f"FEATURE_SEARCH={v.r.choice(['true', 'false'])}\n"
        f"FEATURE_EXPORT={v.r.choice(['true', 'false'])}\nSCHEMA_VERSION={v.version()}\n"
        f"DEPLOY_ID={v.uuid()}\n")


def _catalogue(v: Values) -> tuple[str, Doc]:
    stem = "978" + "".join(str(v.r.randint(0, 9)) for _ in range(9))
    check = (10 - sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(stem)) % 10) % 10
    return "file", Doc().t(
        f"Catalogue entry {v.digits(6)}: ISBN {stem[:3]}-{stem[3]}-{stem[4:7]}-{stem[7:12]}-"
        f"{check}, {v.r.randint(80, 900)} pages, edition {v.r.randint(1, 9)}.\n"
        f"Shelf {v.r.choice('ABCDEFGH')}{v.r.randint(1, 40)}, checksum {v.hexes(32)}.\n")


def _organisations(v: Values) -> tuple[str, Doc]:
    first, second = v.r.sample(ORGANISATIONS, 2)
    return "file", Doc().t(
        f"{first} and {second} signed a supply agreement. {first} will open "
        f"{v.r.randint(2, 30)} depots, and {second} closes its site every "
        f"{v.r.choice(WEEKDAYS)}.\n")


def _supplier(v: Values) -> tuple[str, Doc]:
    """gap T67: an organisation's letterhead, registered office and invoice dates; no person."""
    return "file", Doc().t(
        f"{v.r.choice(ORGANISATIONS)} Ltd\nRegistered office: {_plain_address(v)}\n"
        f"Company no. {v.digits(8)}\nInvoice {v.digits(6)} dated {v.day(2024, 2026)}, payment due "
        f"{v.day(2024, 2026)}.\n{v.r.randint(2, 40)} pallets dispatched from "
        f"{v.r.choice(TRADE_CITIES)} on {v.r.choice(WEEKDAYS)}.\n")


def _operations(v: Values) -> tuple[str, Doc]:
    """gap T67: places and a schedule, with no person in them."""
    first, second, third = v.r.sample(TRADE_CITIES, 3)
    return "file", Doc().t(
        f"The {first} depot moves to the {second} site on {v.day(2025, 2026)}. "
        f"The quarterly stock count closes on {v.day(2025, 2026)}; freight from {third} "
        f"arrives every {v.r.choice(WEEKDAYS)}. Warehouse {v.r.choice('ABCD')}{v.r.randint(1, 9)} "
        f"reopens in {v.r.choice(MONTHS)}.\n")


def _hours(v: Values) -> str:
    first, last = sorted(v.r.sample(range(6), 2))  # Monday..Saturday, in week order
    return f"{WEEKDAYS[first]} to {WEEKDAYS[last]}, {v.r.randint(7, 10)}:00-{v.r.randint(16, 20)}:00"


def _branches(v: Values) -> tuple[str, Doc]:
    """gap T68: an organisation's premises with its trading hours; no person (a branch finder,
    a "find us" footer, a directory entry)."""
    first, second = v.r.sample(ORGANISATIONS, 2)
    layouts = [
        f"Branch finder\n{first}\n{_plain_address(v)}\nHours: {_hours(v)}\n\n{second}\n"
        f"{_plain_address(v)}\nHours: {_hours(v)}; closed on {v.r.choice(WEEKDAYS)}s\n",
        f"Find us at {_plain_address(v)}. {first} is staffed {_hours(v)}; parking at the rear.\n",
        f"{first} | {_plain_address(v)} | trading hours {_hours(v)}\n"
        f"{second} | {_plain_address(v)} | trading hours {_hours(v)}\n",
    ]
    return "file", Doc().t(v.r.choice(layouts))


def _policy(v: Values) -> tuple[str, Doc]:
    """Talks about passwords, keys, cards and tax without containing one."""
    return "file", Doc().t(
        f"Passwords must have at least {v.r.randint(10, 16)} characters and are changed every "
        f"{v.r.choice([60, 90, 180])} days. API keys rotate each quarter. Card payments are "
        f"accepted; tax is charged at {v.r.randint(5, 25)}%. Devices must be rated IP"
        f"{v.r.choice([54, 65, 67])}. A passport or driving licence is checked at the desk, "
        f"and no medical or union details are kept.\n")


PERSON_FAMILIES: tuple[Callable[[Values], tuple[str, Doc]], ...] = (
    _email, _ticket, _invoice, _contract, _csv, _log, _chat,
    _identity, _payment, _access, _health, _case,
    _india_kyc, _us_tax)  # gap T77
NEGATIVE_FAMILIES: tuple[Callable[[Values], tuple[str, Doc]], ...] = (
    _http_log, _orders, _release, _settings, _catalogue, _organisations, _policy,
    _supplier, _operations,  # gap T67
    _branches,  # gap T68
    _fleet)  # gap T77


def generate(count: int, hard_negative_ratio: float = 0.25,
             seed: int = 1) -> Iterator[dict[str, Any]]:
    """`count` documents, round(count * hard_negative_ratio) of them hard negatives, in a
    shuffled order. The same arguments give the same documents."""
    if count < 1:
        raise ValueError("n must be at least 1")
    if not 0 <= hard_negative_ratio <= 1:
        raise ValueError("hard-negative-ratio must be between 0 and 1")
    rng = random.Random(seed)
    values = Values(rng)
    negatives = round(count * hard_negative_ratio)
    kinds = [True] * negatives + [False] * (count - negatives)
    rng.shuffle(kinds)
    for index, negative in enumerate(kinds, start=1):
        family = rng.choice(NEGATIVE_FAMILIES if negative else PERSON_FAMILIES)
        source_type, doc = family(values)
        yield {
            "doc_id": f"s-{index:06d}", "source_type": source_type, "text": doc.text,
            "spans": doc.spans,
            "meta": {"lang": "en", "synthetic": True, "family": family.__name__.lstrip("_"),
                     "hard_negative": negative},
        }


def in_gold_directory(path: Path) -> bool:
    parts = path.resolve().parts
    return any(parts[i:i + len(gold)] == gold
               for gold in GOLD_DIRECTORIES for i in range(len(parts)))


def write(path: Path, count: int, hard_negative_ratio: float = 0.25,
          seed: int = 1) -> dict[str, Any]:
    """Write the documents as JSONL; returns counts only."""
    if in_gold_directory(path):
        raise ValueError("training data is never written under an evaluation directory")
    path.parent.mkdir(parents=True, exist_ok=True)
    documents = negatives = spans = 0
    with path.open("w", encoding="utf-8") as out:
        for document in generate(count, hard_negative_ratio, seed):
            out.write(json.dumps(document, ensure_ascii=False) + "\n")
            documents += 1
            negatives += document["meta"]["hard_negative"]
            spans += len(document["spans"])
    return {"documents": documents, "hard_negatives": negatives, "spans": spans}
