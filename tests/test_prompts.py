from hashlib import sha256

from jobradar.profile.builder import ProfileSummary
from jobradar.profile.preferences import Preferences
from jobradar.scoring.prompts import build_batch_scoring_messages


def test_scoring_messages_are_byte_identical_without_role_aliases() -> None:
    messages = build_batch_scoring_messages(
        [], ProfileSummary(profile_hash="h"), Preferences(target_roles=["Administrativo"], role_aliases=[]),
    )

    # Huellas de los dos mensajes antes de incorporar role_aliases.
    assert tuple(sha256(message.encode("utf-8")).hexdigest() for message in messages) == (
        "92b726ea22722bdaedfdf4fdb54a1588a17ea61eec988f5693dc7a688952fe89",
        "6434972c1531c25678144c800c374dc32dd2755610253b8b7c5fa49ad63c876d",
    )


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
