from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ParameterDetail(BaseModel):
    code: str
    label: str


class MatrixSummary(BaseModel):
    name: str
    parameters: list[str]
    parameter_details: list[ParameterDetail] = Field(default_factory=list)


class LinkOut(BaseModel):
    label: str
    url: str | None = None
    target: str
    link_type: Literal["pdf", "pagina_pubblicazione", "archivio_interno"]
    type_label: str


class AreaDetail(BaseModel):
    type: str
    name: str
    code: str
    historical: bool
    source_label: str
    needs_review: bool
    role: Literal["ambito", "contesto"] = "ambito"
    contributes_to_local_coverage: bool = False
    resolution_note: str | None = None


class AreaScope(BaseModel):
    type: str
    code: str
    name: str
    label: str
    role: Literal["ambito", "contesto"] = "ambito"
    inherited: bool
    needs_review: bool


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    document_kind: str | None = None
    document_kind_label: str | None = None
    territory_role: str
    coverage_note: str
    subtitle: str | None = None
    fund_type: str | None = None
    fund_types: list[Literal["naturale", "antropico"]] = Field(default_factory=list)
    publication_year: int | None = None
    authors: str | None = None
    notes: str | None = None
    summary: str | None = None
    area_description: str | None = None
    sampling_period: str | None = None
    area_scopes: list[AreaScope] = Field(default_factory=list)
    matrices: list[MatrixSummary]
    areas: dict[str, list[str]]
    area_details: list[AreaDetail] = Field(default_factory=list)
    links: list[LinkOut]


class DocumentSearchResponse(BaseModel):
    items: list[DocumentOut]
    total: int
    limit: int
    offset: int
