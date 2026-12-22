"""Checks for the expanded pharmacology adapters."""

from __future__ import annotations

import csv
import lzma

from openpyxl import Workbook

from mneme.ingest import writer
from mneme.ingest.adapters.bsa import BsaAdapter
from mneme.ingest.adapters.drugcentral import DrugCentralAdapter
from mneme.ingest.adapters.multitargetdb import MultiTargetDbAdapter
from mneme.ingest.adapters.papyrus import PapyrusAdapter
from mneme.ingest.adapters.pdsp import PdspAdapter
from mneme.ingest.base import evidence_tier_for
from mneme.ingest.pubchem_assay import PubChemAssayAdapter, records_from_concise
from mneme.ingest.run import adapter_for
from mneme.ingest.trim_scope import allowed_name_slugs, allowed_substance_ids, slugify_name


def test_pdsp_fixture(tmp_path):
    path = tmp_path / "KiDatabase.csv"
    with open(path, "w", encoding="utf-8", newline="") as handle:
        fixture = csv.writer(handle)
        fixture.writerow(
            [
                "Number", "Name", "Unigene", "Ligand ID", " Ligand Name", "SMILES", "CAS",
                "NSC", "Hotligand", "species", "source", "ki Note", "ki Val", "Reference", "Link",
            ]
        )
        fixture.writerow(
            [1, "5-HT2C", "HTR2C", 172, "5-Methoxytryptamine", "COC1=CC=CC=C1", "", "", "3H-MESULERGINE",
             "PIG", "Choroid Plexus", "", "23.4", "HOYER, 1989", ""]
        )
        fixture.writerow(
            [2, "5-HT2C", "HTR2C", 205, "8-OH-DPAT", "CCCN", "", "", "3H-MESULERGINE",
             "RAT", "CORTEX", ">", "10000", "HOYER ET AL., 1985", ""]
        )
        fixture.writerow(
            [3, "D2", "", 999, "Dopamine ligand", "CCN", "", "", "3H-SPIPERONE",
             "HUMAN", "CLONED", "", "7.5", "Test reference",
             "http://www.ncbi.nlm.nih.gov/entrez/query.fcgi?cmd=Retrieve&db=pubmed&list_uids=12345678"]
        )
        fixture.writerow(
            [4, "Kinase ABL1", "ABL1", 1, "Imatinib", "CC", "", "", "3H-X", "HUMAN", "CLONED", "", "10", "", ""]
        )
        fixture.writerow(
            [5, "5-HT2C", "HTR2C", 1, "Bad", "CC", "", "", "3H-X", "HUMAN", "CLONED", "", "0", "", ""]
        )

    adapter = PdspAdapter()
    records = list(adapter.records(str(path)))

    assert len(records) == 3
    assert records[0]["uniprot"] == "P28335"
    assert records[0]["gene"] == "HTR2C"
    assert records[0]["species"] == "pig"
    assert records[0]["method_type"] == "binding"
    assert records[1]["relation"] == ">"
    assert records[1]["value_nm"] == 10000.0
    assert records[2]["uniprot"] == "P14416"
    assert records[2]["pmid"] == "12345678"
    assert dict(adapter.stats) == {"unmapped_target": 1, "bad_value": 1}


def _bsa_row(**overrides):
    row = [None] * 38
    row[0] = "David Gloriam"
    row[1] = "10.1002/cmdc.201900575"
    row[2] = "Table"
    row[3] = 1
    row[4] = "7a"
    row[5] = "PubChem CID"
    row[6] = 146025791
    row[8] = "DAMGO"
    row[11] = "OPRM_HUMAN"
    row[14] = "HEK-293"
    row[15] = "Arrestin-3"
    row[16] = "Arrestin"
    row[19] = "Recruitment"
    row[20] = "Transducer"
    row[21] = "β-arrestin recruitment"
    row[24] = "Full agonist"
    row[25] = "pEC50"
    row[26] = "="
    row[27] = 8.0
    row[28] = "nM"
    row[30] = "Emax"
    row[31] = "="
    row[32] = 90
    row[33] = "%"
    for index, value in overrides.items():
        row[int(index[1:])] = value
    return row


