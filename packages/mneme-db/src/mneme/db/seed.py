"""
Seed MNEME database with target dictionary and validation rules.
"""

import psycopg2
import psycopg2.extras

from .config import get_conn


def seed_targets(conn):
    """Seed the 64 pharmacologically relevant targets for psychoactive substances."""
    targets = [
        # === GPCRs: 5-HT receptors ===
        ("P28223", "HTR2A", "5-hydroxytryptamine receptor 2A", "5-HT receptor", "human"),
        ("P30939", "HTR1A", "5-hydroxytryptamine receptor 1A", "5-HT receptor", "human"),
        ("P28222", "HTR1B", "5-hydroxytryptamine receptor 1B", "5-HT receptor", "human"),
        ("P28221", "HTR1D", "5-hydroxytryptamine receptor 1D", "5-HT receptor", "human"),
        ("P28566", "HTR1E", "5-hydroxytryptamine receptor 1E", "5-HT receptor", "human"),
        ("P50406", "HTR6", "5-hydroxytryptamine receptor 6", "5-HT receptor", "human"),
        ("P34903", "HTR7", "5-hydroxytryptamine receptor 7", "5-HT receptor", "human"),
        ("Q13639", "HTR2C", "5-hydroxytryptamine receptor 2C", "5-HT receptor", "human"),
        ("P41595", "HTR2B", "5-hydroxytryptamine receptor 2B", "5-HT receptor", "human"),
        ("P46098", "HTR3A", "5-hydroxytryptamine receptor 3A", "5-HT receptor", "human"),
        ("P35345", "HTR4", "5-hydroxytryptamine receptor 4", "5-HT receptor", "human"),
        ("P47898", "HTR5A", "5-hydroxytryptamine receptor 5A", "5-HT receptor", "human"),
        # === GPCRs: Dopamine ===
        ("P21728", "DRD1", "D(1A) dopamine receptor", "Dopamine receptor", "human"),
        ("P21918", "DRD5", "D(1B) dopamine receptor", "Dopamine receptor", "human"),
        ("P14416", "DRD2", "D(2) dopamine receptor", "Dopamine receptor", "human"),
        ("P35462", "DRD3", "D(3) dopamine receptor", "Dopamine receptor", "human"),
        ("P21917", "DRD4", "D(4) dopamine receptor", "Dopamine receptor", "human"),
        # === GPCRs: Adrenergic ===
        ("P35348", "ADRA1A", "Alpha-1A adrenergic receptor", "Adrenergic receptor", "human"),
        ("P35368", "ADRA1B", "Alpha-1B adrenergic receptor", "Adrenergic receptor", "human"),
        ("P25100", "ADRA1D", "Alpha-1D adrenergic receptor", "Adrenergic receptor", "human"),
        ("P08913", "ADRA2A", "Alpha-2A adrenergic receptor", "Adrenergic receptor", "human"),
        ("P18089", "ADRA2B", "Alpha-2B adrenergic receptor", "Adrenergic receptor", "human"),
        ("P18825", "ADRA2C", "Alpha-2C adrenergic receptor", "Adrenergic receptor", "human"),
        ("P08588", "ADRB1", "Beta-1 adrenergic receptor", "Adrenergic receptor", "human"),
        ("P07550", "ADRB2", "Beta-2 adrenergic receptor", "Adrenergic receptor", "human"),
        ("P13945", "ADRB3", "Beta-3 adrenergic receptor", "Adrenergic receptor", "human"),
        # === GPCRs: Acetylcholine ===
        ("P11229", "CHRM1", "Muscarinic acetylcholine receptor M1", "Muscarinic receptor", "human"),
        ("P08172", "CHRM2", "Muscarinic acetylcholine receptor M2", "Muscarinic receptor", "human"),
        ("P20309", "CHRM3", "Muscarinic acetylcholine receptor M3", "Muscarinic receptor", "human"),
        ("P08173", "CHRM4", "Muscarinic acetylcholine receptor M4", "Muscarinic receptor", "human"),
        ("P08912", "CHRM5", "Muscarinic acetylcholine receptor M5", "Muscarinic receptor", "human"),
        # === GPCRs: Opioid ===
        ("P35372", "OPRM1", "Mu-opioid receptor", "Opioid receptor", "human"),
        ("P41145", "OPRK1", "Kappa-opioid receptor", "Opioid receptor", "human"),
        ("P41143", "OPRD1", "Delta-opioid receptor", "Opioid receptor", "human"),
        ("P41146", "OPRL1", "Nociceptin receptor", "Opioid receptor", "human"),
        # === GPCRs: Cannabinoid ===
        ("P21554", "CNR1", "Cannabinoid receptor 1", "Cannabinoid receptor", "human"),
        ("P34972", "CNR2", "Cannabinoid receptor 2", "Cannabinoid receptor", "human"),
        # === GPCRs: Trace amine ===
        ("Q96RJ0", "TAAR1", "Trace amine-associated receptor 1", "TAAR", "human"),
        # === GPCRs: Sigma (non-GPCR but historically grouped) ===
        ("Q99720", "SIGMAR1", "Sigma non-opioid intracellular receptor 1", "Sigma receptor", "human"),
        ("Q5T7W7", "SIGMART", "Sigma non-opioid intracellular receptor 2 (TMEM97)", "Sigma receptor", "human"),
        # === GPCRs: Others ===
        ("P21452", "TACR1", "Substance-P receptor", "Neurokinin receptor", "human"),
        ("P30556", "AGTR1", "Angiotensin II type-1 receptor", "Angiotensin receptor", "human"),
        ("P25021", "HRH2", "Histamine H2 receptor", "Histamine receptor", "human"),
        # === Transporters ===
        ("P31645", "SLC6A4", "Sodium-dependent serotonin transporter", "Transporter", "human"),
        ("P23975", "SLC6A2", "Sodium-dependent noradrenaline transporter", "Transporter", "human"),
        ("Q01959", "SLC6A3", "Sodium-dependent dopamine transporter", "Transporter", "human"),
        ("P48066", "SLC18A2", "Synaptic vesicular amine transporter", "Transporter", "human"),
        # === Ion channels ===
        ("P42264", "SCN5A", "Sodium channel protein type 5 subunit alpha", "Ion channel", "human"),
        ("Q15858", "SCN9A", "Sodium channel protein type 9 subunit alpha", "Ion channel", "human"),
        ("P10415", "CACNA1C", "Voltage-dependent L-type calcium channel subunit alpha-1C", "Ion channel", "human"),
        ("P04785", "GABRA1", "Gamma-aminobutyric acid receptor subunit alpha-1", "Ion channel", "human"),
        ("P47869", "GABRA2", "Gamma-aminobutyric acid receptor subunit alpha-2", "Ion channel", "human"),
        ("P31644", "GABRA5", "Gamma-aminobutyric acid receptor subunit alpha-5", "Ion channel", "human"),
        ("Q16458", "GABRE", "Gamma-aminobutyric acid receptor subunit epsilon", "Ion channel", "human"),
        ("P48169", "GABRA4", "Gamma-aminobutyric acid receptor subunit alpha-4", "Ion channel", "human"),
        ("P14867", "GABRA6", "Gamma-aminobutyric acid receptor subunit alpha-6", "Ion channel", "human"),
        ("P18505", "GABRB1", "Gamma-aminobutyric acid receptor subunit beta-1", "Ion channel", "human"),
        ("P47870", "GABRB2", "Gamma-aminobutyric acid receptor subunit beta-2", "Ion channel", "human"),
        ("Q99928", "GABRG2", "Gamma-aminobutyric acid receptor subunit gamma-2", "Ion channel", "human"),
        ("P14869", "GABRG3", "Gamma-aminobutyric acid receptor subunit gamma-3", "Ion channel", "human"),
        ("P17658", "GABRA3", "Gamma-aminobutyric acid receptor subunit alpha-3", "Ion channel", "human"),
        ("P28335", "P2RX7", "P2X purinoceptor 7", "Ion channel", "human"),
        # === Enzymes ===
        ("P27338", "MAOB", "Monoamine oxidase B", "Enzyme", "human"),
        ("P21397", "MAOA", "Monoamine oxidase A", "Enzyme", "human"),
        # === Receptor subunits ===
        ("P36544", "CHRNA7", "Neuronal acetylcholine receptor subunit alpha-7", "Ion channel", "human"),
        ("Q15825", "CHRNA4", "Neuronal acetylcholine receptor subunit alpha-4", "Ion channel", "human"),
        ("P17787", "CHRNB2", "Neuronal acetylcholine receptor subunit beta-2", "Ion channel", "human"),
        ("P30926", "CHRNB4", "Neuronal acetylcholine receptor subunit beta-4", "Ion channel", "human"),
    ]

    # Track GPCR coupling for pathway-aware validation
    GPCR_COUPLING = {
        "HTR1A": "Gi/o",
        "HTR1B": "Gi/o",
        "HTR1D": "Gi/o",
        "HTR1E": "Gi/o",
        "HTR5A": "Gs",
        "HTR6": "Gs",
        "HTR7": "Gs",
        "HTR2A": "Gq/11",
        "HTR2B": "Gq/11",
        "HTR2C": "Gq/11",
        "HTR4": "Gs",
        "DRD1": "Gs",
        "DRD5": "Gs",
        "DRD2": "Gi/o",
        "DRD3": "Gi/o",
        "DRD4": "Gi/o",
        "ADRA1A": "Gq/11",
        "ADRA1B": "Gq/11",
        "ADRA1D": "Gq/11",
        "ADRA2A": "Gi/o",
        "ADRA2B": "Gi/o",
        "ADRA2C": "Gi/o",
        "ADRB1": "Gs",
        "ADRB2": "Gs",
        "ADRB3": "Gs",
        "CHRM1": "Gq/11",
        "CHRM2": "Gi/o",
        "CHRM3": "Gq/11",
        "CHRM4": "Gi/o",
        "CHRM5": "Gq/11",
        "OPRM1": "Gi/o",
        "OPRK1": "Gi/o",
        "OPRD1": "Gi/o",
        "OPRL1": "Gi/o",
        "CNR1": "Gi/o",
        "CNR2": "Gi/o",
        "TAAR1": "Gs",
    }

    cur = conn.cursor()
    inserted = 0
    for uniprot_id, gene, name, family, species in targets:
        coupling = GPCR_COUPLING.get(gene)
        aliases = {"canonical_pathway": coupling} if coupling else None
        cur.execute(
            """INSERT INTO targets (uniprot_id, gene, name, family, species, aliases)
               VALUES (%s, %s, %s, %s, %s, %s)
               ON CONFLICT (uniprot_id) DO NOTHING""",
            (uniprot_id, gene, name, family, species, psycopg2.extras.Json(aliases) if aliases else None),
        )
        if cur.rowcount > 0:
            inserted += 1
    conn.commit()
    cur.close()
    print(f"  Seeded {inserted} targets")

    return GPCR_COUPLING


