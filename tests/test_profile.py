"""Tests TDD para extracción de perfil, anonimización y profile_summary."""

from __future__ import annotations

from pathlib import Path
import re
import unicodedata

import pytest

from jobradar.profile.builder import build_profile_summary
from jobradar.profile.extractor import load_raw_profile
from jobradar.profile.sanitizer import sanitize_profile_text


def test_sanitizer_hides_pii_but_keeps_github_city_and_current_role() -> None:
    raw = (
        "Alex Demo\n"
        "Calle Mayor 14, 46001 Valencia\n"
        "Email: alex.demo@example.com | Tel: +34 612 345 678\n"
        "LinkedIn: https://www.linkedin.com/in/alex-demo-12345/\n"
        "GitHub: https://github.com/example-user/mcp-groq-agent\n"
        "Experiencia: AI Engineer junior en Acme Consulting (Azure, Power Platform, Copilot Studio).\n"
    )
    sanitized = sanitize_profile_text(
        raw,
        candidate_name="Alex Demo",
        keep_city="Valencia, España",
    )

    assert "alex.demo@example.com" not in sanitized
    assert "+34 612 345 678" not in sanitized
    assert "Calle Mayor 14" not in sanitized
    assert "linkedin.com/in/alex-demo-12345" not in sanitized
    assert "Alex Demo" not in sanitized

    # Debe conservar ciudad, puesto/empresa actual y URL de GitHub
    assert "Valencia, España" in sanitized
    assert "AI Engineer junior en Acme Consulting" in sanitized
    assert "https://github.com/example-user/mcp-groq-agent" in sanitized


def test_build_profile_summary_creates_cached_json(tmp_path: Path) -> None:
    profile_dir = tmp_path / "profile"
    profile_dir.mkdir()
    (profile_dir / "cv.md").write_text(
        "AI Engineer junior en Acme Consulting. Ingeniero informático. "
        "Trabajo con Azure, Power Platform y Copilot Studio.",
        encoding="utf-8",
    )
    (profile_dir / "projects.md").write_text(
        "Agentes en Python, MCP con Groq, n8n y RAG. https://github.com/example-user/agents",
        encoding="utf-8",
    )
    (profile_dir / "preferences.yaml").write_text(
        "salary:\n  current_gross_eur: 20000\n  min_target_gross_eur: 30000\n"
        "weights:\n  encaje_tecnico: 20\n  codigo_agentes: 25\n  salario_vs_actual: 25\n"
        "  remoto_flexibilidad: 15\n  crecimiento_producto: 15\n"
        "anonymize:\n  keep_current_role: AI Engineer junior en Acme Consulting\n",
        encoding="utf-8",
    )

    raw = load_raw_profile(profile_dir)
    assert "Acme Consulting" in raw["cv"]
    assert "MCP" in raw["projects"]

    summary = build_profile_summary(profile_dir=profile_dir)
    assert (profile_dir / "profile_summary.json").exists()
    assert "Python" in summary.skills
    assert "MCP" in summary.skills
    assert "AI Agents" in summary.skills
    assert summary.current_role_company == "AI Engineer junior en Acme Consulting"
    assert "Acme Consulting" in summary.cv_text
    assert "MCP" in summary.projects_text


def test_build_profile_summary_reads_seniority_from_preferences(tmp_path: Path) -> None:
    profile_dir = tmp_path / "profile"
    profile_dir.mkdir()
    (profile_dir / "cv.md").write_text("Python developer", encoding="utf-8")
    (profile_dir / "preferences.yaml").write_text(
        'seniority: "Mid AI Engineer (3 años)"\n',
        encoding="utf-8",
    )
    summary = build_profile_summary(profile_dir=profile_dir)
    assert summary.seniority == "Mid AI Engineer (3 años)"


def test_sanitizer_preserves_dates_versions_and_numbers() -> None:
    raw = (
        "Inicio: 2024-01-15 | Periodo: 2024-2025 | Python 10.12.16 | "
        "Salario: 30.000 EUR | Usuarios: 100000 | Tel: +34 612 345 678"
    )
    sanitized = sanitize_profile_text(raw)
    assert "2024-01-15" in sanitized
    assert "2024-2025" in sanitized
    assert "10.12.16" in sanitized
    assert "30.000" in sanitized
    assert "100000" in sanitized
    assert "+34 612 345 678" not in sanitized
    assert "[TELEFONO_OCULTO]" in sanitized


