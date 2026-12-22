"""Checks for the ingest layer: header mapping, record parsing, ids and dry run."""

import csv
import sqlite3
import zipfile

import pytest

from mneme.ingest import writer
from mneme.ingest.adapters.bindingdb import BindingDBAdapter, build_column_map
from mneme.ingest.adapters.chembl import ChemblAdapter
from mneme.ingest.adapters.glass2 import Glass2Adapter
from mneme.ingest.adapters.psychedelia import PsychedeliaAdapter, normalise_species
from mneme.ingest.adapters.wikipedia import WikipediaAdapter
from mneme.ingest.base import (
    SOURCE_PRIORITY,
    evidence_tier_for,
    parse_relation,
    pki_from_nm,
    stable_record_id,
    validate,
)
from mneme.ingest.run import adapter_for

HEADER = [
    "BindingDB MonomerID",
    "Ligand SMILES",
    "Ligand InChI Key",
    "PubChem CID",
    "Ligand Name in BindingDB",
    "Target Name",
    "UniProt (SwissProt) Primary ID of Target Chain",
    "Target Source Organism According to Curator or DataSource",
    "Ki (nM)",
    "IC50 (nM)",
    "Kd (nM)",
    "EC50 (nM)",
    "Article DOI",
    "PMID",
]

ROWS = [
    [
        "50000001",
        "CCN(CC)C(=O)C1CN(C)C2CC1C2",
        "ZHKDBQNBLGPXSN-UHFFFAOYSA-N",
        "11476012",
        "LSD",
        "5-hydroxytryptamine receptor 2A",
        "P28223",
        "Homo sapiens",
        "3.5",
        "",
        "",
        "",
        "10.1016/j.ejphar.2000.01.001",
        "10000001",
    ],
    [
        "50000002",
        "CN1C2CCC1CC(C2)OC(=O)C3=CC=CC=C3",
        "ZQIHKLBVPOYWMX-UHFFFAOYSA-N",
        "182245",
        "Tropacocaine",
        "Dopamine D2 receptor",
        "P14416",
        "Homo sapiens",
        ">10000",
        "85",
        "",
        "",
        "10.1021/jm0001234",
        "10000002",
    ],
]


@pytest.fixture
def bindingdb_path(tmp_path):
    path = tmp_path / "bindingdb.tsv"
    with open(path, "w", encoding="utf-8", newline="") as handle:
        fixture_writer = csv.writer(handle, delimiter="\t")
        fixture_writer.writerow(HEADER)
        fixture_writer.writerows(ROWS)
    return path


def test_column_map():
    mapping = build_column_map(HEADER)
    assert mapping["cid"] == 3
    assert mapping["uniprot"] == 6
    assert mapping["metric:Ki"] == 8
    assert mapping["metric:EC50"] == 11


def test_records(bindingdb_path):
    records = list(BindingDBAdapter().records(str(bindingdb_path)))

    assert len(records) == 3
    first = records[0]
    assert first["metric_type"] == "Ki"
    assert first["value_nm"] == 3.5
    assert round(first["pki_value"], 4) == round(pki_from_nm(3.5), 4)
    assert first["cid"] == 11476012
    assert first["uniprot"] == "P28223"

    censored = [record for record in records if record["relation"] == ">"]
    assert len(censored) == 1
    assert censored[0]["value_nm"] == 10000.0

    ids = [record["source_record_id"] for record in records]
    assert len(set(ids)) == len(ids)
    assert stable_record_id("a", "b") == stable_record_id("a", "b")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(">10000", (">", "10000")), ("~7.5", ("~", "7.5")), ("  12 ", (None, "12")), ("", (None, ""))],
)
def test_relation_and_values(raw, expected):
    assert parse_relation(raw) == expected


def test_validation():
    good = {"uniprot": "P28223", "cid": 1, "metric_type": "Ki", "value_nm": 3.5, "source_record_id": "abc"}
    assert validate(good) == []
    assert validate({**good, "uniprot": None}) == ["missing uniprot"]
    assert validate({**good, "value_nm": -1}) == ["value_nm must be positive"]