def test_bsa_fixture(tmp_path):
    path = tmp_path / "bsa.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Data"
    sheet.append(["header"] * 38)
    sheet.append(_bsa_row())
    workbook.save(path)

    adapter = BsaAdapter()
    records = list(adapter.records(str(path)))

    assert len(records) == 2
    potency = [record for record in records if record["metric_type"] == "EC50"][0]
    assert potency["uniprot"] == "P35372"
    assert potency["cid"] == 146025791
    assert potency["value_nm"] == 10.0
    assert potency["pki_value"] == 8.0
    assert potency["signaling_pathway"] == "Arrestin"
    assert potency["doi"] == "10.1002/cmdc.201900575"
    efficacy = [record for record in records if record["metric_type"] == "Emax"][0]
    assert efficacy["emax"] == 90.0
    assert efficacy["value_nm"] is None
    assert efficacy["source_record_id"] != potency["source_record_id"]


def test_drugcentral_fixture(tmp_path):
    path = tmp_path / "drug.target.interaction.tsv"
    header = [
        "DRUG_NAME", "STRUCT_ID", "TARGET_NAME", "TARGET_CLASS", "ACCESSION", "GENE", "SWISSPROT",
        "ACT_VALUE", "ACT_UNIT", "ACT_TYPE", "ACT_COMMENT", "ACT_SOURCE", "RELATION", "MOA",
        "MOA_SOURCE", "ACT_SOURCE_URL", "MOA_SOURCE_URL", "ACTION_TYPE", "TDL", "ORGANISM",
    ]
    with open(path, "w", encoding="utf-8", newline="") as handle:
        fixture = csv.writer(handle, delimiter="\t", quotechar='"')
        fixture.writerow(header)
        fixture.writerow(
            ["azasetron", 267, "5-hydroxytryptamine receptor 3A", "GPCR", "P46098", "HTR3A", "5HT3A",
             "9.268", "", "Ki", "", "SCIENTIFIC LITERATURE", "=", 1, "SCIENTIFIC LITERATURE",
             "https://pubmed.ncbi.nlm.nih.gov/19967488/", "", "ANTAGONIST", "Tclin", "Homo sapiens"]
        )
        fixture.writerow(
            ["multi", 1, "5-HT2A", "GPCR", "P28223|P12345", "HTR2A|X", "", "8", "", "Ki", "", "PDSP", "=",
             0, "", "", "", "", "Homo sapiens"]
        )

    adapter = DrugCentralAdapter()
    records = list(adapter.records(str(path)))

    assert len(records) == 1
    record = records[0]
    assert record["value_nm"] == 10 ** (9 - 9.268)
    assert record["pki_value"] == 9.268
    assert record["action_type"] == "antagonist"
    assert record["pmid"] == "19967488"
    assert dict(adapter.stats) == {"multi_component_target": 1}


def test_papyrus_fixture(tmp_path):
    path = tmp_path / "papyrus.tsv.xz"
    header = [
        "Activity_ID", "Quality", "source", "SMILES", "InChIKey", "target_id", "TID", "accession",
        "AID", "doc_id", "all_doc_ids", "type_IC50", "type_EC50", "type_KD", "type_Ki",
        "relation", "pchembl_value", "pchembl_value_Mean",
    ]
    rows = [
        ["A1", "High", "ChEMBL34", "CCN", "ZHKDBQNBLGPXSN-UHFFFAOYSA-N", "P28223_WT",
         "ChEMBL:CHEMBL224;HGNC:HTR2A", "P28223", "CHEMBL123", "PMID:12345678", "", "1", "0", "0", "0",
         "=", "8.5", "8.5"],
        ["A2", "High", "ChEMBL34", "CCN", "ZHKDBQNBLGPXSN-UHFFFAOYSA-N", "P00533_WT",
         "ChEMBL:CHEMBL203", "P00533", "CHEMBL124", "PMID:12345679", "", "1", "0", "0", "0",
         "=", "6.0", "6.0"],
    ]
    with lzma.open(path, "wt", encoding="utf-8", newline="") as handle:
        fixture = csv.writer(handle, delimiter="\t")
        fixture.writerow(header)
        fixture.writerows(rows)

    adapter = PapyrusAdapter()
    records = list(adapter.records(str(path)))

    assert len(records) == 1
    assert records[0]["uniprot"] == "P28223"
    assert records[0]["gene"] == "HTR2A"
    assert records[0]["metric_type"] == "IC50"
    assert records[0]["value_nm"] == 10 ** (9 - 8.5)
    assert records[0]["upstream_source"] == "chembl34"
    assert dict(adapter.stats) == {"out_of_scope": 1}


