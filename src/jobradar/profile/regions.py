"""Provincias de las comunidades con ofertas públicas propias, con sus nombres habituales."""

from __future__ import annotations

import unicodedata

REGION_PROVINCES: dict[str, tuple[tuple[str, ...], ...]] = {
    "cyl": (
        ("Ávila",), ("Burgos",), ("León",), ("Palencia",), ("Salamanca",),
        ("Segovia",), ("Soria",), ("Valladolid",), ("Zamora",),
    ),
    "cataluna": (("Barcelona",), ("Girona", "Gerona"), ("Lleida", "Lérida"), ("Tarragona",)),
}


def plain_name(name: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", name.strip().casefold()) if not unicodedata.combining(c))


def city_aliases(city: str) -> tuple[str, ...]:
    """Todos los nombres de la provincia si `city` es uno de ellos; si no, solo `city`."""
    wanted = plain_name(city)
    for provinces in REGION_PROVINCES.values():
        for names in provinces:
            if wanted in map(plain_name, names):
                return names
    return (city,)


def is_province(city: str) -> bool:
    wanted = plain_name(city)
    return any(wanted in map(plain_name, names) for provinces in REGION_PROVINCES.values() for names in provinces)


def regions_for(cities: list[str]) -> set[str]:
    """Comunidades en las que está alguna de las ubicaciones, por el nombre exacto de una provincia."""
    wanted = {plain_name(city) for city in cities}
    return {
        region
        for region, provinces in REGION_PROVINCES.items()
        if any(plain_name(name) in wanted for names in provinces for name in names)
    }
