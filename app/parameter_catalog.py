"""Controlled vocabulary for chemical parameter labels.

The database keeps a canonical, case-insensitive ``code`` for searching and a
separate ``name`` for presentation. Element symbols and chemical formulas
cannot be safely formatted with a generic ``capitalize()`` call, so the
display convention is defined explicitly here.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, replace
from difflib import SequenceMatcher

# Symbols from earlier releases. The complete mapping supplies the original
# labels when an excluded element already has a record or an approved alias.
ELEMENT_SYMBOLS = (
    "H",
    "He",
    "Li",
    "Be",
    "B",
    "C",
    "N",
    "O",
    "F",
    "Ne",
    "Na",
    "Mg",
    "Al",
    "Si",
    "P",
    "S",
    "Cl",
    "Ar",
    "K",
    "Ca",
    "Sc",
    "Ti",
    "V",
    "Cr",
    "Mn",
    "Fe",
    "Co",
    "Ni",
    "Cu",
    "Zn",
    "Ga",
    "Ge",
    "As",
    "Se",
    "Br",
    "Kr",
    "Rb",
    "Sr",
    "Y",
    "Zr",
    "Nb",
    "Mo",
    "Tc",
    "Ru",
    "Rh",
    "Pd",
    "Ag",
    "Cd",
    "In",
    "Sn",
    "Sb",
    "Te",
    "I",
    "Xe",
    "Cs",
    "Ba",
    "La",
    "Ce",
    "Pr",
    "Nd",
    "Pm",
    "Sm",
    "Eu",
    "Gd",
    "Tb",
    "Dy",
    "Ho",
    "Er",
    "Tm",
    "Yb",
    "Lu",
    "Hf",
    "Ta",
    "W",
    "Re",
    "Os",
    "Ir",
    "Pt",
    "Au",
    "Hg",
    "Tl",
    "Pb",
    "Bi",
    "Po",
    "At",
    "Rn",
    "Fr",
    "Ra",
    "Ac",
    "Th",
    "Pa",
    "U",
    "Np",
    "Pu",
    "Am",
    "Cm",
    "Bk",
    "Cf",
    "Es",
    "Fm",
    "Md",
    "No",
    "Lr",
    "Rf",
    "Db",
    "Sg",
    "Bh",
    "Hs",
    "Mt",
    "Ds",
    "Rg",
    "Cn",
    "Nh",
    "Fl",
    "Mc",
    "Lv",
    "Ts",
    "Og",
)

# Descriptive names for the initial contributors, demo and legacy workbook.
ELEMENT_NAMES = dict(zip(
    "AL AS B BA BE CA CD CL CO CR CU F FE HG K MG MN MO NA NI PB SB SE SI SN TL U V ZN".split(),
    ("Alluminio", "Arsenico", "Boro", "Bario", "Berillio", "Calcio", "Cadmio",
     "Cloro", "Cobalto", "Cromo", "Rame", "Fluoro", "Ferro", "Mercurio",
     "Potassio", "Magnesio", "Manganese", "Molibdeno", "Sodio", "Nichel",
     "Piombo", "Antimonio", "Selenio", "Silicio", "Stagno", "Tallio",
     "Uranio", "Vanadio", "Zinco"),
    strict=True,
))

# Full names for the remaining element symbols.
OTHER_ELEMENT_NAMES = {
    "H": "Idrogeno", "HE": "Elio", "LI": "Litio", "C": "Carbonio", "N": "Azoto",
    "O": "Ossigeno", "NE": "Neon", "P": "Fosforo", "S": "Zolfo", "AR": "Argon",
    "SC": "Scandio", "TI": "Titanio",
    "GA": "Gallio", "GE": "Germanio", "BR": "Bromo", "KR": "Kripton", "RB": "Rubidio",
    "SR": "Stronzio", "Y": "Ittrio", "ZR": "Zirconio", "NB": "Niobio", "TC": "Tecnezio",
    "RU": "Rutenio", "RH": "Rodio", "PD": "Palladio", "AG": "Argento", "IN": "Indio",
    "TE": "Tellurio", "I": "Iodio", "XE": "Xeno", "CS": "Cesio", "LA": "Lantanio",
    "CE": "Cerio", "PR": "Praseodimio", "ND": "Neodimio", "PM": "Promezio", "SM": "Samario",
    "EU": "Europio", "GD": "Gadolinio", "TB": "Terbio", "DY": "Disprosio", "HO": "Olmio",
    "ER": "Erbio", "TM": "Tulio", "YB": "Itterbio", "LU": "Lutezio", "HF": "Afnio",
    "TA": "Tantalio", "W": "Tungsteno", "RE": "Renio", "OS": "Osmio", "IR": "Iridio",
    "PT": "Platino", "AU": "Oro", "BI": "Bismuto", "PO": "Polonio", "AT": "Astato",
    "RN": "Radon", "FR": "Francio", "RA": "Radio", "AC": "Attinio", "TH": "Torio",
    "PA": "Protoattinio", "NP": "Nettunio", "PU": "Plutonio", "AM": "Americio", "CM": "Curio",
    "BK": "Berkelio", "CF": "Californio", "ES": "Einsteinio", "FM": "Fermio", "MD": "Mendelevio",
    "NO": "Nobelio", "LR": "Laurenzio", "RF": "Rutherfordio", "DB": "Dubnio", "SG": "Seaborgio",
    "BH": "Bohrio", "HS": "Hassio", "MT": "Meitnerio", "DS": "Darmstadtio", "RG": "Roentgenio",
    "CN": "Copernicio", "NH": "Nihonio", "FL": "Flerovio", "MC": "Moscovio", "LV": "Livermorio",
    "TS": "Tennesso", "OG": "Oganesson",
}
# (code, compact display, descriptive label, approved aliases).
SPECIAL = (
    ("CR_TOT", "Cr totale", "Cromo totale", ("CRTOT", "Cr tot", "CR TOT.", "Cr (totale)", "Cr-tot")),
    ("CR_VI", "Cr(VI)", "Cromo esavalente (Cr(VI))", ("CR VI", "Cromo VI", "Cromo esavalente", "Cr-VI")),
    ("CR_III", "Cr(III)", "Cromo trivalente (Cr(III))", ("CR III", "Cromo III", "Cromo trivalente")),
    ("CLORURI", "Cloruri", "Cloruri (Cl⁻)", ("Cloruro", "Cl⁻")),
    ("FLUORURI", "Fluoruri", "Fluoruri (F⁻)", ("Fluoruro", "F⁻")),
    ("SO4", "SO₄", "Solfati (SO₄²⁻)", ("Solfati", "SO₄²⁻")),
    ("NO3", "NO₃", "Nitrati (NO₃⁻)", ("Nitrati", "NO₃⁻")),
    ("NH4", "NH₄", "Ammonio (NH₄⁺)", ("Ammonio", "NH₄⁺")),
    ("PO4", "PO₄", "Fosfato (PO₄³⁻)", ("PO₄³⁻",)),
    ("HCO3", "HCO₃", "Bicarbonati (HCO₃⁻)", ("Bicarbonati", "HCO₃⁻")),
    ("CACO3", "CaCO₃", "Carbonato di calcio (CaCO₃)", ("Carbonato di calcio",)),
    ("SOLVENTI_CLORURATI", "Solventi clorurati", "Solventi clorurati", ()),
    ("IDROCARBURI_C_LE_12", "Idrocarburi C ≤ 12", "Idrocarburi C ≤ 12", ("Idrocarburi C≤12", "IDROCARBURI_C<=12")),
    ("IDROCARBURI_C_GT_12", "Idrocarburi C > 12", "Idrocarburi C > 12", ("Idrocarburi C>12", "IDROCARBURI_C>12")),
    ("IDROCARBURI_TOT", "Idrocarburi totali", "Idrocarburi totali", ()),
    ("BTEX", "BTEX", "BTEX", ()),
    ("PFAS", "PFAS", "PFAS", ()),
    ("PCB", "PCB", "PCB", ()),
)

CODE_PATTERN = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*")


def alias_key(value: str) -> str:
    """Ignore case and spacing; keep analytical qualifiers and operators."""
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


@dataclass(frozen=True)
class Term:
    code: str
    label: str
    display: str
    aliases: tuple[str, ...] = ()


# Default element register, based on the published FOREGS, GEMAS and regional
# atlases described in docs/Guida_al_database_e_ai_vocabolari.md.
GEOCHEMICAL_ELEMENT_CODES = frozenset("""
    AG AL AS AU B BA BE BI BR C CA CD CE CL CO CR CS CU DY ER EU F FE GA GD
    GE HF HG HO I IN K LA LI LU MG MN MO NA NB ND NI P PB PR RB S SB SC SE
    SI SM SN SR TA TB TE TH TI TL TM U V W Y YB ZN ZR