def seed_validation_rules(conn, gpcr_coupling):
    """Seed validation rules for common target-metric combinations."""
    rules = [
        # All GPCRs - binding Ki typical range
        *[("GPCR binding", gene, "Ki", 0.001, 50000, 0.001, 10000) for gene in list(gpcr_coupling.keys())[:5]],
        # GPCRs - binding Ki
        ("5-HT receptor", "HTR1A", "Ki", 0.0001, 50000, 0.01, 1000),
        ("5-HT receptor", "HTR2A", "Ki", 0.0001, 50000, 0.01, 1000),
        ("5-HT receptor", "HTR2C", "Ki", 0.0001, 50000, 0.01, 1000),
        ("Dopamine receptor", "DRD1", "Ki", 0.0001, 50000, 0.01, 1000),
        ("Dopamine receptor", "DRD2", "Ki", 0.0001, 50000, 0.01, 1000),
        ("Dopamine receptor", "DRD3", "Ki", 0.0001, 50000, 0.01, 1000),
        ("Opioid receptor", "OPRM1", "Ki", 0.0001, 50000, 0.01, 1000),
        ("Opioid receptor", "OPRK1", "Ki", 0.0001, 50000, 0.01, 1000),
        ("Cannabinoid receptor", "CNR1", "Ki", 0.0001, 50000, 0.01, 1000),
        ("Transporter", "SLC6A4", "Ki", 0.0001, 100000, 0.1, 1000),
        ("Transporter", "SLC6A3", "Ki", 0.0001, 100000, 0.1, 1000),
        ("Transporter", "SLC6A2", "Ki", 0.0001, 100000, 0.1, 1000),
        ("Enzyme", "MAOA", "Ki", 0.0001, 100000, 0.1, 10000),
        ("Enzyme", "MAOB", "Ki", 0.0001, 100000, 0.1, 10000),
        ("Sigma receptor", "SIGMAR1", "Ki", 0.001, 100000, 0.1, 10000),
        # Functional assays (EC50) — typically 1-100x Ki
        ("5-HT receptor", "HTR2A", "EC50", 0.001, 100000, 0.01, 10000),
        ("5-HT receptor", "HTR1A", "EC50", 0.001, 100000, 0.01, 10000),
        ("Dopamine receptor", "DRD2", "EC50", 0.001, 100000, 0.01, 10000),
        # Common IC50 range (can be wider than Ki depending on ATP/etc)
        ("Transporter", "SLC6A4", "IC50", 0.001, 100000, 0.1, 10000),
        ("Transporter", "SLC6A3", "IC50", 0.001, 100000, 0.1, 10000),
    ]

    cur = conn.cursor()
    inserted = 0
    for family, gene, metric, min_nm, max_nm, typ_min, typ_max in rules:
        min_nm = min(min_nm, typ_min)
        max_nm = max(max_nm, typ_max)
        uniprot = None
        # Find uniprot_id from gpcr_coupling
        cur.execute("SELECT uniprot_id FROM targets WHERE gene = %s", (gene,))
        row = cur.fetchone()
        if row:
            uniprot = row[0]
        if not uniprot:
            # Find from our hardcoded list
            for uid, g, _, _, _ in [
                ("P28223", "HTR2A"),
                ("P30939", "HTR1A"),
                ("P28222", "HTR1B"),
                ("P28221", "HTR1D"),
                ("P28566", "HTR1E"),
                ("P50406", "HTR6"),
                ("P34903", "HTR7"),
                ("Q13639", "HTR2C"),
                ("P41595", "HTR2B"),
                ("P46098", "HTR3A"),
                ("P35345", "HTR4"),
                ("P47898", "HTR5A"),
                ("P21728", "DRD1"),
                ("P21918", "DRD5"),
                ("P14416", "DRD2"),
                ("P35462", "DRD3"),
                ("P21917", "DRD4"),
                ("P35372", "OPRM1"),
                ("P41145", "OPRK1"),
                ("P21554", "CNR1"),
                ("P34972", "CNR2"),
                ("Q99720", "SIGMAR1"),
                ("P31645", "SLC6A4"),
                ("Q01959", "SLC6A3"),
                ("P23975", "SLC6A2"),
                ("P27338", "MAOB"),
                ("P21397", "MAOA"),
                ("Q5T7W7", "SIGMART"),
            ]:
                if g == gene:
                    uniprot = uid
                    break

        if uniprot:
            cur.execute(
                """INSERT INTO validation_rules (target_id, metric_type, pathway, min_nm, max_nm, typical_range, source)
                   VALUES (%s, %s, NULL, %s, %s, %s, 'curated')
                   ON CONFLICT (target_id, metric_type, COALESCE(pathway, '')) DO NOTHING""",
                (uniprot, metric, min_nm, max_nm, f"{typ_min}–{typ_max} nM"),
            )
            if cur.rowcount > 0:
                inserted += 1
    conn.commit()
    cur.close()
    print(f"  Seeded {inserted} validation rules")


def seed():
    conn = get_conn()
    print("Seeding MNEME database...")
    gpcr_coupling = seed_targets(conn)
    seed_validation_rules(conn, gpcr_coupling)
    conn.close()
    print("Seed done.")


if __name__ == "__main__":
    seed()
