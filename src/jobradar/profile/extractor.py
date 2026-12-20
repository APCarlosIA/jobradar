"""Extracción de texto desde cv.pdf / cv.md, linkedin.md y projects.md."""

from __future__ import annotations

from pathlib import Path
from pypdf import PdfReader


def extract_pdf_text(pdf_path: Path) -> str:
    """Extrae texto plano de un PDF usando pypdf."""
    reader = PdfReader(str(pdf_path))
    pages = [page.extract_text() or "" for page in reader.pages]
    return "\n".join(pages).strip()


def load_raw_profile(profile_dir: Path) -> dict[str, str]:
    """Carga el contenido textual de CV, LinkedIn y proyectos personales."""
    cv_text = ""
    pdf_path = profile_dir / "cv.pdf"
    md_path = profile_dir / "cv.md"
    if pdf_path.exists():
        cv_text = extract_pdf_text(pdf_path)
    elif md_path.exists():
        cv_text = md_path.read_text(encoding="utf-8")

    linkedin_path = profile_dir / "linkedin.md"
    linkedin_text = linkedin_path.read_text(encoding="utf-8") if linkedin_path.exists() else ""

    projects_path = profile_dir / "projects.md"
    projects_text = projects_path.read_text(encoding="utf-8") if projects_path.exists() else ""

    return {
        "cv": cv_text.strip(),
        "linkedin": linkedin_text.strip(),
        "projects": projects_text.strip(),
    }
