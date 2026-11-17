"""Build the synthetic evaluation corpus (deterministic; no real data).

    .venv/bin/python tests/eval/build_corpus.py

Writes tests/eval/corpus/*.txt|csv and tests/eval/gold.json. Gold lists the
personal data each document is meant to contain; negatives (look-alike numbers
without labels or with bad checksums) are deliberately absent from gold.
Values are generated, never copied from real records.
"""

import json
import random
from pathlib import Path

from pii_app.detect import luhn
from pii_app.identifiers import _GSTIN_CHARS, aadhaar_valid

HERE = Path(__file__).parent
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


def email(first, last) -> str:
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


def text_doc(index: int):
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


def india_doc(index: int):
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


def csv_doc(index: int):
    rows, gold = [], []
    for _ in range(5):
        first, last = rng.choice(FIRST), rng.choice(LAST)
        value_email, value_phone = email(first, last), us_phone()
        rows.append(f"{first} {last},{value_email},{value_phone}")
        gold += [("EMAIL", value_email), ("PHONE", value_phone)]
    return f"table{index:02d}.csv", "name,email,phone\n" + "\n".join(rows) + "\n", gold


def main():
    corpus = HERE / "corpus"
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
    (HERE / "gold.json").write_text(json.dumps(gold, indent=1, sort_keys=True) + "\n")
    print(f"{len(gold)} documents, {sum(len(v) for v in gold.values())} gold values")

    # gap T21: the model corpus has its own seed, so the rules corpus above is unchanged.
    model_corpus = HERE / "model_corpus"
    model_corpus.mkdir(exist_ok=True)
    for old in model_corpus.iterdir():
        old.unlink()
    model_gold = {}
    for name, body, items in model_docs():
        (model_corpus / name).write_text(body, encoding="utf-8")
        model_gold[name] = sorted(items)
    (HERE / "model_gold.json").write_text(json.dumps(model_gold, indent=1, sort_keys=True) + "\n")
    print(f"{len(model_gold)} model documents, "
          f"{sum(len(v) for v in model_gold.values())} gold values")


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
    return docs


if __name__ == "__main__":
    main()
