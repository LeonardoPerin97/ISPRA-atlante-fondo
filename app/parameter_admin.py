"""Curator commands for confirming a synonym or registering a new parameter."""
from __future__ import annotations

import argparse
import json
from copy import deepcopy

from sqlalchemy.orm import Session

from .config import settings
from .database import build_engine, init_db, lock_catalogue_write
from .models import ParameterAlias, ParameterDefinition
from .parameter_catalog import Term, alias_key
from .parameter_vocabulary import read_parameter_vocabulary, vocabulary_for_session


def _invalidate(session):
    session.info.pop("atlante_parameter_vocabulary", None)


def add_alias(session, alias, code):
    alias = alias.strip()
    code = code.strip().upper()
    vocab = vocabulary_for_session(session)
    if code not in vocab.terms:
        raise ValueError(f"Codice non registrato: {code}")
    if not alias or len(alias) > 200 or any(ord(c) < 32 for c in alias):
        raise ValueError("Sinonimo non valido")
    previous = vocab.resolve(alias)
    if previous and previous != code:
        raise ValueError(f"«{alias}» è già associato a {previous}")
    if previous is None:
        session.add(ParameterAlias(key=alias_key(alias), alias=alias, code=code))
        session.flush()
        _invalidate(session)


def add_parameter(session, code, label, aliases=()):
    code = code.strip().upper()
    label = label.strip()
    vocab = vocabulary_for_session(session)
    if not label or len(label) > 200 or any(ord(c) < 32 for c in label):
        raise ValueError("Etichetta non valida")
    if code in vocab.terms:
        raise ValueError(f"Codice parametro già registrato: {code}")
    # Run the same checks before any write without mutating the session cache.
    vocab = deepcopy(vocab)
    vocab._add_term(Term(code, label, label))
    for alias in aliases:
        if not alias.strip() or len(alias) > 200 or any(ord(c) < 32 for c in alias):
            raise ValueError("Sinonimo non valido")
        vocab._add_key(alias, code)
    session.add(ParameterDefinition(code=code, label=label))
    session.flush()
    _invalidate(session)
    for alias in aliases:
        add_alias(session, alias, code)


def main():
    parser = argparse.ArgumentParser(description="Gestione del vocabolario dei parametri")
    parser.add_argument("--database-url", default=settings.database_url)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="Elenca le voci e i sinonimi del vocabolario")
    synonym = commands.add_parser("alias", help="Registra un sinonimo verificato")
    synonym.add_argument("termine")
    synonym.add_argument("codice")
    create = commands.add_parser("add", help="Aggiunge un parametro distinto")
    create.add_argument("codice")
    create.add_argument("etichetta")
    create.add_argument("--alias", action="append", default=[])
    args = parser.parse_args()
    if args.command == "list":
        print(json.dumps(read_parameter_vocabulary(args.database_url).options(), ensure_ascii=False, indent=2))
        return
    engine = build_engine(args.database_url)
    try:
        init_db(engine)
        with Session(engine) as session, session.begin():
            lock_catalogue_write(session)
            if args.command == "alias":
                add_alias(session, args.termine, args.codice)
            else:
                add_parameter(session, args.codice, args.etichetta, args.alias)
    except ValueError as exc:
        parser.exit(2, f"{exc}\n")
    finally:
        engine.dispose()
    print(f"Registrato: {args.codice.upper()}")


if __name__ == "__main__":
    main()
