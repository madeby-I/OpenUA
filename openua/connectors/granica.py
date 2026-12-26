"""Waiting times for vehicles leaving Poland for Ukraine, from the Polish customs' public web service.

The National Revenue Administration (KAS) offers the service so that programs can read the times without
opening its website: https://granica.gov.pl/index.php/pl/pomoc/usługa-sieciowa. It is a SOAP call that
answers for one crossing and one reading. There are eight readings a day, and asking for any hour returns
the reading that covers it. An empty field means the reading is not in yet or that traffic does not run.
Recipe: ``{"kind": "custom", "custom": "openua.connectors.granica:fetch_waits", "url": "<service address>"}``.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any
from zoneinfo import ZoneInfo

from ..catalog import Source
from ..config import Settings
from ..http import Http
from ..recipes.base import FetchResult, RecipeError
from ..recipes.common import ensure_ok

POLAND = ZoneInfo("Europe/Warsaw")
READING_EVERY = dt.timedelta(hours=3)
LOOK_BACK = 4  # readings: about half a day

# The service's name of the crossing → the pair of places on the two sides, as each side writes them.
CROSSINGS: dict[str, tuple[str, str]] = {
    "dorohusk": ("Ягодин – Дорогуськ", "Yahodyn – Dorohusk"),
    "zosin": ("Устилуг – Зосін", "Ustyluh – Zosin"),
    "dolhobyczow": ("Угринів – Долгобичів", "Uhryniv – Dołhobyczów"),
    "hrebenne": ("Рава-Руська – Гребенне", "Rava-Ruska – Hrebenne"),
    "budomierz": ("Грушів – Будомеж", "Hrushiv – Budomierz"),
    "korczowa": ("Краківець – Корчова", "Krakivets – Korczowa"),
    "medyka": ("Шегині – Медика", "Shehyni – Medyka"),
    "kroscienko": ("Смільниця – Кросценко", "Smilnytsia – Krościenko"),
}
FIELDS = {
    "czas_ciezarowe_wyjazd": "truck_hours",
    "czas_osobowe_wyjazd": "car_hours",
    "czas_autokary_wyjazd": "bus_hours",
}

ENVELOPE = """<?xml version="1.0" encoding="UTF-8"?>
<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" xmlns:g="granicaServiceOriginal">
<soapenv:Body><g:getCzasyWszystko><dane_in_wszystko>
<jednostka>{crossing}</jednostka><rok>{at:%Y}</rok><miesiac>{at:%m}</miesiac><dzien>{at:%d}</dzien><godzina>{at:%H}</godzina>
</dane_in_wszystko></g:getCzasyWszystko></soapenv:Body></soapenv:Envelope>"""


def parse_reading(xml: str) -> dict[str, float]:
    """Hours to wait per kind of vehicle; a kind with an empty field or a dash is left out."""
    hours: dict[str, float] = {}
    for tag, name in FIELDS.items():
        found = re.search(rf"<{tag}\b[^>]*>\s*(\d+(?:[.,]\d+)?)\s*</{tag}>", xml)
        if found:
            hours[name] = float(found[1].replace(",", "."))
    return hours


async def _latest(source: Source, http: Http, crossing: str, now: dt.datetime) -> dict[str, Any] | None:
    """The newest reading of one crossing that has a truck or a car time."""
    headers = {"Content-Type": "text/xml; charset=utf-8", "SOAPAction": '"getCzasyWszystko"', **source.recipe.headers}
    for step in range(LOOK_BACK):
        at = now - step * READING_EVERY
        body = ENVELOPE.format(crossing=crossing, at=at).encode()
        response = await http.post(source.recipe.url, headers=headers, content=body)
        ensure_ok(response, source.id)
        hours = parse_reading(response.content.decode("utf-8", "replace"))
        if "truck_hours" in hours or "car_hours" in hours:
            uk, en = CROSSINGS[crossing]
            return {"id": crossing, "crossing": uk, "crossing_en": en, "date": f"{at:%Y-%m-%d}", "hour": at.hour,
                    **dict.fromkeys(FIELDS.values()), **hours}
    return None


async def fetch_waits(source: Source, http: Http, settings: Settings, now: dt.datetime | None = None) -> FetchResult:
    now = (now or dt.datetime.now(dt.UTC)).astimezone(POLAND)
    readings = [await _latest(source, http, crossing, now) for crossing in CROSSINGS]
    records = [reading for reading in readings if reading]
    if not records:
        raise RecipeError(f"{source.id}: no crossing has a reading for the last {LOOK_BACK * 3} hours")
    return FetchResult(records=records, meta={"without_a_reading": len(CROSSINGS) - len(records)})