def test_build_profile_summary_sanitizes_project_evidences(tmp_path: Path) -> None:
    profile_dir = tmp_path / "profile"
    profile_dir.mkdir()
    (profile_dir / "projects.md").write_text(
        "- Agente MCP creado por Alex Demo (alex@example.com, +34 612 345 678)\n",
        encoding="utf-8",
    )
    (profile_dir / "preferences.yaml").write_text(
        "anonymize:\n  enabled: true\n  candidate_name: Alex Demo\n",
        encoding="utf-8",
    )
    summary = build_profile_summary(profile_dir=profile_dir)
    joined = " ".join(summary.project_evidences)
    assert "Alex Demo" not in joined
    assert "alex@example.com" not in joined
    assert "612 345 678" not in joined


def test_sanitizer_does_not_corrupt_c_cpp_or_year_sequences() -> None:
    raw = (
        "Lenguajes: C/C++, Python y SQL\n"
        "Experiencia 2021 2022 2023 en proyectos de IA\n"
        "Dirección: Calle Mayor 14, 46001 Valencia\n"
    )
    sanitized = sanitize_profile_text(raw, keep_city="Valencia, España")
    assert "C/C++" in sanitized
    assert "2021 2022 2023" in sanitized
    assert "Calle Mayor 14" not in sanitized
    assert "[DIRECCION_OCULTA]" in sanitized


def test_sanitizer_hides_schemeless_linkedin_and_dni() -> None:
    raw = "Perfil: linkedin.com/in/alex-demo | DNI: 12345678Z | NIE: X1234567L"
    sanitized = sanitize_profile_text(raw)
    assert "linkedin.com/in/alex-demo" not in sanitized
    assert "12345678Z" not in sanitized
    assert "X1234567L" not in sanitized
    assert "[LINKEDIN_OCULTO]" in sanitized
    assert "[ID_OCULTO]" in sanitized


@pytest.mark.parametrize("form", ["NFC", "NFD"])
@pytest.mark.parametrize("name_form", ["NFC", "NFD"])
def test_sanitizer_hides_the_name_in_any_unicode_form(form: str, name_form: str) -> None:
    text = unicodedata.normalize(form, "CV de Begoña Núñez Ibáñez. begoña núñez. Ibáñez, Begoña. BEGOÑA NÚÑEZ IBÁÑEZ")
    out = sanitize_profile_text(text, candidate_name=unicodedata.normalize(name_form, "Begoña Núñez Ibáñez"))
    assert out == "CV de [CANDIDATO]. [CANDIDATO]. [CANDIDATO]. [CANDIDATO]"


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        ("Marta Gil Ríos", "Hola, soy Marta", "Hola, soy [CANDIDATO]"),
        ("Marta Gil Ríos", "Firmado: Gil. Srta. Rios", "Firmado: [CANDIDATO]. Srta. [CANDIDATO]"),
        ("Marta Gil Ríos", "soy marta, de pasar mil ríos", "soy [CANDIDATO], de pasar mil ríos"),
        ("Rosa de la Cruz", "Rosa de la Cruz creó la rosa de los vientos", "[CANDIDATO] creó la rosa de los vientos"),
        ("Rosa de la Cruz", "ROSA cruzó la calle de la Cruz", "[CANDIDATO] cruzó la calle de la [CANDIDATO]"),
        ("Ana M. Pérez-Luz", "Ana M. Pérez Luz, ana_perez y Pérez-Luz", "[CANDIDATO], [CANDIDATO] y [CANDIDATO]"),
        ("Ana Sol", "La ana y el sol; analista, Solidez", "La ana y el sol; analista, Solidez"),
        ("Van Li", "Van Li usa la van de Li", "[CANDIDATO] usa la van de [CANDIDATO]"),
        ("Kübra Yıldığ", "kubra Yıldığ y Yıldıg", "[CANDIDATO] y [CANDIDATO]"),
        ("Ana Prueba", "https://github.com/ana-prueba/app de Ana", "https://github.com/ana-prueba/app de [CANDIDATO]"),
        ("", "Hola, soy Marta", "Hola, soy Marta"),
        ("...", "Hola... soy Marta", "Hola... soy Marta"),
    ],
)
def test_sanitizer_hides_each_part_of_the_name(name: str, text: str, expected: str) -> None:
    assert sanitize_profile_text(text, candidate_name=name) == expected


