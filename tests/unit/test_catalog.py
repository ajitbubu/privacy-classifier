from pii_app.extract.core import ALLOWED, MAX_BYTES
from pii_app.policy import catalog
from pii_app.policy.policy import ENTITY_TRAITS

KEY = "k" * 32
MASK_CHARS = set("*X•")


# web W60: one plain name for every export and screen
def test_type_name_is_the_catalog_name_or_a_custom_type_in_title_case():
    assert catalog.type_name("EMAIL") == catalog.DATA_TYPES["EMAIL"][1]
    assert catalog.type_name("CUSTOM_EMPLOYEE_CODE") == "Employee Code"


def test_catalog_covers_every_policy_entity_and_nothing_else():
    assert set(catalog.DATA_TYPES) == set(ENTITY_TRAITS)


# PRD C6
def test_every_data_type_has_a_known_category_and_a_masked_example():
    categories = {cid for cid, _ in catalog.CATEGORIES}
    for entity, (category, name, description, example) in catalog.DATA_TYPES.items():
        assert category in categories, entity
        assert name and description, entity
        # Examples are invented and already masked; they must never look like a raw value.
        assert MASK_CHARS & set(example), entity


def test_label_comes_from_the_plain_name():
    assert catalog.label_for("PHONE") == "PHONE NUMBER"
    assert catalog.label_for("PERSON") == "PERSON"


def test_packs_are_derived_from_policy_rules():
    dpdp = catalog.pack_entities("DPDP_INDIA")
    assert "IN_AADHAAR" in dpdp and "PHONE" in dpdp
    # Not mapped to any framework as personal data: never switched on by a pack.
    assert "SECRET" not in dpdp and "ROUTING_NUMBER" not in dpdp
    hipaa = catalog.pack_entities("HIPAA")
    assert "MEDICAL_RECORD_NUMBER" in hipaa
    # Health-related text alone does not make HIPAA applicable (CLAUDE.md).
    assert "MEDICATION" not in hipaa


def test_build_catalog_packs_end_with_everything():
    built = catalog.build_catalog()
    ids = [p["id"] for p in built["packs"]]
    assert ids[-1] == "EVERYTHING"
    assert set(built["packs"][-1]["data_type_ids"]) == set(ENTITY_TRAITS)
    for pack in built["packs"]:
        assert set(pack["data_type_ids"]) <= set(ENTITY_TRAITS)


# web W8: each pack describes itself from its own types (so it never claims more than it
# switches on, nor that its law applies), and each category has its one line.
def test_packs_and_categories_describe_themselves():
    built = catalog.build_catalog([{"id": "c1", "entity": "CUSTOM_EMPLOYEE_CODE", "name": "Employee code",
                                     "description": "An employee code."}])
    names = dict(catalog.CATEGORIES)
    for pack in built["packs"]:
        counts: dict[str, int] = {}
        for entity in pack["data_type_ids"]:
            category = catalog.DATA_TYPES[entity][0]
            counts[category] = counts.get(category, 0) + 1
        listed = ", ".join(f"{names[c]} {counts[c]}" for c, _ in catalog.CATEGORIES if c in counts)
        assert pack["description"].endswith(f": {listed}."), pack["id"]
        if pack["id"] != "EVERYTHING":
            assert pack["description"].startswith(f"{catalog.PACK_REGIONS[pack['id']]}. The "
                                                  f"{len(pack['data_type_ids'])} data types policy maps to")
        assert "applies" not in pack["description"] and "compliant" not in pack["description"]
    assert all(c["description"] for c in built["categories"])
    assert built["categories"][-1]["id"] == "custom"


def _client(monkeypatch):
    from fastapi.testclient import TestClient

    import pii_app.api.routes as api

    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setenv("PII_API_KEY", KEY)
    monkeypatch.delenv("PII_API_KEYS_FILE", raising=False)
    return TestClient(api.app)


def test_catalog_and_limits_require_authentication(monkeypatch):
    with _client(monkeypatch) as client:
        assert client.get("/v1/catalog").status_code == 401
        assert client.get("/v1/limits").status_code == 401


def test_catalog_endpoint_returns_the_catalog(monkeypatch):
    with _client(monkeypatch) as client:
        response = client.get("/v1/catalog", headers={"X-API-Key": KEY})
    assert response.status_code == 200
    body = response.json()
    assert {t["id"] for t in body["data_types"]} == set(ENTITY_TRAITS)
    assert body["notice"]


# PRD U2
def test_limits_state_only_real_capabilities(monkeypatch):
    with _client(monkeypatch) as client:
        body = client.get("/v1/limits", headers={"X-API-Key": KEY}).json()
    assert body["max_file_bytes"] == MAX_BYTES
    assert body["accepted_extensions"] == sorted(ALLOWED)
    # Only types with a registered writer are advertised as redactable (ui T5).
    # web W110: HEIC/HEIF photos too (their copy is a JPEG); web W122: BMP, GIF, WEBP
    assert body["redactable_extensions"] == [".bmp", ".csv", ".docx", ".eml", ".gif", ".heic",
                                              ".heif", ".jpeg", ".jpg", ".json", ".log", ".md",
                                              ".pdf", ".png", ".tif", ".tiff", ".txt", ".webp",
                                              ".xlsx", ".xml"]  # gap T42: .md
    assert set(body["redactable_extensions"]) <= set(body["accepted_extensions"])
    # Upload scans: batch-read types up to 2 GB, 20 GB per upload, redaction to 10 MB.
    assert body["large_file_extensions"] == [".csv", ".jsonl", ".log", ".md", ".pdf", ".txt",
                                             ".xlsx"]
    assert body["max_large_file_bytes"] == 2 * 1024 ** 3
    assert body["max_upload_bytes"] == 20 * 1024 ** 3
    assert body["max_redact_bytes"] == MAX_BYTES
    assert body["large_redactable_extensions"] == [".csv", ".log", ".md", ".txt"]