def build_psychedelia_fixture(path):
    files = {
        "compounds.csv": "archive_id,name,record_name,pubchem_cid,inchikey,smiles\n"
        "1,LSD,LSD,5761,VAYOSLLFUXYJDT-RDTXWAMCSA-N,CCN\n",
        "target_annotations.csv": "target,uniprot,gene\n5-hydroxytryptamine receptor 2A,P28223,HTR2A\n",
        "target_synonyms.csv": "alias,target\n5-HT2A,5-HT2A\n5-hydroxytryptamine receptor 2A,5-HT2A\n",
        "bibliography.csv": "pmid,title,journal,year,authors\n10000001,A title,Neuropharmacology,1999,Someone A\n",
        "activity_records.csv": (
            "activity_id,archive_id,target,target_is_molecular,type,relation,value_nM,"
            "assay_type,organism,reference_pmid,source,verdict,reference_doi\n"
            "11,1,5-HT2A,True,Ki,=,3.5,B,Homo sapiens,10000001,ChEMBL,accept,\n"
            "12,1,5-HT2A,True,Ki,=,99,B,HUMAN,,ChEMBL,quarantine,\n"
            "13,1,Rattus norvegicus,False,Ki,=,7,B,HUMAN,,ChEMBL,accept,\n"
            "14,1,5-HT2A,True,Potency,=,12,B,HUMAN,,ChEMBL,accept,\n"
        ),
        "activity_records_nimh_pdsp.csv": (
            "activity_id,archive_id,target,target_is_molecular,type,relation,value_nM,"
            "assay_type,organism\n"
            "21,1,5-HT2A,True,Ki,,2.5,B,RAT\n"
        ),
    }
    with zipfile.ZipFile(path, "w") as archive:
        for name, body in files.items():
            archive.writestr("dataset/" + name, body)
    return path


def test_psychedelia(tmp_path):
    path = build_psychedelia_fixture(tmp_path / "psil_fixture.zip")
    records = list(PsychedeliaAdapter().records(str(path)))

    assert len(records) == 2
    chembl = [record for record in records if record["upstream_source"] == "chembl"][0]
    assert chembl["uniprot"] == "P28223"
    assert chembl["gene"] == "HTR2A"
    assert chembl["species"] == "human"
    assert chembl["method_type"] == "binding"
    assert chembl["pmid"] == "10000001"
    assert chembl["paper_title"] == "A title"
    assert round(chembl["pki_value"], 4) == round(pki_from_nm(3.5), 4)

    pdsp = [record for record in records if record["upstream_source"] == "nimh_pdsp"][0]
    assert pdsp["species"] == "rat"
    assert pdsp["value_nm"] == 2.5

    assert normalise_species("Rattus norvegicus") == "rat"
    assert normalise_species("HUMAN") == "human"
    assert normalise_species("") == "unspecified"


GLASS2_HEADER = (
    "pair_id\tuci\tcompound_inchikey\ttarget_uniprot_id\tsource_database\t"
    "source_compound_id\tstandard_type\tstandard_relation\tstandard_value\t"
    "standard_units\tactivity_comment\tpmid\tdoi\tclassification\taction_type\n"
)
GLASS2_ROWS = (
    "GLASS00000001\tUCI:1\tAAAAA-UHFFFAOYSA-N\tP28223\tbindingdb\t5001\tKi\t=\t3.5\tnM\t\t1001\t\tactive\t\n"
    "GLASS00000002\tUCI:2\tBBBBB-UHFFFAOYSA-N\tP14416\tbindingdb,chembl\t5002\tIC50\t>\t2.0\tuM\t\t1002\t10.1/x\tactive\tantagonist\n"
    "GLASS00000003\tUCI:3\tCCCCC-UHFFFAOYSA-N\tP14416\tchembl\t\tKi\t\t\tNot Determined\t\t1003\t\tinactivate\t\n"
)


def test_glass2(tmp_path):
    path = tmp_path / "glass2_fixture.tsv"
    path.write_text(GLASS2_HEADER + GLASS2_ROWS, encoding="utf-8")
    records = list(Glass2Adapter().records(str(path)))

    assert len(records) == 2
    first = records[0]
    assert first["metric_type"] == "Ki"
    assert first["value_nm"] == 3.5
    assert first["inchikey"] == "AAAAA-UHFFFAOYSA-N"
    assert first["upstream_source"] == "bindingdb"
    assert first["confidence"] == "medium"

    second = records[1]
    assert second["value_nm"] == 2000.0
    assert second["relation"] == ">"
    assert second["upstream_source"] == "bindingdb+chembl"
    assert second["action_type"] == "antagonist"