@pytest.mark.parametrize(
    "line",
    [
        "Calle Mayor s/n",
        "C/ Mayor, s/n",
        "Carrer de Balmes 14, 08007 Barcelona",
        "carrer major 3",
        "Vivo en Passeig de Gràcia, 25 2º",
        "Plaça de l'Ajuntament 1",
        "Rúa do Vilar, 8",
        "Camino de los Olivos 3",
        "Camí de Vera s/n",
        "Ronda de Toledo nº 15",
        "Travesía San Mateo, 4B",
        "Carretera de Burgos km 12",
        "Urbanización El Pinar 22",
        "RONDA DE TOLEDO 15",
        "Av. Diagonal 100",
        "av. de la constitución, 7",
        "Av Diagonal 100",
        "Avgda. Meridiana 4",
        "Avinguda Meridiana 4",
        "Pza. Mayor 2",
        "Pl. Catalunya 1",
        "Pº de la Castellana 100",
        "Gran Vía 12",
        "gran via, 12, 3º B",
        "Gran Vía de les Corts Catalanes 585",
        "Rambla Catalunya 8",
        "La Rambla, 45",
        "Las Ramblas 45",
        "Glorieta de Bilbao 3",
        "Pasaje San Pedro 6",
        "Via Laietana 3",
        "AV DIAGONAL 100",
        "C/. Mayor 5",
        "Cl. Mayor 5",
        "Pº. Castellana 100",
        "Pso. Castellana 100",
        "Pg. de Gràcia 12",
        "Travesia del Pez 3",
        "Carrer Major 12 de Martorell",
        "Ronda Sant Pau 8 de Abrera",
        "Carrer Aribau 120. 2019-2021 Acme",
        "Carrer Major 3 locales 2",
        "Av. Diagonal 12 de Martorell",
        "Gran Vía 12. 2019-2021 Acme",
    ],
)
@pytest.mark.parametrize("form", ["NFC", "NFD"])
def test_sanitizer_hides_address_lines(line: str, form: str) -> None:
    text = unicodedata.normalize(form, f"Antes\n{line}\nDespués")
    assert sanitize_profile_text(text) == "Antes\n[DIRECCION_OCULTA]\nDespués"


@pytest.mark.parametrize(
    "line",
    [
        "Ronda de financiación 2024",
        "Ronda de Financiación 2024",
        "Ronda Seed 3M",
        "Ronda Serie A 12 millones",
        "Camino de datos 3",
        "Carretera y transporte: 14 camiones",
        "Placa base 3 y montaje",
        "Urbanización de 200 viviendas",
        "Camino Escolar Seguro, premio 2023",
        "09/2019-06/2021 y 09/2019 - 06/2021",
        "01/02/2024-05/06/2025 y 01/02/24-05/06/24",
        "Cursos 2021/2022/2023 y 2021/22-2022/23",
        "HTTP 200/201/404, bandas 900/1800/2100",
        "Facturé 12.345.678 y ahorré 1.234.567 a la empresa",
        "Versión 10.20.30",
        "Encargada en Gran Vía, 12 empleados",
        "Tienda de Gran Vía 2024",
        "Obras en La Rambla con 14 locales",
        "Técnico AV con 5 años",
        "Conexión vía API 3",
        "Soporte Vía Zendesk 24/7",
        "Ventas online Vía Shopify 30 pedidos",
        "Zara Gran Vía 03/2019 - 05/2021",
        "Zara Rambla Catalunya 03/2019 - 05/2021",
        "Zara Gran Vía, 09-2019 a 10-2021",
        "Primark Gran Vía 15 de octubre de 2015",
        "Vendedora en Av. América 2019-2021",
        "Encargada en Av. Diagonal, 12 empleados",
        "Administración de AVD y Windows 11",
        "Android AVD 30",
        "Experto en AV. 5 años de experiencia",
        "Técnico AV. Instalé 12 equipos",
        "Hotel Gran Vía 4 estrellas",
        "Presupuesto de 650.000.000 euros",
        "700.000.000 de registros",
        "Equipo de +10\n\n2019-2024 Acme",
        "Ventas de 612.345.678 €",
        "Java 8 11 17 21 25",
        "C++11 y C++14",
    ],
)
def test_sanitizer_keeps_ordinary_lines(line: str) -> None:
    assert sanitize_profile_text(line, candidate_name="Marta Gil Ríos") == line