def test_multitargetdb_fixture(tmp_path):
    base = tmp_path / "mtdb"
    base.mkdir()
    (base / "MultiTargetDB_Targets.tsv").write_text(
        "uniprot_ac\tgene_symbol\tprotein_name\torganism\n"
        "P14416\tDRD2\tD(2) dopamine receptor\tHomo sapiens\n"
        "P00533\tEGFR\tEpidermal growth factor receptor\tHomo sapiens\n",
        encoding="utf-8",
    )
    (base / "MultiTargetDB_Molecules.tsv").write_text(
        "inchikey\tcanonical_smiles\tcompound_name\n"
        "MNVXJRRRFDLIDB-UHFFFAOYSA-N\tCOc1ccc\tHaloperidol-like\n",
        encoding="utf-8",
    )
    (base / "MultiTargetDB_Measurement_Provenance.tsv").write_text(
        "activity_row_id\tinchikey\tuniprot_ac\tsource_db\tsource_record_id\tactivity_type\t"
        "original_value\toriginal_unit\tnormalized_pchembl\trelation\tassay_ref\tassay_type\t"
        "reference_doi\treference_pmid\treference_patent\tsource_url\n"
        "1\tMNVXJRRRFDLIDB-UHFFFAOYSA-N\tP14416\tChEMBL\t59914\tIC50\t50\t nM\t7.3\t=\t"
        "CHEMBL671073\tB\t10.1016/s0960-894x(98)00361-8\t9873481\t\thttps://example.org/a\n"
        "2\tMNVXJRRRFDLIDB-UHFFFAOYSA-N\tP00533\tChEMBL\t59915\tIC50\t10\tnM\t8.0\t=\t"
        "CHEMBL671074\tB\t\t123\t\thttps://example.org/b\n",
        encoding="utf-8",
    )

    adapter = MultiTargetDbAdapter()
    records = list(adapter.records(str(base)))

    assert len(records) == 1
    record = records[0]
    assert record["uniprot"] == "P14416"
    assert record["gene"] == "DRD2"
    assert record["name"] == "Haloperidol-like"
    assert record["value_nm"] == 50.0
    assert record["pki_value"] == 7.3
    assert record["upstream_source"] == "chembl"
    assert record["pmid"] == "9873481"
    assert dict(adapter.stats) == {"out_of_scope": 1}


def test_new_adapters_registry_and_tiers():
    assert isinstance(adapter_for("pdsp"), PdspAdapter)
    assert isinstance(adapter_for("bsa"), BsaAdapter)
    assert isinstance(adapter_for("drugcentral"), DrugCentralAdapter)
    assert isinstance(adapter_for("papyrus"), PapyrusAdapter)
    assert isinstance(adapter_for("multitargetdb"), MultiTargetDbAdapter)
    assert isinstance(adapter_for("pubchem_assay"), PubChemAssayAdapter)
    assert evidence_tier_for("pdsp") == "primary"
    assert evidence_tier_for("bsa") == "primary"
    assert evidence_tier_for("pubchem_assay") == "primary"
    assert evidence_tier_for("drugcentral") == "pooled"
    assert evidence_tier_for("papyrus") == "pooled"
    assert evidence_tier_for("multitargetdb") == "pooled"


