from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    Index,
    JSON,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, synonym

from .document_catalog import (
    DOCUMENT_KIND_LABELS,
    FUND_CHECK_SQL,
    KIND_CHECK_NAME,
    KIND_CHECK_SQL,
    fund_type_values,
    normalize_document_kind,
)
from .references import REFERENCE_CHECK, REFERENCE_LABELS, external_url


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy models."""


class DocumentIdCounter(Base):
    __tablename__ = "document_id_counter"
    __table_args__ = (
        CheckConstraint("id = 1 AND last_number >= 0", name="ck_document_id_counter"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    last_number: Mapped[int] = mapped_column(BigInteger, nullable=False)


class ImportValidationGeneration(Base):
    __tablename__ = "import_validation_generation"
    __table_args__ = (CheckConstraint("id = 1"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    generation: Mapped[int] = mapped_column(BigInteger, nullable=False)


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint(KIND_CHECK_SQL, name=KIND_CHECK_NAME),
        CheckConstraint(FUND_CHECK_SQL, name="ck_documents_fund_type"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    document_kind: Mapped[str | None] = mapped_column(String(32), index=True)
    subtitle: Mapped[str | None] = mapped_column(Text)
    fund_type: Mapped[str | None] = mapped_column(String(32), index=True)
    publication_year: Mapped[int | None] = mapped_column(Integer, index=True)
    authors: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    area_description: Mapped[str | None] = mapped_column(Text)
    sampling_period: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    matrix_associations: Mapped[list[DocumentMatrix]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    area_associations: Mapped[list[DocumentArea]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    links: Mapped[list[DocumentLink]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="DocumentLink.id",
    )

    @property
    def document_kind_label(self) -> str | None:
        return DOCUMENT_KIND_LABELS.get(normalize_document_kind(self.document_kind))

    @property
    def fund_type_label(self) -> str:
        return " e ".join(fund_type_values(self.fund_type)).capitalize()


class Matrix(Base):
    __tablename__ = "matrices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    slug: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)

    document_associations: Mapped[list[DocumentMatrix]] = relationship(
        back_populates="matrix",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class Parameter(Base):
    __tablename__ = "parameters"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    name: Mapped[str | None] = mapped_column(String(200))

    associations: Mapped[list[DocumentParameter]] = relationship(
        back_populates="parameter",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class ParameterDefinition(Base):
    """Curator-approved entries in addition to the built-in register."""
    __tablename__ = "parameter_definitions"
    code: Mapped[str] = mapped_column(String(80), primary_key=True)
    label: Mapped[str] = mapped_column(String(200), nullable=False)


class ParameterAlias(Base):
    __tablename__ = "parameter_aliases"
    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    alias: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str] = mapped_column(String(80), nullable=False)


class Area(Base):
    __tablename__ = "areas"
    __table_args__ = (UniqueConstraint("area_type", "code", name="uq_areas_type_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    area_type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    slug: Mapped[str] = mapped_column(String(180), nullable=False)
    code: Mapped[str] = mapped_column(String(48), nullable=False)
    is_historical: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("areas.id", ondelete="SET NULL"),
        index=True,
    )

    parent: Mapped["Area | None"] = relationship(
        "Area",
        remote_side="Area.id",
        back_populates="children",
    )
    children: Mapped[list["Area"]] = relationship(
        "Area",
        back_populates="parent",
        passive_deletes=True,
    )

    document_associations: Mapped[list[DocumentArea]] = relationship(
        back_populates="area",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class DocumentMatrix(Base):
    __tablename__ = "document_matrices"
    __table_args__ = (PrimaryKeyConstraint("document_id", "matrix_id"),)

    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    matrix_id: Mapped[int] = mapped_column(
        ForeignKey("matrices.id", ondelete="CASCADE"), nullable=False
    )

    document: Mapped[Document] = relationship(back_populates="matrix_associations")
    matrix: Mapped[Matrix] = relationship(back_populates="document_associations")
    parameters: Mapped[list[DocumentParameter]] = relationship(
        back_populates="document_matrix",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class DocumentParameter(Base):
    __tablename__ = "document_parameters"
    __table_args__ = (
        PrimaryKeyConstraint("document_id", "matrix_id", "parameter_id"),
        ForeignKeyConstraint(
            ["document_id", "matrix_id"],
            ["document_matrices.document_id", "document_matrices.matrix_id"],
            ondelete="CASCADE",
        ),
    )

    document_id: Mapped[str] = mapped_column(nullable=False)
    matrix_id: Mapped[int] = mapped_column(nullable=False)
    parameter_id: Mapped[int] = mapped_column(
        ForeignKey("parameters.id", ondelete="CASCADE"), nullable=False
    )

    document_matrix: Mapped[DocumentMatrix] = relationship(back_populates="parameters")
    parameter: Mapped[Parameter] = relationship(back_populates="associations")


class DocumentArea(Base):
    __tablename__ = "document_areas"
    __table_args__ = (PrimaryKeyConstraint("document_id", "area_id"),)

    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    area_id: Mapped[int] = mapped_column(
        ForeignKey("areas.id", ondelete="CASCADE"), nullable=False
    )
    source_label: Mapped[str | None] = mapped_column(Text)
    needs_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    resolution_note: Mapped[str | None] = mapped_column(Text)

    document: Mapped[Document] = relationship(back_populates="area_associations")
    area: Mapped[Area] = relationship(back_populates="document_associations")


class AreaAlias(Base):
    __tablename__ = "area_aliases"
    __table_args__ = (UniqueConstraint("area_type", "alias", "area_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    area_type: Mapped[str] = mapped_column(String(20), nullable=False)
    alias: Mapped[str] = mapped_column(String(180), nullable=False)
    area_id: Mapped[int] = mapped_column(ForeignKey("areas.id", ondelete="CASCADE"))


class AreaRelation(Base):
    __tablename__ = "area_relations"
    __table_args__ = (UniqueConstraint("source_id", "target_id", "relation_type"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("areas.id", ondelete="CASCADE"))
    target_id: Mapped[int] = mapped_column(ForeignKey("areas.id", ondelete="CASCADE"))
    relation_type: Mapped[str] = mapped_column(String(30), nullable=False)
    valid_from: Mapped[int | None] = mapped_column(Integer)
    valid_to: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(Text, nullable=False)


class DocumentLink(Base):
    __tablename__ = "document_links"
    __table_args__ = (CheckConstraint(REFERENCE_CHECK, name="ck_document_link_type"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    label: Mapped[str] = mapped_column(String(100), nullable=False, default="Fonte")
    target: Mapped[str] = mapped_column(Text, nullable=False)
    url = synonym("target")
    link_type: Mapped[str] = mapped_column(
        String(30), nullable=False, default="pagina_pubblicazione"
    )

    document: Mapped[Document] = relationship(back_populates="links")

    @property
    def href(self) -> str | None:
        return external_url(self.target) if self.link_type != "archivio_interno" else None

    @property
    def type_label(self) -> str:
        return REFERENCE_LABELS[self.link_type]


class ImportBatch(Base):
    __tablename__ = "import_batches"
    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    filename: Mapped[str] = mapped_column(Text)
    source_format: Mapped[str] = mapped_column(String(10))
    row_count: Mapped[int] = mapped_column(Integer)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class DocumentOrigin(Base):
    __tablename__ = "document_origins"
    batch_sha256: Mapped[str] = mapped_column(
        ForeignKey("import_batches.sha256", ondelete="CASCADE"), primary_key=True
    )
    sheet: Mapped[str] = mapped_column(String(64), primary_key=True)
    line: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    original_id: Mapped[str | None] = mapped_column(Text)
    raw_json: Mapped[str] = mapped_column(Text)
    normalized_json: Mapped[str] = mapped_column(Text)


class DocumentRedirect(Base):
    """An old catalogue ID kept as a direct reference to its active record."""

    __tablename__ = "document_redirects"
    __table_args__ = (CheckConstraint("source_id <> target_id", name="ck_document_redirect_no_self"),)

    source_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    target_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), index=True,
    )


class DocumentMerge(Base):
    """Immutable history of an administrative merge, even if its target changes later."""

    __tablename__ = "document_merges"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kept_id: Mapped[str] = mapped_column(String(32), nullable=False)
    retired_id: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    reviewer: Mapped[str] = mapped_column(Text, nullable=False)
    merged_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
    )
    report_json: Mapped[str] = mapped_column(Text, nullable=False)




class DocumentVisibilityEvent(Base):
    """Preserve the history under its original catalogue ID, including after a merge."""

    __tablename__ = "document_visibility_events"
    __table_args__ = (Index("ix_document_visibility_events_document_id_id", "document_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[str] = mapped_column(String(32), nullable=False)
    withdrawn: Mapped[bool] = mapped_column(Boolean, nullable=False)
    reviewer: Mapped[str] = mapped_column(String(100), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False,
    )


class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (CheckConstraint("role IN ('lettore','contributore','admin')"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(100), unique=True)
    role: Mapped[str] = mapped_column(String(16))
    active: Mapped[bool] = mapped_column(default=True)
    password_hash: Mapped[str | None] = mapped_column(String(250))
    invitation: Mapped[str | None] = mapped_column(String(64), unique=True)
    invite_until: Mapped[int] = mapped_column(BigInteger, default=0)
    attempts: Mapped[int] = mapped_column(default=0)
    blocked_until: Mapped[int] = mapped_column(BigInteger, default=0)


class LoginSession(Base):
    __tablename__ = "login_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), index=True)
    csrf: Mapped[str] = mapped_column(String(64))
    expires: Mapped[int] = mapped_column(BigInteger, index=True)


class Contribution(Base):
    __tablename__ = "contributions"
    id: Mapped[str] = mapped_column(String(48), primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), index=True)
    state: Mapped[str] = mapped_column(String(24), index=True)
    revision: Mapped[str] = mapped_column(String(40))
    filename: Mapped[str] = mapped_column(String(300))
    workbook: Mapped[bytes] = mapped_column(deferred=True)
    decision_drafts: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    draft_note: Mapped[str] = mapped_column(Text, default="", server_default="")
    decisions: Mapped[dict] = mapped_column(JSON)
    row_count: Mapped[int] = mapped_column(default=0)
    warnings: Mapped[int] = mapped_column(default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))


class ContributionEvent(Base):
    __tablename__ = "contribution_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    contribution_id: Mapped[str] = mapped_column(ForeignKey("contributions.id"), index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    action: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    note: Mapped[str] = mapped_column(Text, default="")
    location: Mapped[str] = mapped_column(String(160), default="")
    snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True, deferred=True)
