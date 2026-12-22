"""Canonical substance identity resolution tests."""

from mneme.core.substances import CatalogSubstance, SubstanceResolver, name_tokens, normalize_name


def _resolver():
    substances = [
        CatalogSubstance("cid:100", "Parent", 100, "AAAA-BBBB-CCCC"),
        CatalogSubstance("wd:Q1", "Parent alias", 100, None),
        CatalogSubstance("dw:parent", "Parent", None, None),
        CatalogSubstance("dc:child", "Child", None, None),
        CatalogSubstance("pwiki:one", "One", None, None),
        CatalogSubstance("pwiki:two", "Two", None, None),
    ]
    aliases = [
        ("cid:100", "P-100"),
        ("cid:100", "parent-100"),
        ("dw:parent", "P-100"),
        ("dc:child", "Kid"),
        ("pwiki:one", "Shared"),
        ("pwiki:two", "Shared"),
    ]
    return SubstanceResolver(substances, aliases)


def test_normalize_and_tokens():
    assert normalize_name("  Parent_100 ") == "parent 100"
    assert name_tokens("A::B::  ::C") == ["A", "B", "C"]


def test_resolves_by_id_cid_inchikey_name_and_alias():
    resolver = _resolver()
    assert resolver.resolve_id(raw_id="wd:Q1") == "cid:100"
    assert resolver.resolve_id(cid=100) == "cid:100"
    assert resolver.resolve_id(inchikey="aaaa-bbbb-cccc") == "cid:100"
    assert resolver.resolve_id(name="parent") == "cid:100"
    assert resolver.resolve_id(name="Kid") == "dc:child"
    assert resolver.resolve_id(name="P-100") == "cid:100"


def test_cid_beats_conflicting_name_and_bundle_names_resolve():
    resolver = _resolver()
    assert resolver.resolve_id(name="Child", cid=100) == "cid:100"
    assert resolver.resolve_id(name="Unknown::Kid") == "dc:child"
    assert resolver.resolve_id(name="Unknown") is None


def test_ambiguous_alias_is_not_guessed():
    resolver = _resolver()
    assert resolver.resolve_id(name="Shared") is None
    assert resolver.get("cid:100").cid == 100
    assert resolver.aliases_for("cid:100") >= {"P-100", "parent-100", "Parent alias", "Parent"}


def test_from_scope_roundtrip():
    scope = {
        "catalog_substances": {
            "cid:100": {"name": "Parent", "cid": 100, "inchikey": "AAAA-BBBB-CCCC"},
            "dw:parent": {"name": "Parent", "cid": None, "inchikey": None},
        },
        "catalog_aliases": {"cid:100": ["P-100"]},
    }
    resolver = SubstanceResolver.from_scope(scope)
    assert resolver.canonical_ids == {"cid:100"}
    assert resolver.resolve_id(raw_id="dw:parent") == "cid:100"
    assert resolver.resolve_id(name="p 100") == "cid:100"
