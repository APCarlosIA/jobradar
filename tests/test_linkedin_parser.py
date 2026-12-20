"""Tests TDD para el parser de alertas de LinkedIn (.eml y .html en inbox/)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import imaplib

from jobradar.sources.linkedin_email import LinkedInEmailSource, parse_linkedin_eml


def test_parse_linkedin_alert_eml_fixture() -> None:
    fixture = Path(__file__).resolve().parent.parent / "fixtures" / "linkedin_alert_sample.eml"
    jobs = parse_linkedin_eml(fixture.read_bytes())

    assert len(jobs) == 2
    assert jobs[0].title == "Applied AI Engineer (Python & Agents)"
    assert jobs[0].company == "Acme AI Product"
    assert "Valencia" in jobs[0].location
    assert jobs[0].remote_type == "hybrid"
    assert jobs[0].url is not None
    assert "4123456789" in jobs[0].url
    assert "trackingId" not in jobs[0].url

    assert jobs[1].title == "LLM & RAG Developer"
    assert jobs[1].company == "EuroRemote Labs"
    assert jobs[1].remote_type == "remote"


def test_imap_deletes_processed_emails_only_when_enabled(monkeypatch, tmp_path) -> None:
    fixture = Path(__file__).resolve().parent.parent / "fixtures" / "linkedin_alert_sample.eml"
    eml_bytes = fixture.read_bytes()
    deleted_ids: list[bytes] = []
    expunged = False
    readonly_flags: list[bool] = []

    class FakeIMAP:
        def __init__(self, host, port):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def login(self, user, password):
            return "OK", []

        def select(self, folder, readonly=False):
            readonly_flags.append(readonly)
            return "OK", [b"1"]

        def uid(self, command, *args):
            cmd = command.lower()
            if cmd == "search":
                return "OK", [b"101"]
            if cmd == "fetch":
                return "OK", [(b"101 (RFC822)", eml_bytes)]
            if cmd == "copy":
                copied.append((args[0], args[1]))
                return "OK", []
            if cmd == "store":
                deleted_ids.append(args[0])
                return "OK", []
            return "OK", []

        def expunge(self):
            nonlocal expunged
            expunged = True
            return "OK", []

        def create(self, folder):
            created_folders.append(folder)
            return "OK", []

    created_folders: list[str] = []
    copied: list[tuple[bytes, str]] = []
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeIMAP)
    monkeypatch.setenv("IMAP_USER", "u")
    monkeypatch.setenv("IMAP_PASSWORD", "p")
    monkeypatch.setenv("IMAP_DELETE_PROCESSED", "true")
    src = LinkedInEmailSource(inbox_dir=tmp_path)

    jobs = src._fetch_imap(
        SimpleNamespace(
            imap_host="imap.gmail.com",
            imap_port=993,
            imap_user="u",
            imap_password="p",
            imap_folder="INBOX",
            imap_delete_processed=True,
        )
    )

    assert len(jobs) == 2
    assert readonly_flags == [True]
    assert deleted_ids == []
    assert expunged is False

    src.on_ingested()
    assert "JobRadar/Processed" in created_folders
    assert (b"101", "JobRadar/Processed") in copied
    assert deleted_ids == [b"101"]
    assert expunged is True
