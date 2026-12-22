"""Canonical substance identity resolved against the Journal catalog."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

_PREFIX_ORDER = {"cid": 0, "wd": 1, "dw": 2, "dc": 3, "pwiki": 4, "tripsit": 5}


def normalize_name(name: str | None) -> str:
    """Case-fold and collapse separators for catalog lookups."""
    return " ".join((name or "").lower().replace("-", " ").replace("_", " ").split())


def name_tokens(name: str | None) -> list[str]:
    """Split source name bundles joined with ``::`` into single names."""
    return [part.strip() for part in (name or "").split("::") if part.strip()]


def _rank(substance_id: str) -> tuple[int, str]:
    prefix = substance_id.split(":", 1)[0]
    return (_PREFIX_ORDER.get(prefix, 99), substance_id)


@dataclass(frozen=True)
class CatalogSubstance:
    """One catalog record with its strongest available identifiers."""

    id: str
    name: str
    cid: int | None = None
    inchikey: str | None = None


class SubstanceResolver:
    """Map raw ingest ids, CIDs, InChIKeys and names onto catalog records."""

    def __init__(self, substances: Iterable[CatalogSubstance], aliases: Iterable[tuple[str, str]] = ()):
        self._records = {substance.id: substance for substance in substances}
        self._aliases_by_id: dict[str, set[str]] = {}
        for substance_id, alias in aliases:
            cleaned = (alias or "").strip()
            if cleaned:
                self._aliases_by_id.setdefault(substance_id, set()).add(cleaned)

        parent = {substance_id: substance_id for substance_id in self._records}

        def find(item: str) -> str:
            while parent[item] != item:
                parent[item] = parent[parent[item]]
                item = parent[item]
            return item

        def union(left: str, right: str) -> None:
            root_left, root_right = find(left), find(right)
            if root_left != root_right:
                parent[root_right] = root_left

        by_cid: dict[int, list[str]] = {}
        by_inchikey: dict[str, list[str]] = {}
        by_name: dict[str, list[str]] = {}
        for substance in self._records.values():
            if substance.cid is not None:
                by_cid.setdefault(int(substance.cid), []).append(substance.id)
            if substance.inchikey:
                by_inchikey.setdefault(substance.inchikey.strip().upper(), []).append(substance.id)
            key = normalize_name(substance.name)
            if key:
                by_name.setdefault(key, []).append(substance.id)

        for groups in (by_cid.values(), by_inchikey.values(), by_name.values()):
            for ids in groups:
                for other in ids[1:]:
                    union(ids[0], other)

        members: dict[str, list[str]] = {}
        for substance_id in self._records:
            members.setdefault(find(substance_id), []).append(substance_id)

        self._group_of: dict[str, str] = {}
        self._canonical: dict[str, CatalogSubstance] = {}
        self._canonical_aliases: dict[str, set[str]] = {}
        self._cid_to_id: dict[int, str] = {}
        self._inchikey_to_id: dict[str, str] = {}
        self._name_to_id: dict[str, str] = {}
        self._alias_to_id: dict[str, str] = {}
        self._ambiguous_aliases: set[str] = set()

        for ids in members.values():
            canonical_id = min(ids, key=_rank)
            group_cids = {int(self._records[i].cid) for i in ids if self._records[i].cid is not None}
            group_keys = {self._records[i].inchikey.strip().upper() for i in ids if self._records[i].inchikey}
            group_names = {normalize_name(self._records[i].name) for i in ids if self._records[i].name}
            names = {
                self._records[i].name.strip() for i in ids if self._records[i].name and self._records[i].name.strip()
            }
            for member in ids:
                self._group_of[member] = canonical_id
                names.update(self._aliases_by_id.get(member, set()))
            base = self._records[canonical_id]
            cid = base.cid if base.cid is not None else (min(group_cids) if group_cids else None)
            inchikey = base.inchikey or (min(group_keys) if group_keys else None)
            self._canonical[canonical_id] = CatalogSubstance(
                id=canonical_id,
                name=base.name,
                cid=int(cid) if cid is not None else None,
                inchikey=inchikey,
            )
            self._canonical_aliases[canonical_id] = names
            for value in group_cids:
                self._cid_to_id[value] = canonical_id
            for value in group_keys:
                self._inchikey_to_id[value] = canonical_id
            for value in group_names:
                self._name_to_id[value] = canonical_id

        for substance_id, alias_list in self._aliases_by_id.items():
            canonical_id = self._group_of.get(substance_id)
            if canonical_id is None:
                continue
            for alias in alias_list:
                key = normalize_name(alias)
                if not key:
                    continue
                existing = self._alias_to_id.get(key)
                if existing is not None and existing != canonical_id:
                    self._ambiguous_aliases.add(key)
                else:
                    self._alias_to_id[key] = canonical_id
        for key in self._ambiguous_aliases:
            self._alias_to_id.pop(key, None)

    @classmethod
    def from_scope(cls, scope: dict) -> SubstanceResolver:
        """Rebuild the resolver from a generated catalog scope payload."""
        records = []
        for substance_id, data in (scope.get("catalog_substances") or {}).items():
            cid = data.get("cid")
            records.append(
                CatalogSubstance(
                    id=substance_id,
                    name=data.get("name") or "",
                    cid=int(cid) if cid is not None else None,
                    inchikey=data.get("inchikey"),
                )
            )
        aliases = [
            (substance_id, alias)
            for substance_id, items in (scope.get("catalog_aliases") or {}).items()
            for alias in items
        ]
        return cls(records, aliases)

    @property
    def canonical_ids(self) -> set[str]:
        return set(self._canonical)

    def get(self, substance_id: str) -> CatalogSubstance | None:
        return self._canonical.get(substance_id)

    def aliases_for(self, substance_id: str) -> set[str]:
        return set(self._canonical_aliases.get(substance_id, set()))

    def resolve_id(
        self,
        raw_id: str | None = None,
        name: str | None = None,
        cid: int | None = None,
        inchikey: str | None = None,
    ) -> str | None:
        """Return the canonical catalog id using the strongest identity signal."""
        if raw_id and raw_id in self._group_of:
            return self._group_of[raw_id]
        if cid is not None:
            try:
                resolved = self._cid_to_id.get(int(cid))
            except (TypeError, ValueError):
                resolved = None
            if resolved:
                return resolved
        if inchikey:
            resolved = self._inchikey_to_id.get(inchikey.strip().upper())
            if resolved:
                return resolved
        tokens = name_tokens(name)
        exact = {
            self._name_to_id[normalize_name(token)] for token in tokens if normalize_name(token) in self._name_to_id
        }
        if len(exact) == 1:
            return next(iter(exact))
        if exact:
            return None
        alias_matches = {
            self._alias_to_id[normalize_name(token)] for token in tokens if normalize_name(token) in self._alias_to_id
        }
        if len(alias_matches) == 1:
            return next(iter(alias_matches))
        return None

    def canonical(
        self,
        raw_id: str | None = None,
        name: str | None = None,
        cid: int | None = None,
        inchikey: str | None = None,
    ) -> CatalogSubstance | None:
        resolved = self.resolve_id(raw_id=raw_id, name=name, cid=cid, inchikey=inchikey)
        return self._canonical.get(resolved) if resolved else None
