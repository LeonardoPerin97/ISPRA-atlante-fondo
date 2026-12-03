"""Field order for contributions and for editing existing records."""

import re

CONTRIBUTION_MATRIX_COUNT = 3
CONTRIBUTION_HEADER_ROW = 6
CONTRIBUTION_TABLE = "AtlanteDocumenti"
MAX_DOCUMENT_COLUMNS = 120


def matrix_field_aliases(position):
    return {
        f"matrice_{position}": (f"matrice_{position}", f"matrix_{position}"),
        f"parametri_matrice_{position}": (
            f"parametri_matrice_{position}", f"parameters_matrix_{position}",
        ),
    }


GROUPS = {
    "catalogo": [
        "titolo", "sottotitolo", "tipologia_documento", "autore",
        "anno", "periodo_campionamento", "tipo_fondo", "sintesi",
    ],
    "territorio": [
        "area_regione", "area_provincia", "area_comune", "area_descrizione",
    ],
    "matrici": [
        name for i in range(1, CONTRIBUTION_MATRIX_COUNT + 1)
        for name in matrix_field_aliases(i)
    ],
    "fonti": ["link_documento"],
    "note": ["note"],
}
DOCUMENT_FIELDS = tuple(name for names in GROUPS.values() for name in names)

EXPORT_COLUMNS = {"link_documento": ("link_pdf", "link_pubblicazione", "riferimento_archivio")}
def export_fields(matrix_count=CONTRIBUTION_MATRIX_COUNT):
    matrices = [field for i in range(1, matrix_count + 1) for field in matrix_field_aliases(i)]
    return (
        "id_catalogo",
        *(column for group, fields in GROUPS.items()
          for name in (matrices if group == "matrici" else fields)
          for column in EXPORT_COLUMNS.get(name, (name,))),
        "operazione", "revisione", "rimuovi_matrici",
    )


EXPORT_FIELDS = export_fields()
MAX_MATRIX_COUNT = (MAX_DOCUMENT_COLUMNS - len(export_fields(0))) // 2
MATRIX_FIELDS = {
    field: aliases for i in range(1, MAX_MATRIX_COUNT + 1)
    for field, aliases in matrix_field_aliases(i).items()
}
_MATRIX_POSITION = re.compile(r"(?:matrice|matrix|parametri_matrice|parameters_matrix)_([1-9][0-9]?)$")


def matrix_positions(columns):
    """Keep the standard slots and any numbered extensions used by old or technical files."""
    positions = set(range(1, CONTRIBUTION_MATRIX_COUNT + 1))
    for column in columns:
        match = _MATRIX_POSITION.fullmatch(column)
        if match and (position := int(match[1])) <= MAX_MATRIX_COUNT:
            positions.add(position)
    return sorted(positions)


LEGACY_RELATION_COLUMNS = frozenset({"allegato_di", "approvato_da", "aggiorna", "correlato_a"})
RETIRED_COLUMNS = LEGACY_RELATION_COLUMNS | {
    "ambiti_dichiarati", "scala_territoriale", "mese", "data_mese", "publication_month",
}
