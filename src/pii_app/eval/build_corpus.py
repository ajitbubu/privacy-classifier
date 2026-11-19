"""Build the synthetic evaluation corpus (deterministic; no real data).

    .venv/bin/python -m pii_app.eval.build_corpus

Writes data/gold/rules/corpus/*.txt|csv and data/gold/rules/gold.json, the model corpus to
data/gold/model/ and the benign corpus to data/benign/ (gap T35b). Gold lists the
personal data each document is meant to contain; negatives (look-alike numbers
without labels or with bad checksums) are deliberately absent from gold.
Values are generated, never copied from real records.
"""

import json
import random
from pathlib import Path

from pii_app.detectors.detect import luhn
from pii_app.detectors.identifiers import _GSTIN_CHARS, aadhaar_valid

ROOT = Path(__file__).resolve().parents[3]  # the repository
HERE = ROOT / "data"
RULES, MODEL, BENIGN = HERE / "gold" / "rules", HERE / "gold" / "model", HERE / "benign"
rng = random.Random(20261112)

FIRST = ["Asha", "Ravi", "Meera", "Arjun", "Kavya", "Sam", "Lena", "Omar", "Priya", "Tom"]
LAST = ["Rao", "Iyer", "Shah", "Khan", "Das", "Lee", "Moss", "Park", "Nair", "Bell"]


def aadhaar() -> str:
    while True:
        stem = str(rng.randint(2, 9)) + "".join(str(rng.randint(0, 9)) for _ in range(10))
        for check in "0123456789":
            if aadhaar_valid(stem + check):
                value = stem + check
                return f"{value[:4]} {value[4:8]} {value[8:]}"


def bad_aadhaar() -> str:
    while True:
        value = str(rng.randint(2, 9)) + "".join(str(rng.randint(0, 9)) for _ in range(11))
        if not aadhaar_valid(value):
            return f"{value[:4]} {value[4:8]} {value[8:]}"


