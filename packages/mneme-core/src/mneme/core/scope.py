"""Target scope: MNEME holds the neuropharmacology space, not every drug-protein pair."""

from __future__ import annotations

import re

# Protein families this database is about.
NEURO_RE = re.compile(
    r"5-?\s?hydroxytryptamine|serotonin|5-?ht"
    r"|dopamine|d[1-5]\s?receptor"
    r"|adrener|adrenoceptor|alpha-?[12]|beta-?[123]"
    r"|histamine|muscarinic|nicotinic|acetylcholine"
    r"|opioid|nociceptin|delta opioid|kappa opioid|mu opioid"
    r"|cannabinoid|cb[12]"
    r"|gaba|glutamate|nmda|ampa|kainate|mglu"
    r"|sigma|trace amine|taar|imidazoline"
    r"|monoamine|transporter|sert|dat|net|vmat"
    r"|orexin|melatonin|adenosine|oxytocin|vasopressin"
    r"|neurotensin|cholecystokinin|bombesin|bradykinin"
    r"|n\-methyl|glycine receptor|p2x|trp\s?channel|calcium channel|sodium channel",
    re.IGNORECASE,
)


def is_neuro(name: str | None) -> bool:
    """True when a target name belongs to a family this database tracks."""
    return bool(name and NEURO_RE.search(name))
