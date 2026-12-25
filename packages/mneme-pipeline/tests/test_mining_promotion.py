from mneme.pipeline.mining.promote import (
    canonical_metric,
    canonical_species,
    local_substance_id,
    name_candidates,
    resolve_target_name,
    target_key,
)


def test_target_name_resolution_variants():
    cases = {
        "5-HT2A": "P28223",
        "5-ht1F": "P30939",
        "h5HT1A": "P08908",
        "rα2A": "P08913",
        "α1B": "P35368",
        "β2": "P07550",
        "μ receptor": "P35372",
        "Mu-opioid receptor": "P35372",
        "Kappa-opioid receptor": "P41145",
        "Delta-opioid receptor": "P41143",
        "hMOR": "P35372",
        "mMOR": "P35372",
        "σ2": "Q5BJF2",
        "Sigma-1": "Q99720",
        "5-HT3A": "P46098",
        "5-HT1C": "Q13639",
        "5-HT uptake": "P31645",
        "NE": "P23975",
        "DA": "Q01959",
        "Histamine H1": "P35367",
        "Muscarinic M1": "P11229",
        "Adrenergic alpha1B": "P35368",
        "Serotonin 5-HT7": "P34969",
        "NMDA": "Q05586",
        "CYP3A4": "P08684",
        "PBR": "P30536",
    }
    for raw, expected in cases.items():
        assert resolve_target_name(raw) == expected, raw
    assert target_key("hH3 receptor") == "h3"
    assert resolve_target_name("unknown target") is None


def test_metric_family_and_species_normalization():
    assert canonical_metric("pKi") == "Ki"
    assert canonical_metric("Log Kd") == "Kd"
    assert canonical_metric("pEC50") == "EC50"
    assert canonical_metric("Log IC50") == "IC50"
    assert canonical_metric("Emax") == "Emax"
    assert canonical_metric("Cmax") == "Cmax"
    assert canonical_metric("Total recovery") is None
    assert canonical_species("Homo sapiens") == "human"
    assert canonical_species("Rat") == "rat"
    assert canonical_species("guinea-pig") == "guinea pig"
    assert canonical_species("") == "unspecified"
    assert canonical_species("Rat/cow") == "rat/cow"


def test_name_candidates_preserve_stereochemistry_and_strip_salts():
    assert name_candidates("Sumatriptan succinate")[:1] == ["Sumatriptan succinate"]
    assert "Sumatriptan" in name_candidates("Sumatriptan succinate")
    assert "Rizatriptan" in name_candidates("Rizatriptan benzoate")
    assert "4-MeO-PCP" in name_candidates("4-MeO-PCP (CMPD 21104)")
    assert "methiothepin" in name_candidates("(±)-methiothepin (metitepine)")
    candidates = name_candidates("R-(-)-MDMA")
    assert "R-(-)-MDMA" in candidates
    assert "MDMA" not in candidates
    assert local_substance_id("study", "(-)-Fenfluramine") != local_substance_id("study", "(+)-Fenfluramine")
    assert local_substance_id("study", "(-)-Fenfluramine") == local_substance_id("study", "(-)-Fenfluramine")


def test_pubchem_title_matching_rejects_unrelated_abbreviations():
    from mneme.pipeline.mining.promote import _title_matches

    assert _title_matches("Chlorpromazine", "Chlorpromazine")
    assert _title_matches("LY334370", "LY 334370")
    assert _title_matches("Damgo", "Damgo")
    assert not _title_matches("5-F", "5-Formyl-2-methoxyphenylboronic acid")
    assert not _title_matches("HMMA", "Atrolactic acid")
    assert _title_matches("d-lysergic acid", "Lysergic Acid")
