from __future__ import annotations

import sqlite3
import unicodedata
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import CheckConstraint, Connection, Engine, MetaData, Table, case, cast, create_engine, event, func, inspect, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateTable

from .config import settings
from .document_catalog import KIND_CHECK_NAME, KIND_CHECK_SQL, LEGACY_UNCLASSIFIED
from .models import (Account, Area, AreaAlias, AreaRelation, Base, Contribution, ContributionEvent,
                     Document, DocumentIdCounter, DocumentVisibilityEvent, ImportBatch, ImportValidationGeneration, LoginSession)
from .territory_reference import load_reference, name_key


def catalogue_busy(exc):
    """Recognize lock conflicts without displaying driver diagnostics in a web page."""
    driver = getattr(exc, "orig", exc)
    code = getattr(driver, "sqlite_errorcode", None)
    if code is not None:
        return (code & 255) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
    return getattr(driver, "sqlstate", None) == "55P03"


def search_text(value):
    """Fold case and accents while leaving punctuation intact for LIKE."""
    normalized = unicodedata.normalize("NFD", (value or "").casefold())
    return "".join(char for char in normalized if unicodedata.category(char) != "Mn")


def _enable_sqlite_foreign_keys(dbapi_connection) -> None:
    """Enable enforcement without committing any caller-owned transaction."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys")
        enabled = cursor.fetchone()
        if enabled is not None and enabled[0] == 1:
            return
        if dbapi_connection.in_transaction:
            raise RuntimeError(
                "Vincoli SQLite disattivati in una transazione già aperta: "
                "annullare la transazione e riaprire la connessione."
            )
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA foreign_keys")
        enabled = cursor.fetchone()
        if enabled is None or enabled[0] != 1:
            raise RuntimeError("Impossibile abilitare i vincoli SQLite.")
    finally:
        cursor.close()


def _sqlite_connect(dbapi_connection, _connection_record) -> None:
    # Python 3.12's autocommit=False opens a transaction immediately. A new
    # connection has no caller-owned work, so configure it before restoring
    # that transaction mode. Checkout never commits an existing transaction.
    previous = getattr(dbapi_connection, "autocommit", None)
    if previous is not None:
        dbapi_connection.autocommit = True
    try:
        _enable_sqlite_foreign_keys(dbapi_connection)
    finally:
        if previous is not None:
            dbapi_connection.autocommit = previous


def _sqlite_checkout(dbapi_connection, record, _connection_proxy) -> None:
    _enable_sqlite_foreign_keys(dbapi_connection)
    if not record.info.get("atlante_search_text"):
        dbapi_connection.create_function("atlante_search_text", 1, search_text, deterministic=True)
        record.info["atlante_search_text"] = True


def enable_sqlite_constraints(db_engine: Engine) -> None:
    """Protect new and pooled connections, including externally built engines."""
    if db_engine.dialect.name != "sqlite":
        return
    for name, listener in (
        ("connect", _sqlite_connect),
        ("checkout", _sqlite_checkout),
    ):
        if not event.contains(db_engine, name, listener):
            event.listen(db_engine, name, listener)


def check_sqlite_foreign_keys(connection: Connection) -> None:
    """Check that stored references point to existing rows."""
    if connection.dialect.name != "sqlite":
        return
    violations = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchmany(6)
    if violations:
        raise ValueError(
            "Riferimenti incoerenti nel database SQLite "
            "(tabella, riga, tabella referenziata, vincolo): "
            f"{[tuple(row) for row in violations[:5]]}. "
            "Correggere i riferimenti prima di avviare o importare."
        )


def build_engine(database_url: str | None = None) -> Engine:
    """Create a SQLAlchemy engine for SQLite or PostgreSQL."""

    url = database_url or settings.database_url
    connect_args = {}

    if make_url(url).get_backend_name() == "sqlite":
        connect_args = {"check_same_thread": False}

    selected = create_engine(url, connect_args=connect_args, future=True)
    enable_sqlite_constraints(selected)
    return selected


engine = build_engine()

# Previous catalogues can be opened in place. Their old columns are outside the model.
FORMER_COLUMNS = {
    "documents": {"publication_month", "territorial_scale"},
    "document_areas": {"scope_role"},
}


ACCOUNT_TABLES = (Account, LoginSession, Contribution, ContributionEvent)


def _catalogue_exists(connection: Connection, *, upgrading=False) -> bool:
    schema = inspect(connection)
    tables = set(schema.get_table_names())
    expected = set(Base.metadata.tables)
    generation = ImportValidationGeneration.__tablename__
    if generation not in tables:
        expected.remove(generation)
    counter_name = DocumentIdCounter.__tablename__
    if not tables or (connection.dialect.name != "sqlite" and not tables & expected):
        return False
    visibility = DocumentVisibilityEvent.__tablename__
    if visibility not in tables:
        expected.remove(visibility)
    # A pre-account catalogue has none of the editorial tables. Validate its
    # original schema in full before creating the four new tables in init_db.
    editorial = {model.__tablename__ for model in ACCOUNT_TABLES}
    if not (tables & editorial):
        expected -= editorial
    empty_legacy_candidate = expected - tables == {counter_name}
    if empty_legacy_candidate:
        expected.remove(counter_name)
    if expected <= tables and (connection.dialect.name != "sqlite" or tables == expected):
        columns = schema.get_multi_columns(filter_names=sorted(expected))
        for name in expected:
            table = Base.metadata.tables[name]
            actual = {column["name"] for column in columns[None, name]}
            required = set(table.columns.keys())
            expected_columns = required | FORMER_COLUMNS.get(name, set())
            if upgrading and name == Contribution.__tablename__:
                required.difference_update({"draft_note", "decision_drafts"})
            if not required <= actual <= expected_columns:
                break
        else:
            if not empty_legacy_candidate or (
                connection.scalar(select(Document.id).limit(1)) is None
                and connection.scalar(select(ImportBatch.sha256).limit(1)) is None
            ):
                return True
    raise ValueError(
        "Schema del catalogo incompatibile. Imposta DATABASE_URL su un nuovo catalogo."
    )


def _document_kind_requires_upgrade(connection: Connection) -> bool:
    schema = inspect(connection)
    kind = next(column for column in schema.get_columns("documents") if column["name"] == "document_kind")
    return (
        not kind["nullable"] or kind["default"] is not None
        or any(LEGACY_UNCLASSIFIED in check["sqltext"]
               for check in schema.get_check_constraints("documents") if check["name"] == KIND_CHECK_NAME)
    )


def _rebuild_sqlite_documents(connection: Connection) -> None:
    current = Table("documents", MetaData(), autoload_with=connection)
    updated = current.to_metadata(MetaData(), name="documents_kind_update")
    updated.c.document_kind.nullable = True
    updated.c.document_kind.server_default = None
    for constraint in tuple(updated.constraints):
        if constraint.name == KIND_CHECK_NAME:
            updated.constraints.remove(constraint)
    updated.append_constraint(CheckConstraint(KIND_CHECK_SQL, name=KIND_CHECK_NAME))
    definitions = connection.exec_driver_sql(
        "SELECT sql FROM sqlite_master WHERE tbl_name = 'documents' "
        "AND type IN ('index', 'trigger') AND sql IS NOT NULL ORDER BY type, name"
    ).scalars().all()
    connection.execute(CreateTable(updated))
    values = [
        func.nullif(column, LEGACY_UNCLASSIFIED) if column.name == "document_kind" else column
        for column in current.columns
    ]
    connection.execute(updated.insert().from_select(current.columns.keys(), select(*values)))
    connection.exec_driver_sql("DROP TABLE documents")
    connection.exec_driver_sql("ALTER TABLE documents_kind_update RENAME TO documents")
    for definition in definitions:
        connection.exec_driver_sql(definition)
    counter = ImportValidationGeneration.__table__
    connection.execute(counter.update().values(generation=counter.c.generation + 1))


def _upgrade_sqlite_document_kind(engine: Engine) -> None:
    with engine.connect() as connection:
        storage = connection.connection.driver_connection
        autocommit = getattr(storage, "autocommit", None)
        if autocommit is not None:
            storage.autocommit = True
        rename_mode = storage.execute("PRAGMA legacy_alter_table").fetchone()[0]
        try:
            # Disable cascades before rebuilding the parent table within one transaction.
            storage.execute("PRAGMA foreign_keys=OFF")
            if storage.execute("PRAGMA foreign_keys").fetchone()[0]:
                raise RuntimeError("Impossibile sospendere i vincoli per aggiornare il catalogo SQLite.")
            storage.execute("PRAGMA legacy_alter_table=ON")
            storage.execute("BEGIN IMMEDIATE")
            if _document_kind_requires_upgrade(connection):
                _rebuild_sqlite_documents(connection)
            check_sqlite_foreign_keys(connection)
            storage.execute("COMMIT")
        finally:
            if storage.in_transaction:
                storage.execute("ROLLBACK")
            storage.execute(f"PRAGMA legacy_alter_table={rename_mode}")
            _enable_sqlite_foreign_keys(storage)
            if autocommit is not None:
                storage.autocommit = autocommit


def _upgrade_postgresql_document_kind(connection: Connection) -> None:
    connection.exec_driver_sql(
        "ALTER TABLE documents ALTER COLUMN document_kind DROP NOT NULL, "
        "ALTER COLUMN document_kind DROP DEFAULT"
    )
    documents = Document.__table__
    connection.execute(
        documents.update().where(documents.c.document_kind == LEGACY_UNCLASSIFIED).values(document_kind=None)
    )
    connection.exec_driver_sql(
        f"ALTER TABLE documents DROP CONSTRAINT IF EXISTS {KIND_CHECK_NAME}, "
        f"ADD CONSTRAINT {KIND_CHECK_NAME} CHECK ({KIND_CHECK_SQL})"
    )


def _install_validation_generation(connection):
    """Invalidate cached Excel previews for catalogue and vocabulary writes, including CLI writes."""
    counter = ImportValidationGeneration.__table__
    counter.create(connection, checkfirst=True)
    if connection.scalar(select(counter.c.generation)) is None:
        connection.execute(counter.insert().values(id=1, generation=0))

    # Editorial saves and logins do not change a workbook's validation dependencies.
    dependencies = (
        "areas", "area_aliases", "area_relations", "matrices", "parameters",
        "parameter_definitions", "parameter_aliases", "documents", "document_areas",
        "document_links", "document_matrices", "document_parameters", "document_redirects",
        "document_visibility_events", "import_batches", "document_origins",
    )
    for name in dependencies:
        for operation in ("INSERT", "UPDATE", "DELETE"):
            connection.exec_driver_sql(f"""
                CREATE TRIGGER IF NOT EXISTS validation_{name}_{operation.lower()}
                AFTER {operation} ON {name}
                BEGIN
                    UPDATE {counter.name} SET generation = generation + 1 WHERE id = 1;
                END
            """)


def validation_generation(session):
    if session.get_bind().dialect.name == "sqlite":
        return session.scalar(select(ImportValidationGeneration.generation))


EDITORIAL_CONTINUATIONS = ("checked", "clarified")


def discard_review_bases(connection, contribution_id=None):
    """Remove temporary merge inputs while preserving the rest of each audit event."""
    events = ContributionEvent.__table__
    has_base = events.c.snapshot["base"]["revision"].as_string().is_not(None)
    statement = events.update().where(has_base)
    if contribution_id is None:
        newer = events.alias("newer")
        boundary = select(newer.c.id).where(
            newer.c.contribution_id == events.c.contribution_id,
            newer.c.id > events.c.id,
            newer.c.action.not_in(EDITORIAL_CONTINUATIONS),
        ).exists()
        statement = statement.where(boundary)
    else:
        statement = statement.where(events.c.contribution_id == contribution_id)
    if connection.dialect.name == "postgresql":
        cleared = cast(cast(events.c.snapshot, JSONB).op("-")("base"), events.c.snapshot.type)
    else:
        cleared = func.json_remove(events.c.snapshot, "$.base")
    connection.execute(statement.values(snapshot=cleared))


def _repair_savogna_name(connection):
    areas = Area.__table__
    correct_name = "Savogna d'Isonzo-Sovodnje ob Soči"
    old_name = "Savogna d'Isonzo-Sovodnje ob So?i"
    area_id = connection.scalar(select(areas.c.id).where(
        areas.c.area_type == "comune", areas.c.code == "031022", areas.c.name == old_name,
    ))
    if area_id is None:
        return
    connection.execute(areas.update().where(areas.c.id == area_id).values(
        name=correct_name, slug=name_key(correct_name),
    ))
    # Resolve the spelling used by previously distributed Excel templates.
    aliases = AreaAlias.__table__
    old_alias = name_key(old_name)
    if connection.scalar(select(aliases.c.id).where(
        aliases.c.area_id == area_id, aliases.c.area_type == "comune", aliases.c.alias == old_alias,
    )) is None:
        connection.execute(aliases.insert().values(area_id=area_id, area_type="comune", alias=old_alias))


def init_db(db_engine=None) -> None:
    """Create the catalogue on first use and open compatible existing catalogues."""
    selected = db_engine or engine
    enable_sqlite_constraints(selected)
    database = selected.url.database
    if selected.dialect.name == "sqlite" and database and database != ":memory:":
        Path(database).parent.mkdir(parents=True, exist_ok=True)
    upgrade_sqlite = False
    counter = DocumentIdCounter.__table__
    with selected.begin() as connection:
        if connection.dialect.name == "sqlite":
            if not connection.connection.driver_connection.in_transaction:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
        elif connection.dialect.name == "postgresql":
            connection.exec_driver_sql("SELECT pg_advisory_xact_lock(hashtext('atlante_fondo_init'))")
        counter_exists = inspect(connection).has_table(counter.name)
        if not _catalogue_exists(connection, upgrading=True):
            reference = load_reference()
            Base.metadata.create_all(connection, checkfirst=False)
            for table, rows in (
                (Area.__table__, reference.areas),
                (AreaAlias.__table__, reference.aliases),
                (AreaRelation.__table__, reference.relations),
            ):
                if rows:
                    connection.execute(table.insert(), rows)
            if connection.dialect.name == "postgresql":
                connection.exec_driver_sql(
                    "SELECT setval(pg_get_serial_sequence('areas', 'id'), (SELECT MAX(id) FROM areas))"
                )
        elif _document_kind_requires_upgrade(connection):
            if connection.dialect.name == "sqlite":
                upgrade_sqlite = True
            elif connection.dialect.name == "postgresql":
                _upgrade_postgresql_document_kind(connection)
        if not counter_exists:
            counter.create(connection, checkfirst=True)
            connection.execute(counter.insert().values(id=1, last_number=0))
        for model in (*ACCOUNT_TABLES, DocumentVisibilityEvent):
            model.__table__.create(connection, checkfirst=True)
        columns = {column["name"] for column in inspect(connection).get_columns("contributions")}
        if "decision_drafts" not in columns:
            connection.exec_driver_sql("ALTER TABLE contributions ADD COLUMN decision_drafts JSON")
        if "draft_note" not in columns:
            connection.exec_driver_sql("ALTER TABLE contributions ADD COLUMN draft_note TEXT DEFAULT '' NOT NULL")
            last_note = select(case((ContributionEvent.action == "checked", ContributionEvent.note), else_="")).where(
                ContributionEvent.contribution_id == Contribution.id
            ).order_by(ContributionEvent.id.desc()).limit(1).scalar_subquery()
            connection.execute(Contribution.__table__.update().where(
                Contribution.state.in_(("draft", "returned", "pending"))
            ).values(draft_note=func.coalesce(last_note, "")))
            totals = ContributionEvent.snapshot["rapporto"]["import"]
            unchanged = select(ContributionEvent.contribution_id).where(
                ContributionEvent.action == "published", totals["committed"].as_integer() == 0,
                func.coalesce(totals["reconciled"].as_integer(), 0) == 0,
            )
            connection.execute(Contribution.__table__.update().where(
                Contribution.state == "published", Contribution.id.in_(unchanged)
            ).values(state="unchanged"))
        if connection.dialect.name == "sqlite":
            _install_validation_generation(connection)
        _repair_savogna_name(connection)
        discard_review_bases(connection)
        check_sqlite_foreign_keys(connection)
    if upgrade_sqlite:
        _upgrade_sqlite_document_kind(selected)


def lock_catalogue_write(session: Session) -> None:
    """Serialize catalogue imports and merges before checking a reviewed snapshot."""
    connection = session.connection()
    if connection.dialect.name == "sqlite":
        if not connection.connection.driver_connection.in_transaction:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
    elif connection.dialect.name == "postgresql":
        connection.exec_driver_sql("LOCK TABLE documents IN SHARE ROW EXCLUSIVE MODE")
    else:
        raise ValueError("Scrittura del catalogo supportata su SQLite e PostgreSQL")


def allocate_document_id(session: Session) -> str:
    """Advance the progress counter in the transaction that saves the document."""
    counter = DocumentIdCounter.__table__
    session.execute(
        counter.update().where(counter.c.id == 1).values(last_number=counter.c.last_number + 1)
    )
    number = session.execute(select(counter.c.last_number).where(counter.c.id == 1)).scalar_one()
    return f"AF-{number:05d}"


@contextmanager
def read_only_catalogue(database_url=None, *, engine=None):
    """Read a consistent snapshot without creating a catalogue."""
    selected = engine
    if selected is None:
        if not database_url:
            yield None
            return
        url = make_url(database_url)
        if url.get_backend_name() == "sqlite":
            if not url.database or url.database == ":memory:":
                yield None
                return
            file = Path(url.database).resolve()
            if not file.is_file():
                yield None
                return
            selected = create_engine(
                "sqlite://", creator=lambda: sqlite3.connect(file.as_uri() + "?mode=ro", uri=True)
            )
        else:
            selected = create_engine(url)
    try:
        with Session(selected) as session:
            connection = session.connection()
            if connection.dialect.name == "sqlite":
                if not connection.connection.driver_connection.in_transaction:
                    connection.exec_driver_sql("BEGIN")
            elif connection.dialect.name == "postgresql":
                connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            if engine is None:
                if not _catalogue_exists(connection):
                    yield None
                    return
                session.info["visibility_events_available"] = inspect(connection).has_table(
                    DocumentVisibilityEvent.__tablename__,
                )
            yield session
    finally:
        if engine is None:
            selected.dispose()
