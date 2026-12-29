from jobradar.profile.preferences import Preferences, load_preferences, save_preferences, search_queries, search_terms


def test_load_preferences_without_role_aliases(tmp_path) -> None:
    (tmp_path / "preferences.yaml").write_text("target_roles: [Administrativo]\n", encoding="utf-8")

    prefs = load_preferences(tmp_path)

    assert prefs.role_aliases == []
    assert prefs.all_target_roles() == ["Administrativo"]


def test_role_aliases_are_cleaned_and_combined_with_target_roles(tmp_path) -> None:
    prefs = Preferences(
        target_roles=["Administrativo", "  ADMINISTRATIVO "],
        role_aliases=[" administrativo ", "", "  ", "---", "Auxiliar de oficina", " AUXILIAR DE OFICINA "],
    )
    save_preferences(prefs, tmp_path)
    loaded = load_preferences(tmp_path)

    assert loaded.role_aliases == [" administrativo ", "Auxiliar de oficina", " AUXILIAR DE OFICINA "]
    assert loaded.all_target_roles() == ["Administrativo", "Auxiliar de oficina"]


def test_search_queries_ignore_role_aliases() -> None:
    prefs = Preferences(
        target_roles=["Administrativo"],
        role_aliases=["Auxiliar de oficina", "Secretario", "Asistente de oficina"],
        locations={"allowed_cities": ["León", "Girona"]},
        technologies={"want_more": ["Facturación"]},
    )

    assert search_terms(prefs, limit=4) == ["Administrativo", "Facturación"]
    assert search_queries(prefs, limit=4) == [
        ("Administrativo", ""), ("Administrativo", "León"), ("Facturación", ""), ("Administrativo", "Girona"),
    ]

    prefs.target_roles = []
    assert search_terms(prefs) == []
    assert search_queries(prefs, limit=4) == []
