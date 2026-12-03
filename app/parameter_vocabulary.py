"""Read the approved parameter register from a live or preflight connection."""
from __future__ import annotations

from sqlalchemy import select

from .database import read_only_catalogue
from .models import Parameter, ParameterAlias, ParameterDefinition
from .parameter_catalog import BASE_VOCABULARY, LEGACY_ELEMENT_CODES, ParameterVocabulary


def vocabulary_for_session(session):
    key = "atlante_parameter_vocabulary"
    if key not in session.info:
        definitions = session.execute(select(ParameterDefinition.code, ParameterDefinition.label))
        aliases = session.execute(select(ParameterAlias.alias, ParameterAlias.code)).all()
        historical = set(session.scalars(select(Parameter.code).where(Parameter.code.in_(LEGACY_ELEMENT_CODES))))
        historical.update(code for _, code in aliases if code in LEGACY_ELEMENT_CODES)
        session.info[key] = ParameterVocabulary(definitions, aliases, historical_codes=historical)
    return session.info[key]


def read_parameter_vocabulary(database_url=None, *, session=None):
    if session is not None:
        return vocabulary_for_session(session)
    with read_only_catalogue(database_url) as reference:
        return vocabulary_for_session(reference) if reference is not None else BASE_VOCABULARY