def pan() -> str:
    letters = "".join(rng.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ") for _ in range(3))
    return f"{letters}P{rng.choice('ABCDEFGHIJKLMNOPQRSTUVWXYZ')}{rng.randint(1000, 9999)}" \
           f"{rng.choice('ABCDEFGHIJKLMNOPQRSTUVWXYZ')}"


def card() -> str:
    while True:
        digits = "4" + "".join(str(rng.randint(0, 9)) for _ in range(15))
        if luhn(digits):
            return " ".join(digits[i:i + 4] for i in range(0, 16, 4))


def ssn() -> str:
    return f"{rng.randint(100, 665)}-{rng.randint(10, 99)}-{rng.randint(1000, 9999)}"


def email(first: str, last: str) -> str:
    return f"{first.lower()}.{last.lower()}{rng.randint(1, 99)}@example.com"


def us_phone() -> str:
    return f"555-{rng.randint(100, 999)}-{rng.randint(1000, 9999)}"


def in_mobile() -> str:
    return f"+91 {rng.choice('6789')}{rng.randint(1000, 9999)} {rng.randint(10000, 99999)}"


def gstin() -> str:
    state = f"{rng.randint(1, 37):02d}"
    stem = state + pan() + str(rng.randint(1, 9)) + "Z"
    total = 0
    for index, char in enumerate(stem):
        product = _GSTIN_CHARS.index(char) * (2 if index % 2 else 1)
        total += product // 36 + product % 36
    return stem + _GSTIN_CHARS[(36 - total % 36) % 36]


def digits(n: int) -> str:
    return str(rng.randint(1, 9)) + "".join(str(rng.randint(0, 9)) for _ in range(n - 1))


def ip() -> str:
    return f"10.{rng.randint(0, 255)}.{rng.randint(0, 255)}.{rng.randint(1, 254)}"


def text_doc(index: int) -> tuple[str, str, dict[str, str]]:
    first, last = rng.choice(FIRST), rng.choice(LAST)
    values = {
        "EMAIL": email(first, last), "US_SSN": ssn(), "IN_AADHAAR": aadhaar(),
        "IN_PAN": pan(), "PAYMENT_CARD": card(), "PHONE": us_phone(), "IP_ADDRESS": ip(),
    }
    body = (
        f"Customer record {index}\n"
        f"Contact email: {values['EMAIL']}\n"
        f"SSN: {values['US_SSN']}\n"
        f"Aadhaar: {values['IN_AADHAAR']}\n"
        f"PAN: {values['IN_PAN']}\n"
        f"Card number {values['PAYMENT_CARD']} on file.\n"
        f"Phone {values['PHONE']}.\n"
        f"Last login from {values['IP_ADDRESS']}.\n"
        # Negatives: an invoice number with a failing checksum and no label.
        f"Invoice {bad_aadhaar()} paid.\n"
    )
    return f"doc{index:02d}.txt", body, values


def india_doc(index: int) -> tuple[str, str, dict[str, str]]:
    first, last = rng.choice(FIRST), rng.choice(LAST)
    values = {
        "EMAIL": email(first, last), "IN_AADHAAR": aadhaar(), "PHONE": in_mobile(),
        "IN_GSTIN": gstin(), "IN_UPI_ID": f"{first.lower()}{rng.randint(1, 99)}@okaxis",
        "IN_UAN": digits(12), "IN_ABHA": digits(14), "IN_CKYC": digits(14),
        "VEHICLE_ID": f"MH{rng.randint(1, 50):02d}AB{rng.randint(1000, 9999)}",
    }
    body = (
        f"KYC note {index}: applicant email {values['EMAIL']}, mobile {values['PHONE']}.\n"
        f"UIDAI Aadhaar number {values['IN_AADHAAR']} verified.\n"
        f"Employer GSTIN {values['IN_GSTIN']}.\n"
        f"UPI: {values['IN_UPI_ID']}\n"
        f"UAN {values['IN_UAN']}\n"
        f"ABHA number {values['IN_ABHA']}\n"
        f"CKYC: {values['IN_CKYC']}\n"
        f"Vehicle number {values['VEHICLE_ID']}\n"
        f"Reference {digits(14)} (not an ID).\n"
    )
    return f"kyc{index:02d}.txt", body, values


def csv_doc(index: int) -> tuple[str, str, list[tuple[str, str]]]:
    rows, gold = [], []
    for _ in range(5):
        first, last = rng.choice(FIRST), rng.choice(LAST)
        value_email, value_phone = email(first, last), us_phone()
        rows.append(f"{first} {last},{value_email},{value_phone}")
        gold += [("EMAIL", value_email), ("PHONE", value_phone)]
    return f"table{index:02d}.csv", "name,email,phone\n" + "\n".join(rows) + "\n", gold


def main() -> None:
    corpus = RULES / "corpus"
    corpus.mkdir(exist_ok=True)
    for old in corpus.iterdir():
        old.unlink()
    gold = {}
    for index in range(20):
        name, body, values = text_doc(index)
        (corpus / name).write_text(body, encoding="utf-8")
        gold[name] = sorted(values.items())
    for index in range(10):
        name, body, values = india_doc(index)
        (corpus / name).write_text(body, encoding="utf-8")
        gold[name] = sorted(values.items())
    for index in range(10):
        name, body, items = csv_doc(index)
        (corpus / name).write_text(body, encoding="utf-8")
        gold[name] = sorted(items)
    (RULES / "gold.json").write_text(json.dumps(gold, indent=1, sort_keys=True) + "\n")
    print(f"{len(gold)} documents, {sum(len(v) for v in gold.values())} gold values")

    # gap T21: the model corpus has its own seed, so the rules corpus above is unchanged.
    model_corpus = MODEL / "corpus"
    model_corpus.mkdir(exist_ok=True)
    for old in model_corpus.iterdir():
        old.unlink()
    model_gold = {}
    for name, body, items in model_docs():
        (model_corpus / name).write_text(body, encoding="utf-8")
        model_gold[name] = sorted(items)
    (MODEL / "gold.json").write_text(json.dumps(model_gold, indent=1, sort_keys=True) + "\n")
    print(f"{len(model_gold)} model documents, "
          f"{sum(len(v) for v in model_gold.values())} gold values")

    # gap T31: documents with no personal data; whatever is reported there is wrong.
    benign_corpus = BENIGN / "corpus"
    benign_corpus.mkdir(exist_ok=True)
    for old in benign_corpus.iterdir():
        old.unlink()
    benign = benign_docs()
    for name, body in benign:
        (benign_corpus / name).write_text(body, encoding="utf-8")
    (BENIGN / "gold.json").write_text(
        json.dumps({name: [] for name, _ in benign}, indent=1, sort_keys=True) + "\n")
    print(f"{len(benign)} benign documents")


# --- Model corpus (gap T21) ------------------------------------------------------------
# What the rules cannot find and the models are for: names, free-form addresses, dates and
# account numbers, in forms, letters and chat. Organisation names (Northwind Savings, City
# General Hospital) are deliberately absent from gold: a PERSON finding on them is a false
# positive. Every value is generated.

MODEL_FIRST = ["Asha", "Ravi", "Meera", "Arjun", "Kavya", "Sam", "Lena", "Omar", "Priya", "Tom",
               "Chen", "Fatima", "Diego", "Ingrid", "Kwame", "Yuki"]
MODEL_LAST = ["Rao", "Iyer", "Shah", "Khan", "Das", "Lee", "Moss", "Park", "Nair", "Bell",
              "Okafor", "Lindqvist", "Moreno", "Tanaka", "Haddad", "Novak"]
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]
STREETS = ["Lake View Road", "Elm Street", "Station Road", "Park Avenue", "Church Lane",
           "Mill Street", "Hill Crescent", "Orchard Way"]