def build_chembl_fixture(path):
    connection = sqlite3.connect(path)
    connection.executescript("""
        CREATE TABLE activities (activity_id INT, standard_type TEXT, standard_relation TEXT,
            standard_value REAL, standard_units TEXT, pchembl_value REAL, molregno INT,
            assay_id INT, doc_id INT);
        CREATE TABLE assays (assay_id INT, assay_type TEXT, assay_organism TEXT, tid INT);
        CREATE TABLE target_components (tid INT, component_id INT);
        CREATE TABLE component_sequences (component_id INT, accession TEXT);
        CREATE TABLE target_dictionary (tid INT, pref_name TEXT, organism TEXT);
        CREATE TABLE molecule_dictionary (molregno INT, pref_name TEXT);
        CREATE TABLE compound_structures (molregno INT, standard_inchi_key TEXT, canonical_smiles TEXT);
        CREATE TABLE docs (doc_id INT, pubmed_id INT, doi TEXT, title TEXT, journal TEXT,
            year INT, authors TEXT);
        INSERT INTO activities VALUES (1,'Ki','=',3.5,'nM',8.46,10,100,1000);
        INSERT INTO activities VALUES (2,'Ki','=',7.0,'%',NULL,10,100,1000);
        INSERT INTO activities VALUES (3,'Potency','=',1.0,'nM',NULL,10,100,1000);
        INSERT INTO assays VALUES (100,'B','Homo sapiens',50);
        INSERT INTO target_components VALUES (50,7);
        INSERT INTO component_sequences VALUES (7,'P28223');
        INSERT INTO target_dictionary VALUES (50,'5-HT2A','Homo sapiens');
        INSERT INTO molecule_dictionary VALUES (10,'LSD');
        INSERT INTO compound_structures VALUES (10,'VAYOSLLFUXYJDT-RDTXWAMCSA-N','CCN');
        INSERT INTO docs VALUES (1000,10000001,'10.1/x','A title','Neuropharmacology',1999,'Someone A');
    """)
    connection.commit()
    connection.close()
    return path


def test_chembl(tmp_path):
    path = build_chembl_fixture(tmp_path / "chembl_fixture.db")
    adapter = ChemblAdapter()
    records = list(adapter.records(str(path)))

    assert len(records) == 1
    assert dict(adapter.stats) == {"bad_unit": 1}
    first = records[0]
    assert first["uniprot"] == "P28223"
    assert first["metric_type"] == "Ki"
    assert first["value_nm"] == 3.5
    assert round(first["pki_value"], 4) == 8.46
    assert first["species"] == "Homo sapiens"
    assert first["method_type"] == "binding"
    assert first["pmid"] == "10000001"
    assert first["upstream_source"] == "chembl"


def test_dry_run(bindingdb_path):
    summary = writer.load(BindingDBAdapter(), str(bindingdb_path), dry_run=True)
    assert summary["read"] == 3
    assert summary["written"] == 3
    assert summary["rejected"] == 0


def test_adapter_registry_returns_requested_source():
    assert isinstance(adapter_for("bindingdb"), BindingDBAdapter)
    assert adapter_for("bindingdb").name == "bindingdb"


def test_wikipedia_is_always_a_pooled_source():
    assert evidence_tier_for("wikipedia") == "pooled"
    assert evidence_tier_for("bindingdb") == "primary"
    assert evidence_tier_for("chembl") == "primary"
    other_priorities = [value for source, value in SOURCE_PRIORITY.items() if source != "wikipedia"]
    assert SOURCE_PRIORITY["wikipedia"] > max(other_priorities)

    record = {
        "cid": 1,
        "name": "LSD",
        "uniprot": "P28223",
        "metric_type": "Ki",
        "value_nm": 10.0,
        "pki_value": 8.0,
        "doi": "https://doi.org/10.1/ABC.",
        "source_record_id": "record-1",
    }
    wiki_row = writer._measurement_rows([{**record, "doi": None}], "wikipedia", "live")[0]
    binding_row = writer._measurement_rows([record], "bindingdb", None)[0]
    chembl_row = writer._measurement_rows([{**record, "doi": "10.1/abc"}], "chembl", "37")[0]
    assert wiki_row[-3] == "pooled"
    assert binding_row[-3] == "primary"
    assert binding_row[-2] == chembl_row[-2] == "doi:10.1/abc"
    assert binding_row[-1] == "https://doi.org/10.1/abc"


def test_wikipedia_adapter_marks_records_as_pooled(tmp_path, monkeypatch):
    path = tmp_path / "wikipedia_records.jsonl"
    path.write_text(
        '{"cid": 1, "name": "LSD", "uniprot": "P28223", "species": null, '
        '"metric_type": "Ki", "relation": null, "value_nm": 10.0, "emax": null, '
        '"title": "LSD", "revid": "123", "target_label": "5-HT2A"}\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(
        WikipediaAdapter,
        "_target_map",
        lambda self: {"P28223": ("HTR2A", "5-HT2A")},
    )

    records = list(WikipediaAdapter(cid_allow={1}).records(str(path)))

    assert len(records) == 1
    assert records[0]["evidence_tier"] == "pooled"
    assert records[0]["confidence"] == "medium"
    assert records[0]["source_url"] == "https://en.wikipedia.org/w/index.php?title=LSD&oldid=123"
