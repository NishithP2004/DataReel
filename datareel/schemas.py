"""Generic Pydantic schemas for DataReel workflow state."""

from pydantic import BaseModel, Field


class Plan(BaseModel):
    question: str
    metrics: list[str]
    time_range: str | None = None
    period_start: str | None = None
    period_end: str | None = None
    geography: str = "India"
    candidate_sources: list[str] = Field(default_factory=list)
    search_queries: list[str] = Field(default_factory=list)
    language: str = "en-IN"


class Source(BaseModel):
    id: str                     # e.g. "amfi_nav", "mospi_cpi", "bigquery:...", "kaggle:owner/slug", "hf:org/dataset"
    title: str
    url: str
    publisher: str
    licence: str
    kind: str                   # "official" | "bigquery" | "kaggle" | "huggingface" | "web"
    rank: int = 1
    use_for_numbers: bool = True
    params: dict[str, str] = Field(default_factory=dict)


class SourceList(BaseModel):
    sources: list[Source]


class Scene(BaseModel):
    id: int
    narration: str              # uses {f1}, {f2}… never digits
    on_screen_text: str         # placeholders only, never digits
    visual: str                 # chart type ("line", "multi-line", "area", "stacked-area", "bar", "grouped-bar", "stacked-bar", "horizontal-bar", "donut", "scatter", "histogram", "heatmap", "waterfall", "slope", "bump", "kpi") or "title" | "image" | "broll"
    chart_id: str | None = None
    image_prompt: str | None = None
    fact_ids: list[str]
    seconds: float


class Storyboard(BaseModel):
    title: str
    hook: str
    scenes: list[Scene]
    cta: str