# gap T34: word lists for the labels beyond names, addresses, dates and accounts.
EVAL_NATIONALITIES = ["Kenyan", "Norwegian", "Peruvian", "Vietnamese", "Jordanian"]
EVAL_COUNTRIES = ["Kenya", "Norway", "Peru", "Vietnam", "Jordan"]
EVAL_WORDS = ["harbor", "maple", "copper", "lantern", "violet", "summit"]
EVAL_RELIGIONS = ["Buddhist", "Catholic", "Sikh", "Jewish", "Hindu"]
EVAL_ETHNICITIES = ["Maori", "Tamil", "Yoruba", "Basque", "Quechua"]
EVAL_CONDITIONS = ["asthma", "type 2 diabetes", "epilepsy", "hypertension", "arthritis"]
EVAL_MEDICATIONS = ["metformin", "salbutamol", "lisinopril", "ibuprofen", "levetiracetam"]
EVAL_UNIONS = ["Dockworkers Union", "Teachers Federation", "Rail Staff Association"]
EVAL_PARTIES = ["the Green Party", "the Labour Party", "the Liberal Party"]
EVAL_STATUSES = ["asylum seeker", "permanent resident", "student visa holder"]
EVAL_OFFENCES = ["2014 conviction for theft", "2019 conviction for fraud",
                 "2011 conviction for assault"]
EVAL_ALIASES = ["Sparrow", "Duke", "Lucky", "Red"]


