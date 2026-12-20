"""Tests TDD para extracción de perfil, anonimización y profile_summary."""

from __future__ import annotations

from pathlib import Path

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
