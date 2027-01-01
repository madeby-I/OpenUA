"""Personal data found by scripts/scan_personal.py stays hidden: one case per field the policy masks for it.

A sole trader is a private person, so their name, tax number, address and contacts are blanked; a company
in the same field stays visible. Some fields name private people in every row and are always blanked.
If one of these tests fails, a change to catalog/policy.json let personal data back onto the pages.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from openua.policy import Policy, get_path

POLICY = Policy.load(Path(__file__).resolve().parent.parent / "catalog", include_personal=False)

SOLE_TRADER = "ФОП Петренко Іван Іванович"
INITIALS = "ПП Коваль О.М."
COMPANY = "ТОВ «Ромашка»"

# (source, field that names the business, other fields that go with a person)
NAME_FIELDS: list[tuple[str, str, list[str]]] = [
    ("dsp-labour-inspection-plan-2026", "business_name", []),
    ("dsp-labour-inspection-plan-2027", "business_name", ["edrpou"]),
    ("dsbt-transport-safety-inspection-plan-2026", "business_name", ["edrpou", "address"]),
    ("dsbt-transport-safety-inspection-plan-2027", "business_name", ["edrpou", "address"]),
    ("dls-drug-regulator-inspection-plan-2026", "business_name", ["edrpou"]),
    ("geonadra-subsoil-inspection-plan-2026", "business_name", ["edrpou"]),
    ("geonadra-subsoil-inspection-plan-2027", "business_name", ["edrpou"]),
    ("davr-special-water-use-permits", "userName", ["userld"]),
    ("ivano-frankivsk-oda-air-emission-permits", "organization_name", ["edrpou", "actual_street", "legal_street"]),
    ("ivano-frankivsk-oda-eia-conclusions", "organization_name", ["edrpou", "street"]),
    ("dnipropetrovsk-oda-air-emission-permits", "prefLabel", ["identifier"]),
    ("rivne-oda-air-emission-permits", "Name_subject", ["Identification_number", "Name_street"]),
    ("ternopil-oda-air-emission-permits", "name", ["id", "addressThoroughfare"]),
    ("volyn-oda-air-emission-permits", "entity.name", ["entity.id", "email", "telephone", "address.thoroughfare"]),
    ("zhytomyr-oda-air-emission-permits", "objectName", ["applicantId", "addressThoroughfare"]),
    ("neurc-licensee-register", "Повне найменування суб’єкта господарювання",
     ["Код згідно з ЄДРПОУ", "Електронна адреса суб'єкта господарювання"]),
    ("dls-controlled-substances-licensees", "businessEntityName", ["codeUSREOU"]),
    ("dpss-approved-export-facilities-register", "entityName", ["entityId", "entityEmail", "entityTelephone"]),
    ("customs-bonded-warehouses", "enterpriseName", ["enterpriseId"]),
    ("customs-temporary-storage-warehouses", "enterpriseName", ["enterpriseId"]),
    ("customs-delivery-points", "holderName", ["holderId"]),
    ("dart-tour-operators-register", "licensee", ["idOfEnterpreneur", "chairPerson"]),
    ("dart-tour-operators-new-licences", "licensee", ["idOfEnterpreneur", "chairPerson"]),
    ("nkek-operator-reporting-1t-h1-2025", "provider", ["edrpou"]),
    ("kyiv-outdoor-advertising-permits", "distributorName", ["distributorId"]),
    ("kyiv-investment-agreements", "investorName", ["investorId"]),
    ("spending-gov-ua-transactions", "recipt_name", ["recipt_edrpou", "recipt_account"]),
    ("madeinukraine-cashback-legal-entities", "name", ["brand_name"]),
    ("amcu-natural-monopolies-register", "name", ["edrpou"]),
    ("amcu-state-aid-register", "recipient", ["recipient_edrpou"]),
    ("minsotspolityky-humanitarian-aid-recipients-register", "recip_orgname", ["recip_edrpou"]),
    ("nbu-payment-commercial-agents", "agent", ["agent_code", "agent_address"]),
    ("nbu-financial-institutions-register", "Повне найменування", ["Код за ЄДРПОУ", "Повна адреса"]),
    ("nszu-pmg-provider-divisions", "division_name", ["division_email", "division_phone", "residence_addresses", "lat"]),
    ("osm-ukraine-pharmacies", "tags.operator", ["tags.phone", "tags.email"]),
    ("osm-kyiv-food-and-drink", "operator", ["phone"]),
    ("osm-ukraine-accommodation", "operator", ["phone", "addr_housenumber"]),
    ("osm-ukraine-bus-stations", "operator", ["phone"]),
    ("osm-ukraine-healthcare-facilities", "tags.name", ["tags.phone", "tags.email", "tags.operator"]),
    # a single field, blanked on its own
    ("dsbt-international-bus-routes", "carrierResident[].name", []),
    ("dsbt-interregional-bus-routes", "carriers[].name", []),
    ("kyiv-invincibility-points", "name_po", []),
    ("kyiv-civil-protection-shelters", "owner", []),
    ("me-agri-machinery-25pct-compensation-list", "manufacturer", []),
    ("me-equipment-15pct-compensation-list", "manufacturer", []),
    ("brdo-social-facilities-connectivity", "provider", []),
    ("diia-business-it-market", "companyName", []),
    ("kmu-international-technical-assistance-projects", "recipient", []),
    ("nbu-financial-institutions-licences", "Повне найменування", []),
    ("spending-disposer-contracts", "contractors[].name", []),
    ("dzk-land-surveyors-register", "employer", []),
    ("dzk-ngo-settlement-land-valuation", "appraiser", []),
    ("prozorro-tenders-latest", "awards[].complaints[].author.name", []),
]

# Sole traders spelled out in full; foreign companies ("S.A.", "B.V.") look like initials, so not those
STRICT_FIELDS = [
    ("moz-disinfectants-registry", "applicant"),
    ("pesticides-agrochemicals-register", "applicant"),
    ("dpss-veterinary-drugs-register", "regOwner"),
]

# (source, field) that name a private person in every row
ALWAYS_HIDDEN = [
    ("nszu-primary-care-doctors", "party_name"),
    ("dps-tax-debtors-2022", "chief_name"),
    ("nazk-party-reporting-violation-summons", "familyName"),
    ("dart-tour-operators-register", "ultimateBeneficiary"),
    ("prozorro-plans-latest", "buyers[].contactPoint.name"),
    ("prozorro-tenders-latest", "funders[].contactPoint"),
    ("prozorro-sale-arrested-land-active", "items[].itemProps.encumbrances"),
]

# (source, field) where text that mentions a person is blanked, and other text stays
TEXT_FIELDS = [
    ("ivano-frankivsk-oda-eia-conclusions", "planned_activity_name"),
    ("prozorro-sale-arrested-land-active", "documents[].title.uk_UA"),
    ("prozorro-sale-land-sale-active", "documents[].title.uk_UA"),
    ("prozorro-tenders-latest", "bids[].documents[].title"),
]


def record(path: str, value: Any) -> dict[str, Any]:
    """{'a': [{'b': value}]} for 'a[].b'; dotted parts nest."""
    head, _, rest = path.partition(".")
    if head.endswith("[]"):
        return {head[:-2]: [record(rest, value) if rest else value]}
    return {head: record(rest, value) if rest else value}


def read(data: dict[str, Any], path: str) -> Any:
    """The value at a path built by record() (lists hold one item)."""
    node: Any = data
    for part in path.split("."):
        if node is None:
            return None
        key = part[:-2] if part.endswith("[]") else part
        node = node.get(key) if isinstance(node, dict) else None
        if part.endswith("[]") and isinstance(node, list):
            node = node[0] if node else None
    return node


def with_fields(name_field: str, name: str, others: list[str]) -> dict[str, Any]:
    data = record(name_field, name)
    for field in others:
        data = merge(data, record(field, "0501234567" if "phone" in field.lower() else "1234567890"))
    return data


def merge(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    out = dict(a)
    for key, value in b.items():
        out[key] = merge(out[key], value) if isinstance(out.get(key), dict) and isinstance(value, dict) else value
    return out


@pytest.mark.parametrize(("source", "field", "others"), NAME_FIELDS, ids=[f"{s}:{f}" for s, f, _ in NAME_FIELDS])
@pytest.mark.parametrize("person", [SOLE_TRADER, INITIALS])
def test_a_sole_trader_is_hidden_with_everything_that_identifies_them(source: str, field: str, others: list[str], person: str) -> None:
    masked = POLICY.mask(source, with_fields(field, person, others))
    assert read(masked, field) in (None, ""), f"{source}: {field} shows a person"
    for other in others:
        assert read(masked, other) in (None, ""), f"{source}: {other} shows a person's details"


@pytest.mark.parametrize(("source", "field", "others"), NAME_FIELDS, ids=[f"{s}:{f}" for s, f, _ in NAME_FIELDS])
def test_a_company_in_the_same_field_stays(source: str, field: str, others: list[str]) -> None:
    masked = POLICY.mask(source, record(field, COMPANY))
    assert read(masked, field) == COMPANY


@pytest.mark.parametrize(("source", "field"), STRICT_FIELDS)
def test_sole_traders_are_hidden_but_foreign_companies_with_dotted_suffixes_stay(source: str, field: str) -> None:
    assert read(POLICY.mask(source, record(field, SOLE_TRADER)), field) in (None, "")
    assert read(POLICY.mask(source, record(field, "Інтервет Інтернешнл Б.В.")), field) == "Інтервет Інтернешнл Б.В."


@pytest.mark.parametrize(("source", "field"), ALWAYS_HIDDEN)
def test_fields_that_always_name_a_private_person_are_blank(source: str, field: str) -> None:
    assert read(POLICY.mask(source, record(field, "Петренко Іван Іванович")), field) in (None, "")


@pytest.mark.parametrize(("source", "field"), TEXT_FIELDS)
def test_text_naming_a_person_is_blank_and_other_text_stays(source: str, field: str) -> None:
    assert read(POLICY.mask(source, record(field, "Будівництво складу, замовник Петренко В. М.")), field) in (None, "")
    assert read(POLICY.mask(source, record(field, "Будівництво складу на вул. Січових Стрільців")), field) is not None


def test_get_path_reads_flat_keys_the_policy_matches_on() -> None:
    assert get_path({"entity.name": SOLE_TRADER}, "entity.name") == SOLE_TRADER
    masked = POLICY.mask("volyn-oda-air-emission-permits", {"entity.name": SOLE_TRADER, "email": "a@b.test"})
    assert masked.get("entity.name") in (None, "") and masked.get("email") in (None, "")


@pytest.mark.parametrize("title", [
    "Легковий автомобіль ЗАЗ LANOS, державний номер АА1234ВВ, 2008 р.",
    "RENAULT LOGAN, номер кузова VF1LSRABH12345678",
])
def test_vehicle_titles_with_a_plate_or_a_body_number_are_blank(title: str) -> None:
    source = "dgf-asset-sales-vehicles"
    assert read(POLICY.mask(source, record("title", title)), "title") in (None, "")
    assert read(POLICY.mask(source, record("title", "Легковий автомобіль RENAULT LOGAN, 2008 р.")), "title")


def test_a_ship_document_that_names_the_owner_is_blank() -> None:
    field = "Документ - підстава для виключення судна з Державного реєстру"
    assert read(POLICY.mask("marad-ship-register", record(field, "Заява Петренка Івана Івановича від 01.02.2020")), field) in (None, "")
    assert read(POLICY.mask("marad-ship-register", record(field, "Заява, Петренко Іван Іванович")), field) in (None, "")
    assert read(POLICY.mask("marad-ship-register", record(field, "Договір купівлі-продажу №12 від 01.02.2020")), field)


@pytest.mark.parametrize(("source", "field", "text"), [
    ("dpss-food-operators-registry", "description", "Рибопереробний цех Фізичної особи-підприємця Петренка Івана Івановича"),
    ("kyiv-developer-shared-participation", "description", "площею 40 кв.м (технічний паспорт Фізичної особи-підприємця Петренко)"),
    ("ivano-frankivsk-oda-eia-conclusions", "planned_activity_name", "споруди на р. Рибниця біля господарства Петренка Івана Івановича"),
    ("spending-gov-ua-transactions", "payment_details", "зарахування коштів на користь Петренко Ганни Іванівни"),
])
def test_declined_names_and_sole_traders_inside_a_sentence_are_blank(source: str, field: str, text: str) -> None:
    assert read(POLICY.mask(source, record(field, text)), field) in (None, "")


def test_ordinary_sentences_with_similar_endings_stay() -> None:
    text = "основні роботи з ремонту головної будівлі, податок з доходів фізичних осіб"
    assert read(POLICY.mask("spending-gov-ua-transactions", record("payment_details", text)), "payment_details") == text


def test_the_contact_of_a_tenders_funder_is_blank_and_the_funder_stays() -> None:
    contact = {"name": "Петренко Іван Іванович", "email": "a@b.test", "telephone": "+380501234567"}
    funder = {"name": "Світовий банк", "identifier": {"id": "44000"}}
    masked = POLICY.mask("prozorro-tenders-latest", {"title": "Ремонт", "funders": [{**funder, "contactPoint": contact}, funder]})
    assert masked == {"title": "Ремонт", "funders": [{**funder, "contactPoint": None}, funder]}


@pytest.mark.parametrize(("source", "holder", "field"), [
    ("prozorro-sale-active-auctions", None, "contactPoint"),
    ("prozorro-sale-active-auctions", "organizationEntity", "contactPoint"),
    ("prozorro-sale-procedures-latest", None, "contactPoint"),
    ("prozorro-sale-procedures-latest", "organizationEntity", "contactPoint"),
    ("prozorro-contracts-latest", "buyer", "additionalContactPoints"),
    ("prozorro-agreements-latest", "procuringEntity", "additionalContactPoints"),
    ("prozorro-tenders-latest", "procuringEntity", "additionalContactPoints"),
])
def test_further_contacts_of_an_organisation_are_blank_and_the_organisation_stays(source: str, holder: str | None, field: str) -> None:
    contact = {"name": "Петренко Іван Іванович", "email": "a@b.test", "telephone": "+380501234567"}
    organisation = {"name": "Школа №1", "identifier": {"id": "12345678", "legalName": "Школа №1"}}
    value = {"amount": 1000.5}

    def row(contacts: Any) -> dict[str, Any]:
        inner = {**organisation, field: contacts}
        return {"value": value, holder: inner} if holder else {"value": value, **inner}

    assert POLICY.mask(source, row([contact, contact] if field.startswith("additional") else contact)) == row(None)


def test_a_tax_number_with_a_stray_space_is_blank() -> None:
    row = {"contracts": [{"suppliers": [{"identifier": {"id": "1234567890 "}}]}]}
    assert POLICY.mask("prozorro-agreements-latest", row)["contracts"][0]["suppliers"][0]["identifier"]["id"] is None


def test_a_debtor_named_in_a_lot_description_is_blank_nested_or_flattened() -> None:
    named, plain = "Квартира боржника Петренка Івана Івановича", "Нежитлове приміщення, 120 кв.м"
    for source in ("prozorro-sale-active-auctions", "prozorro-sale-procedures-latest"):
        assert POLICY.mask(source, {"description": {"uk_UA": named}}) == {"description": {"uk_UA": None}}
        assert POLICY.mask(source, {"description.uk_UA": named}) == {"description.uk_UA": None}
        assert POLICY.mask(source, {"description": {"uk_UA": plain}}) == {"description": {"uk_UA": plain}}