""".split())


def _element(symbol):
    code = symbol.upper()
    name = ELEMENT_NAMES.get(code)
    label = f"{name} ({symbol})" if name else symbol
    if code in {"CL", "CR", "F"}:
        label += " · forma non specificata"
    return Term(code, label, symbol, (name,) if name else ())


ELEMENT_TERMS = {symbol.upper(): _element(symbol) for symbol in ELEMENT_SYMBOLS}
LEGACY_ELEMENT_CODES = ELEMENT_TERMS.keys() - GEOCHEMICAL_ELEMENT_CODES
BUILTINS = tuple(term for code, term in ELEMENT_TERMS.items() if code in GEOCHEMICAL_ELEMENT_CODES) + tuple(
    Term(code, label, display, aliases) for code, display, label, aliases in SPECIAL
)
INITIAL_CODES = frozenset(ELEMENT_NAMES) | {entry[0] for entry in SPECIAL}


# Load these spellings after the existing register to preserve any aliases
# already assigned by an administrator in a previous version.
EXTENDED_NAMES = {
    **{term.code: (f"{OTHER_ELEMENT_NAMES[term.code]} ({term.display})", (OTHER_ELEMENT_NAMES[term.code],))
       for term in ELEMENT_TERMS.values() if term.code in OTHER_ELEMENT_NAMES},
    "PO4": ("Fosfato (PO₄³⁻)", ("Fosfato",)),
    "IDROCARBURI_C_LE_12": ("Idrocarburi leggeri (C ≤ 12)", ("Idrocarburi leggeri",)),
    "IDROCARBURI_C_GT_12": ("Idrocarburi pesanti (C > 12)", ("Idrocarburi pesanti",)),
    # A slash lets users paste the full BTEX label into Excel, where commas
    # separate parameters.
    "BTEX": ("Benzene / toluene / etilbenzene / xileni (BTEX)",
             ("Benzene / toluene / etilbenzene / xileni",)),
    "PFAS": ("Sostanze per- e polifluoroalchiliche (PFAS)",
             ("Sostanze per- e polifluoroalchiliche", "Sostanze perfluoroalchiliche e polifluoroalchiliche")),
    "PCB": ("Policlorobifenili (PCB)", ("Policlorobifenili",)),
}

class ParameterVocabulary:
    def __init__(self, definitions=(), aliases=(), *, historical_codes=()):
        definitions = tuple(definitions)
        defined_codes = {code for code, _ in definitions}
        legacy = (LEGACY_ELEMENT_CODES & set(historical_codes)) - defined_codes
        self.terms = {}
        self.keys = {}
        self.spellings = {}
        for term in BUILTINS:
            self._add_term(term)
        for code in sorted(legacy):
            self._add_term(ELEMENT_TERMS[code])
        for code, label in definitions:
            self._add_term(Term(code, label, label))
        for alias, code in aliases:
            self._add_key(alias, code)
        for code, (label, alternate_names) in EXTENDED_NAMES.items():
            if code not in self.terms or code in defined_codes:
                continue
            while self.resolve(label) not in (None, code):
                label = f"{label} [{code}]"
            self.terms[code] = replace(self.terms[code], label=label)
            self._add_key(label, code)
            for name in alternate_names:
                if self.resolve(name) in (None, code):
                    self._add_key(name, code)

    def _add_term(self, term):
        if not CODE_PATTERN.fullmatch(term.code) or len(term.code) > 80:
            raise ValueError(f"Codice parametro non valido: {term.code}")
        if term.code in self.terms:
            raise ValueError(f"Codice parametro già registrato: {term.code}")
        self.terms[term.code] = term
        for value in (term.code, term.label, term.display, *term.aliases):
            self._add_key(value, term.code)

    def _add_key(self, value, code):
        key = alias_key(value)
        if not key or code not in self.terms:
            raise ValueError(f"Sinonimo o codice non valido: {value} → {code}")
        previous = self.keys.get(key)
        if previous and previous != code:
            raise ValueError(f"«{value}» è già associato a {previous}")
        self.keys[key] = code
        self.spellings.setdefault(code, {}).setdefault(key, value)

    def resolve(self, value):
        return self.keys.get(alias_key(value))

    def separated_codes(self, value):
        """A proposal only when each explicitly separated term is registered."""
        parts = re.split(r"\s+e\s+|\n+", value, flags=re.I)
        if len(parts) < 2:
            return ()
        codes = tuple(self.resolve(part.strip()) for part in parts)
        return codes if all(codes) and len(set(codes)) == len(codes) else ()

    def suggestions(self, value, limit=3):
        token = alias_key(value)
        best = {}
        for spelling, code in self.keys.items():
            # Suggestions only: never apply a similarity match to the catalogue.
            score = SequenceMatcher(None, token, spelling, autojunk=False).ratio()
            if score >= 0.62:
                best[code] = max(best.get(code, 0), score)
        return [{"code": code, "label": self.terms[code].label}
                for code in sorted(best, key=lambda code: (-best[code], code))[:limit]]

    def options(self, *, initial=False):
        return [
            {"code": code, "label": term.label,
             "aliases": [value for key, value in self.spellings[code].items()
                         if key not in {alias_key(code), alias_key(term.label)}]}
            for code, term in sorted(self.terms.items())
            if not initial or code in INITIAL_CODES or code not in BUILTIN_CODES
        ]


BUILTIN_CODES = frozenset(term.code for term in BUILTINS) | LEGACY_ELEMENT_CODES
BASE_VOCABULARY = ParameterVocabulary()
PARAMETER_LABELS = {**{code: term.display for code, term in ELEMENT_TERMS.items()},
                    **{term.code: term.display for term in BUILTINS}}
PARAMETER_FILTER_LABELS = {
    **{code: term.label for code, term in BASE_VOCABULARY.terms.items()},
    "CR_TOT": "Cromo totale (Cr totale)",
}


def display_parameter_label(code: str) -> str:
    canonical = BASE_VOCABULARY.resolve(code)
    return PARAMETER_LABELS.get(canonical or code.strip().upper(), code.strip().upper())


def parameter_filter_label(code: str, name: str | None) -> str:
    if code in PARAMETER_FILTER_LABELS:
        return PARAMETER_FILTER_LABELS[code]
    label = name or code
    if label.casefold() == code.casefold() or f"({code})".casefold() in label.casefold():
        return label
    return f"{label} ({code})"
