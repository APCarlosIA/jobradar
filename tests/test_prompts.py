from jobradar.profile.builder import ProfileSummary
from jobradar.profile.preferences import Preferences
from jobradar.scoring.prompts import PROMPT_VERSION, build_batch_scoring_messages


def test_scoring_prompt_version_is_v4() -> None:
    assert PROMPT_VERSION == "v4"


def test_scoring_prompt_requires_prudence_when_description_lacks_evidence() -> None:
    system, _ = build_batch_scoring_messages([], ProfileSummary(profile_hash="h"), Preferences())

    rule = next((line for line in system.splitlines() if "extracto incompleto" in line), "")
    assert "queda cortada" in rule
    assert "omite tareas concretas o requisitos esenciales" in rule
    assert 'NO uses "aplicar"' in rule
    assert 'usa "guardar" salvo que exista un motivo claro para "descartar"' in rule
    assert "indícalo explícitamente en `riesgos`" in rule
    assert "`encaje_tecnico <= 65`" in rule
    assert "sin asumir requisitos no visibles" in rule


def test_scoring_prompt_does_not_penalize_brief_complete_descriptions() -> None:
    system, _ = build_batch_scoring_messages([], ProfileSummary(profile_hash="h"), Preferences())

    assert "breve pero sí detalla tareas y requisitos concretos" in system
    assert "evalúala normalmente sin penalizarla por su extensión" in system


def test_scoring_messages_are_byte_identical_without_role_aliases() -> None:
    summary = ProfileSummary(profile_hash="h")
    messages = build_batch_scoring_messages(
        [], summary, Preferences(target_roles=["Administrativo"], role_aliases=[]),
    )
    default_messages = build_batch_scoring_messages([], summary, Preferences(target_roles=["Administrativo"]))

    assert messages == default_messages
    assert "Variantes de título aceptadas:" not in messages[0]


def test_scoring_prompt_lists_role_aliases_next_to_target_roles() -> None:
    summary = ProfileSummary(profile_hash="h")
    prefs = Preferences(target_roles=["Administrativo"], role_aliases=["Auxiliar de oficina", "Secretario"])

    system, user = build_batch_scoring_messages([], summary, prefs)
    base_system, base_user = build_batch_scoring_messages([], summary, Preferences(target_roles=["Administrativo"]))

    assert system == base_system.replace(
        "- Roles objetivo: Administrativo\n",
        "- Roles objetivo: Administrativo\n- Variantes de título aceptadas: Auxiliar de oficina, Secretario\n",
    )
    assert user == base_user
