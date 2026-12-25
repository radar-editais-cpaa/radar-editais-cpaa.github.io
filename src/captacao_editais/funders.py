from __future__ import annotations

import re
from typing import Iterable, List, Tuple

# Ordem importa: o primeiro da lista vira o "financiador principal".
_FUNDER_PATTERNS: List[Tuple[str, str]] = [
    ("EUA (Grants.gov)", r"grants\.gov|\busda\b|\bnsf\b|\bdoc-eda\b|\bdod-coe\b|\bdot-ostp\b|\bhhs-|\bnoaa\b|\busaid\b"),
    ("Horizon Europe / UE", r"horizon|comiss[aã]o europeia|european commission|eu funding|\blife programme\b"),
    ("FAPEAM", r"\bfapeam\b"),
    ("CONFAP / Amazônia+10", r"\bconfap\b|amaz[oô]nia\s*\+\s*10|desafios da amaz[oô]nia"),
    ("FINEP", r"\bfinep\b"),
    ("Fundo Amazônia / BNDES", r"fundo amaz[oô]nia|\bbndes\b"),
    ("CNPq", r"\bcnpq\b"),
    ("CAPES", r"\bcapes\b"),
    ("EMBRAPII", r"\bembrapii\b|\bemprapii\b"),
    ("MMA", r"\bmma\b|minist[eé]rio do meio ambiente|prospera amaz"),
    ("MDA", r"\bmda\b|desenvolvimento agr[aá]rio"),
    ("MAPA", r"\bmapa\b|minist[eé]rio da agricultura"),
    ("MCTI", r"\bmcti\b|minist[eé]rio da ci[eê]ncia"),
    ("PPBio / IDESAM (CAPDA)", r"\bppbio\b|\bidesam\b|chamadas\.idesam"),
    ("PPI 4.0 / CITS (CAPDA)", r"ppi\s*4\.0|\bcits\b"),
    ("PPFRH / FMM (CAPDA)", r"\bppfrh\b|\bpprh\b|matias\s+machline"),
    ("PPEI / Softex Amazônia (CAPDA)", r"\bppei\b|softex\s*amaz"),
    ("SUFRAMA / CAPDA", r"\bsuframa\b|\bcapda\b"),
    ("SUDAM", r"\bsudam\b"),
    ("GIZ / IKI", r"\bgiz\b|\biki\b|international climate initiative"),
    ("BID / IDB", r"\bbid\b|\bidb\b|\biadb\b|banco interamericano"),
    ("GEF", r"\bgef\b|global environment facility"),
    ("FAO", r"\bfao\b"),
    ("Belmont Forum", r"belmont"),
    ("Moore Foundation", r"\bmoore\b"),
    ("Serrapilheira", r"serrapilheira"),
    ("SEBRAE", r"\bsebrae\b"),
]

_COMPILED = [(name, re.compile(pat, re.IGNORECASE)) for name, pat in _FUNDER_PATTERNS]


def detect_funders(agency: str, title: str = "", extra: Iterable[str] = ()) -> List[str]:
    """Retorna a lista de financiadores normalizados (para filtros por agência)."""
    blob = " ".join([agency or "", title or ""] + [x for x in extra if x])
    found: List[str] = []
    for name, rx in _COMPILED:
        if rx.search(blob) and name not in found:
            found.append(name)
    if not found:
        clean = re.sub(r"\s*\(.*?\)\s*", " ", agency or "").strip()
        if not clean or "atlas" in clean.lower():
            found.append("Outros")
        else:
            found.append(clean[:40])
    return found


def primary_funder(agency: str, title: str = "", hint: str = "") -> str:
    if hint:
        hinted = detect_funders(hint)
        if hinted and hinted[0] != "Outros":
            return hinted[0]
    return detect_funders(agency, title)[0]