def test_dry_run_new_sources(tmp_path):
    path = tmp_path / "KiDatabase.csv"
    path.write_text(
        "Number,Name,Unigene, Ligand Name,SMILES,Hotligand,species,source,ki Note,ki Val,Reference,Link\n"
        "1,5-HT2C,HTR2C,5-Methoxytryptamine,COC1=CC=CC=C1,3H-MESULERGINE,PIG,Choroid Plexus,,23.4,HOYER,1989,\n",
        encoding="utf-8",
    )
    summary = writer.load(PdspAdapter(), str(path), dry_run=True)
    assert summary["written"] == 1


def test_pubchem_concise_parsing_deduplicates_sid():
    text = (
        "AID,SID,CID,Activity Outcome,Target Accession,Target GeneID,Activity Value [uM],"
        "Activity Name,Assay Name,Assay Type,PubMed ID,RNAi\n"
        "1963586,144205501,71580,Active,,3356,0.0004,Ki,HTR2A binding assay,Confirmatory,12345678,\n"
        "1963586,144205501,71580,Active,AAH96839,3356,0.0004,Ki,HTR2A binding assay,Confirmatory,12345678,\n"
        "1963586,144205502,71581,Inactive,AAH96839,3356,20,Ki,HTR2A binding assay,Confirmatory,,\n"
        "1963586,144205503,71582,Active,AAH96839,3356,0.5,Potency,HTR2A binding assay,Confirmatory,,\n"
    )
    records = list(records_from_concise(1963586, text, "P28223", "HTR2A", "Homo sapiens"))

    assert len(records) == 1
    record = records[0]
    assert record["cid"] == 71580
    assert record["metric_type"] == "Ki"
    assert record["value_nm"] == 0.4
    assert record["pmid"] == "12345678"
    assert record["source_record_id"]


def test_pubchem_adapter_filters_catalog_cids(tmp_path):
    path = tmp_path / "pubchem.jsonl"
    path.write_text(
        '{"cid": 1, "name": "inside"}\n{"cid": 2, "name": "outside"}\n',
        encoding="utf-8",
    )
    adapter = PubChemAssayAdapter(cid_allow={1})
    records = list(adapter.records(str(path)))
    assert [record["cid"] for record in records] == [1]
    assert dict(adapter.stats) == {"not_in_catalog": 1}


def test_catalog_scope_is_passed_to_adapters():
    scope = {
        "cids": [5761],
        "inchikeys": ["VAYOSLLFUXYJDT-RDTXWAMCSA-N"],
        "names": ["LSD"],
        "aliases": ["Acid"],
    }
    assert adapter_for("pdsp", scope).name_allow == {"lsd", "acid"}
    assert adapter_for("bsa", scope).cid_allow == {5761}
    assert adapter_for("drugcentral", scope).name_allow == {"lsd", "acid"}
    assert adapter_for("papyrus", scope).inchikey_allow == {"VAYOSLLFUXYJDT-RDTXWAMCSA-N"}
    assert adapter_for("multitargetdb", scope).inchikey_allow == {"VAYOSLLFUXYJDT-RDTXWAMCSA-N"}
    assert adapter_for("pubchem_assay", scope).cid_allow == {5761}


def test_allowed_substance_ids_include_names_and_aliases():
    scope = {
        "cids": [5761],
        "inchikeys": ["VAYOSLLFUXYJDT-RDTXWAMCSA-N"],
        "names": ["LSD"],
        "aliases": ["Lysergic acid diethylamide", "acid"],
    }
    ids = allowed_substance_ids(scope)
    assert "cid:5761" in ids
    assert "ik:VAYOSLLFUXYJDT-RDTXWAMCSA-N" in ids
    assert "name:lsd" in ids
    assert "name:lysergic acid diethylamide" in ids
    assert "lysergic acid diethylamide" in allowed_name_slugs(scope)
    assert slugify_name("(R)-Ketamine") == "(r) ketamine"
