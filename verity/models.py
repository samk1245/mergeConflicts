"""Request/response schemas. NOTE: these are VERITY's own contracts; if the official benchmark guide
specifies different field names or HTTP shapes, adapt here (see README, 'Benchmark contract')."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

RenderMode = Literal["auto", "never", "always"]


class Loose(BaseModel):
    model_config = ConfigDict(extra="allow")


class FindRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    limit: int = Field(10, ge=1, le=50)
    seed_urls: list[str] = Field(default_factory=list, max_length=50)
    providers: list[str] | None = None
    fetch: bool = True
    render: RenderMode = "never"


class InspectRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    render: RenderMode = "auto"
    query: str | None = Field(None, max_length=500)
    include_links: bool = False
    force_refresh: bool = False


class OpenRequest(BaseModel):
    slice_id: str = Field(min_length=3, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")


class ClaimsRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    urls: list[str] = Field(default_factory=list, max_length=30)
    max_pages: int = Field(8, ge=1, le=30)
    render: RenderMode = "never"


class ResearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    seed_urls: list[str] = Field(default_factory=list, max_length=20)
    max_depth: int = Field(2, ge=0, le=4)
    max_pages: int = Field(10, ge=1, le=40)
    same_site_only: bool = False
    render: RenderMode = "never"


class IndexRequest(BaseModel):
    urls: list[str] = Field(min_length=1, max_length=50)
    depth: int = Field(0, ge=0, le=2)
    max_pages: int = Field(20, ge=1, le=100)


class Dates(Loose):
    published: str | None = None
    modified: str | None = None
    header_last_modified: str | None = None
    retrieved: str | None = None
    applies_to: list[str] = Field(default_factory=list)
    sources: dict[str, str] = Field(default_factory=dict)


class Security(Loose):
    flagged: bool = False
    risk: float = 0.0
    findings: list[dict[str, Any]] = Field(default_factory=list)
    sanitized: bool = False


class SliceSummary(Loose):
    slice_id: str
    index: int
    heading: str
    heading_path: list[str]
    preview: str
    content_type: str
    url: str
    dates: Dates
    char_count: int
    relevance: float | None = None
    security: Security


class InspectResponse(Loose):
    url: str
    final_url: str
    title: str
    status_code: int
    content_type: str
    fetched_at: str
    from_cache: bool
    dates: Dates
    render: dict[str, Any]
    security: Security
    staleness: dict[str, Any]
    source_type: str
    slice_count: int
    slices: list[SliceSummary]
    top_slice_ids: list[str] = Field(default_factory=list)
    stats: dict[str, Any]
    links: list[dict[str, Any]] | None = None
    content_trust: str
    notice: str


class OpenResponse(Loose):
    slice_id: str
    url: str
    final_url: str
    page_title: str
    heading: str
    heading_path: list[str]
    content: str
    content_type: str
    data: dict[str, Any] | None = None
    dates: Dates
    retrieved_at: str
    provenance: dict[str, Any]
    security: Security
    staleness: dict[str, Any] | None = None
    content_trust: str
    notice: str


class FindResult(Loose):
    rank: int
    url: str
    title: str
    snippet: str
    source_type: str
    dates: dict[str, Any]
    retrieval: dict[str, Any]
    ranking: dict[str, Any]
    security: Security
    best_slice_id: str | None = None
    duplicates: list[str] = Field(default_factory=list)


class FindResponse(Loose):
    query: str
    results: list[FindResult]
    suppressed: list[dict[str, Any]]
    providers: list[dict[str, Any]]
    elapsed_ms: float
