"""Tests TDD para extracción de perfil, anonimización y profile_summary."""

from __future__ import annotations

from pathlib import Path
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