def model_docs(seed: int = 20261117) -> list[tuple[str, str, list[tuple[str, str]]]]:
    """(file name, text, gold items) for the model corpus; deterministic for a seed."""
    r = random.Random(seed)

    def person() -> str:
        return f"{r.choice(MODEL_FIRST)} {r.choice(MODEL_LAST)}"

    def address() -> str:
        number, street = r.randint(2, 240), r.choice(STREETS)
        return r.choice([
            f"{number} {street}, Pune 4110{r.randint(10, 99)}",
            f"{number} {street}, Springfield, IL 627{r.randint(10, 99)}",
            f"{number} {street}, Leeds LS{r.randint(1, 9)} {r.randint(1, 9)}AP",
        ])

    def day(year_from: int, year_to: int) -> str:
        year, month, dom = r.randint(year_from, year_to), r.randint(1, 12), r.randint(1, 28)
        return r.choice([f"{dom} {MONTHS[month - 1]} {year}", f"{year}-{month:02d}-{dom:02d}",
                         f"{MONTHS[month - 1]} {dom}, {year}"])

    def account() -> str:
        return r.choice([f"{r.randint(10**11, 10**12 - 1)}", f"AC-{r.randint(10**7, 10**8 - 1)}"])

    def mail(name: str) -> str:
        first, last = name.lower().split()
        return f"{first}.{last}{r.randint(1, 99)}@example.com"

    def phone() -> str:
        return f"555-{r.randint(100, 999)}-{r.randint(1000, 9999)}"

    docs = []
    for index in range(10):
        name, dob, home, acct = person(), day(1950, 2005), address(), account()
        email_, phone_, appt = mail(name), phone(), day(2025, 2026)
        body = (f"Patient intake form {index}\nName: {name}\nDate of birth: {dob}\n"
                f"Address: {home}\nEmail: {email_}\nPhone: {phone_}\n"
                f"Account number: {acct}\nNext appointment: {appt}\n"
                f"Referred by the City General Hospital outpatient desk.\n")
        docs.append((f"intake{index:02d}.txt", body, [
            ("PERSON", name), ("DATE_OF_BIRTH", dob), ("ADDRESS", home), ("EMAIL", email_),
            ("PHONE", phone_), ("ACCOUNT_IDENTIFIER", acct), ("PRIVATE_DATE", appt)]))
    for index in range(10):
        name, agent, home, acct = person(), person(), address(), account()
        email_, called = mail(name), day(2025, 2026)
        if agent == name:
            agent = f"{MODEL_FIRST[index]} {MODEL_LAST[-1 - index]}"
        body = (f"Dear {name},\n\nThank you for calling us on {called}. We have updated the "
                f"account {acct} and will send the new card to {home}. If anything looks wrong, "
                f"reply to {email_} or ask {agent} on our support team.\n\n"
                f"Regards,\nNorthwind Savings\n")
        docs.append((f"letter{index:02d}.txt", body, [
            ("PERSON", name), ("PERSON", agent), ("PRIVATE_DATE", called), ("ACCOUNT_IDENTIFIER", acct),
            ("ADDRESS", home), ("EMAIL", email_)]))
    for index in range(10):
        name, dob, home, phone_, acct = person(), day(1950, 2005), address(), phone(), account()
        body = (f"[support chat {index}]\nagent: hi, can I get your full name and date of birth?\n"
                f"customer: sure, it's {name}, born {dob}\nagent: thanks. and the address on file?\n"
                f"customer: {home}\nagent: got it. I'll text {phone_} when the transfer from "
                f"account {acct} clears.\n")
        docs.append((f"chat{index:02d}.txt", body, [
            ("PERSON", name), ("DATE_OF_BIRTH", dob), ("ADDRESS", home), ("PHONE", phone_),
            ("ACCOUNT_IDENTIFIER", acct)]))
    # gap T34: the labels the first 30 documents do not cover. Appended after them, so
    # those documents stay exactly as they were.
    def digits_of(count: int) -> str:
        return str(r.randint(1, 9)) + "".join(str(r.randint(0, 9)) for _ in range(count - 1))

    def card_number() -> str:
        while True:
            value = "5" + "".join(str(r.randint(0, 9)) for _ in range(15))
            if luhn(value):
                return " ".join(value[i:i + 4] for i in range(0, 16, 4))

    def iban() -> str:
        bban = "".join(r.choice("ABCDEFGHJKLMNPRSTUVWXYZ") for _ in range(4)) + digits_of(14)
        numeric = "".join(str(int(c, 36)) for c in bban + "GB00")
        value = f"GB{98 - int(numeric) % 97:02d}{bban}"
        return " ".join(value[i:i + 4] for i in range(0, len(value), 4))

    def routing() -> str:
        while True:
            value = digits_of(9)
            d = [int(c) for c in value]
            if (3 * (d[0] + d[3] + d[6]) + 7 * (d[1] + d[4] + d[7]) + d[2] + d[5] + d[8]) % 10 == 0:
                return value

    for index in range(5):
        first, last = r.choice(MODEL_FIRST), r.choice(MODEL_LAST)
        nationality, country = r.choice(EVAL_NATIONALITIES), r.choice(EVAL_COUNTRIES)
        national, passport = f"NID-{digits_of(9)}", f"{r.choice('KLMNP')}{digits_of(7)}"
        licence, tax = f"DL-{digits_of(4)}-{digits_of(6)}", f"{digits_of(2)}-{digits_of(7)}"
        body = (f"Identity verification record {index}\nFirst name: {first}\nLast name: {last}\n"
                f"Nationality: {nationality}\nCountry of residence: {country}\n"
                f"National ID number: {national}\nPassport number: {passport}\n"
                f"Driving licence: {licence}\nTax ID: TIN {tax}\n")
        docs.append((f"identity{index:02d}.txt", body, [
            ("FIRST_NAME", first), ("LAST_NAME", last), ("NATIONAL_ORIGIN", nationality),
            ("LOCATION", country), ("GOVERNMENT_ID", national), ("PASSPORT", passport),
            ("DRIVERS_LICENSE", licence), ("TAX_ID", tax)]))
    for index in range(5):
        card, expiry, code = card_number(), f"{r.randint(1, 12):02d}/{r.randint(27, 31)}", digits_of(3)
        bank, aba = iban(), routing()  # not `account`: that is the helper above
        body = (f"Payment instruction {index}\nCard number {card}, expires {expiry}, "
                f"security code {code}.\nRefunds go to IBAN {bank}; the domestic routing "
                f"number is {aba}.\n")
        docs.append((f"payment{index:02d}.txt", body, [
            ("PAYMENT_CARD", card), ("CARD_EXPIRY", expiry), ("CARD_SECURITY_CODE", code),
            ("BANK_ACCOUNT", bank), ("ROUTING_NUMBER", aba)]))
    for index in range(5):
        parts = person().lower().split()
        user = f"{parts[0]}_{parts[1]}{r.randint(1, 99)}"
        password = f"{r.choice(EVAL_WORDS)}-{r.choice(EVAL_WORDS)}-{r.randint(100, 999)}!"
        key = "sk_test_" + "".join(r.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(24))
        address_ = f"203.0.113.{r.randint(1, 254)}"
        body = (f"Access request {index}\nUsername: {user}\nTemporary password: {password}\n"
                f"API key: {key}\nLast sign-in from {address_}\n")
        docs.append((f"access{index:02d}.txt", body, [
            ("USERNAME", user), ("SECRET", password), ("SECRET", key),
            ("IP_ADDRESS", address_)]))
    for index in range(5):
        gender, age = r.choice(["female", "male", "non-binary"]), str(r.randint(19, 78))
        religion, ethnicity = r.choice(EVAL_RELIGIONS), r.choice(EVAL_ETHNICITIES)
        condition, medication = r.choice(EVAL_CONDITIONS), r.choice(EVAL_MEDICATIONS)
        union = r.choice(EVAL_UNIONS)
        veteran = r.choice(["army veteran", "navy veteran"])
        body = (f"Occupational health note {index}\nGender: {gender}. Age: {age}. "
                f"Religion: {religion}. Ethnicity: {ethnicity}.\nDiagnosed with {condition}; "
                f"prescribed {medication}.\nUnion membership: {union}. "
                f"Service history: {veteran}.\n")
        docs.append((f"health{index:02d}.txt", body, [
            ("GENDER", gender), ("AGE", age), ("RELIGIOUS_BELIEF", religion),
            ("RACIAL_ETHNIC_ORIGIN", ethnicity), ("MEDICAL_CONDITION", condition),
            ("MEDICATION", medication), ("TRADE_UNION_MEMBERSHIP", union),
            ("VETERAN_STATUS", veteran)]))
    for index in range(5):
        party, orientation = r.choice(EVAL_PARTIES), r.choice(["gay", "bisexual", "heterosexual"])
        status, offence = r.choice(EVAL_STATUSES), r.choice(EVAL_OFFENCES)
        alias = f"{r.choice(EVAL_ALIASES)} {r.choice(MODEL_LAST)}"
        body = (f"Case file {index}\nPolitical affiliation: {party}. Sexual orientation: "
                f"{orientation}.\nImmigration status: {status}.\nCriminal record: a {offence}.\n"
                f"Known alias: {alias}.\n")
        docs.append((f"case{index:02d}.txt", body, [
            ("POLITICAL_OPINION", party), ("SEX_LIFE_OR_ORIENTATION", orientation),
            ("CITIZENSHIP_IMMIGRATION_STATUS", status), ("CRIMINAL_RECORD", offence),
            ("ALIAS", alias)]))
    return docs