@pytest.mark.parametrize(
    "text",
    ["612/345/678", "612/34/56/78", "91/234 56 78", "93/1234567", "+34 612/345/678", "+34/612/345/678", "0171/1234567"],
)
def test_sanitizer_hides_phones_with_slashes(text: str) -> None:
    assert sanitize_profile_text(f"Tel. {text}.") == "Tel. [TELEFONO_OCULTO]."
    assert "[TELEFONO_OCULTO]" in sanitize_profile_text(f"01/2024 {text}")


@pytest.mark.parametrize("text", ["12.345.678-Z", "12.345.678Z", "12.345.678 Z", "12.345.678z", "X-1.234.567-L", "1.234.567-L"])
def test_sanitizer_hides_dni_with_dots(text: str) -> None:
    assert sanitize_profile_text(f"DNI {text}, vigente") == "DNI [ID_OCULTO], vigente"


@pytest.mark.parametrize(
    "phone",
    ["+34 612 345 678", "0034 612 345 678", "(+34) 612 345 678", "+34 612 34 56 78", "+34 91 234 56 78", "612 345 678", "612.345.678", "612–345–678", "612  345  678", "00 34 612 345 678", "(0034) 612 345 678",
     "91 234 56 78", "612345678", "+33 6 12 34 56 78", "+1 (415) 555-2671", "+44 (0)20 7946 0958"],
)  # fmt: skip
@pytest.mark.parametrize("after", ["\n28013 Madrid", "\r\n28013 Madrid", " 28013 Madrid", "\n2019 - 2024 Acme", "\nMadrid", " | Madrid"])
def test_sanitizer_hides_the_phone_whatever_follows(phone: str, after: str) -> None:
    out = sanitize_profile_text(f"Ana\n{phone}{after}")
    assert out == f"Ana\n[TELEFONO_OCULTO]{after}"


@pytest.mark.parametrize("text", ["2020-2024 612 345 678 28013", "28013\n+34 612 345 678\n+34 699 111 222", "+34 612 345\n678\n28013 Madrid"])
def test_sanitizer_hides_phones_among_other_numbers(text: str) -> None:
    out = sanitize_profile_text(text)
    assert "[TELEFONO_OCULTO]" in out
    assert not {"612", "345", "678", "699", "111", "222"} & set(out.split())


@pytest.mark.parametrize("phone", ["612 34\n56 78", "(91) 234\n56 78", "(912) 345\n678", "91 234\n5678", "612 34 56\n78", "0034 612\n345 678", "+34 91 234\n56 78", "+34 91 234 56\n78"])
@pytest.mark.parametrize("after", ["", " 28013 Madrid", " 2019 2024"])
def test_sanitizer_hides_whole_phones_split_by_a_pdf(phone: str, after: str) -> None:
    out = sanitize_profile_text(f"Tel. {phone}{after}")
    assert out.startswith("Tel. [TELEFONO_OCULTO]")
    assert not re.search(r"\d", out.replace("28013", "").replace("2019", "").replace("2024", ""))


def test_sanitizer_leaves_what_follows_a_spanish_phone() -> None:
    assert sanitize_profile_text("+34 612 345 678 3 años") == "[TELEFONO_OCULTO] 3 años"
    assert sanitize_profile_text("75 612 34 56 78") == "75 [TELEFONO_OCULTO]"