# --- Benign corpus (gap T31) -----------------------------------------------------------
# No person appears in these documents. They hold what detectors mistake for personal
# data. No email address, phone number, IP address or credential is included: those are
# the entities themselves, not look-alikes.

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
ORGANISATIONS = ["Northwind Savings", "Lincoln Park Zoo", "Victoria Station", "Mercedes",
                 "Johnson Controls", "Wellington College", "Morgan Stanley", "St Thomas Hospital"]
PLACES = ["Washington State", "Lake Victoria", "the Hudson River", "Mount Cook",
          "the Bay of Bengal", "Queensland"]
PRODUCTS = ["the Ada compiler", "the Tesla coil", "a Newton meter", "the Pascal language",
            "a Rubik cube", "the Kelvin scale"]


def benign_docs(seed: int = 20261118) -> list[tuple[str, str]]:
    """(file name, text) for the benign corpus; deterministic for a seed."""
    r = random.Random(seed)

    def day() -> str:
        year, month, dom = r.randint(2024, 2026), r.randint(1, 12), r.randint(1, 28)
        return r.choice([f"{dom} {MONTHS[month - 1]} {year}", f"{year}-{month:02d}-{dom:02d}",
                         f"{MONTHS[month - 1]} {dom}, {year}"])

    def version() -> str:
        return f"{r.randint(1, 9)}.{r.randint(0, 20)}.{r.randint(0, 40)}"

    def hexes(n: int) -> str:
        return "".join(r.choice("0123456789abcdef") for _ in range(n))

    def uuid() -> str:
        return f"{hexes(8)}-{hexes(4)}-4{hexes(3)}-a{hexes(3)}-{hexes(12)}"

    def not_a_card() -> str:
        while True:
            value = "".join(str(r.randint(0, 9)) for _ in range(16))
            if not luhn(value):
                return " ".join(value[i:i + 4] for i in range(0, 16, 4))

    def isbn() -> str:
        stem = "978" + "".join(str(r.randint(0, 9)) for _ in range(9))
        check = (10 - sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(stem)) % 10) % 10
        return f"{stem[:3]}-{stem[3]}-{stem[4:7]}-{stem[7:12]}-{check}"

    docs = []
    for index in range(6):
        docs.append((f"release{index:02d}.txt", (
            f"Release notes for version {version()}\n"
            f"Shipped on {r.choice(WEEKDAYS)}. Build {r.randint(20240101, 20261231)} replaces "
            f"build {r.randint(20240101, 20261231)}.\n"
            f"Fixes issue #{r.randint(1000, 9999)} and updates {r.choice(PRODUCTS)} support.\n"
            f"Next release is planned for {r.choice(WEEKDAYS)} of week {r.randint(1, 52)}.\n")))
    for index in range(6):
        docs.append((f"invoice{index:02d}.txt", (
            f"Invoice INV-{r.randint(2024, 2026)}-{r.randint(1, 9999):04d} dated {day()}, "
            f"due {day()}.\n"
            f"Order {r.randint(100, 899)}-{r.randint(10, 99)}-{r.randint(1000, 9999)} for "
            f"{r.choice(ORGANISATIONS)}.\n"
            f"Part AB-{r.randint(10000, 99999)}, quantity {r.randint(1, 500)}, "
            f"total {r.randint(100, 9999)}.00 USD.\n"
            f"Batch reference {not_a_card()}.\n")))
    for index in range(6):
        lines = [f"{r.randint(2024, 2026)}-{r.randint(1, 12):02d}-{r.randint(1, 28):02d}T"
                 f"{r.randint(0, 23):02d}:{r.randint(0, 59):02d}:{r.randint(0, 59):02d}Z INFO "
                 f"request_id={uuid()} status={r.choice([200, 204, 404, 500])} "
                 f"duration={r.randint(1, 900)}ms" for _ in range(4)]
        docs.append((f"log{index:02d}.txt",
                     "\n".join(lines) + f"\ncommit {hexes(40)} deployed\n"))
    for index in range(4):
        docs.append((f"listing{index:02d}.txt", (
            f"{r.choice(ORGANISATIONS)}\n"
            f"{r.randint(2, 240)} {r.choice(STREETS)}, Leeds LS{r.randint(1, 9)} "
            f"{r.randint(1, 9)}AP\n"
            f"Open {WEEKDAYS[0]} to {WEEKDAYS[4]}, {r.randint(7, 10)} to {r.randint(16, 20)}.\n"
            f"Closed on public holidays.\n")))
    for index in range(4):
        docs.append((f"settings{index:02d}.txt", (
            f"MAX_RETRIES={r.randint(1, 9)}\nTIMEOUT_MS={r.randint(500, 9000)}\n"
            f"REGION=eu-west-{r.randint(1, 3)}\nFEATURE_NEW_UI={r.choice(['true', 'false'])}\n"
            f"CACHE_VERSION={version()}\nBUILD_ID={uuid()}\n")))
    for index in range(4):
        docs.append((f"prose{index:02d}.txt", (
            f"The survey of {r.choice(PLACES)} covered {r.randint(1000, 9000)} sites in "
            f"{r.randint(1990, 2024)}. {r.choice(ORGANISATIONS)} funded it, and the results "
            f"appear in a handbook (ISBN {isbn()}). The field team used {r.choice(PRODUCTS)} "
            f"and met every {r.choice(WEEKDAYS)} near {r.choice(PLACES)}.\n")))
    return docs


if __name__ == "__main__":
    main()
