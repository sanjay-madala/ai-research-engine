"""Real HF seed row model (spec sections 4.1 IN-01 and 4.2).

Mirrors the public dataset files `manifest.jsonl` and `dataset.jsonl` of
Vidushee/iclr-rejected-papers-with-code-1k. Owned by the orchestrator.

Mapping requirements for the importer (see the slice brief):
- one Work per forum (canonical_id = forum), one Version (source
  "hf_seed_real", external_id = forum, revision "seed", digest = sha256 of the
  row's canonical JSON);
- one Submission: venue ICLR, year, forum, original_decision verbatim,
  normalized PEER_REVIEWED_REJECTION only when status says rejected,
  label_source DATASET_REPORTED;
- each review becomes retained review text with EvidenceSpans per field and a
  Criticism (speaker_type reviewer); the meta-review becomes a Criticism with
  speaker_type meta_review; nothing is marked resolved by the importer;
- the abstract is retained as a document section for claim extraction.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SeedReview(BaseModel):
    model_config = ConfigDict(frozen=True, extra="allow")

    id: str = Field(min_length=1)
    reviewer_signature: str | None = None
    rating: str | None = None
    confidence: str | None = None
    soundness: str | None = None
    presentation: str | None = None
    contribution: str | None = None
    summary: str | None = None
    strengths: str | None = None
    weaknesses: str | None = None
    questions: str | None = None
    review_text: str | None = None
    all_content: str | None = None
    tcdate: int | None = None
    flag_for_ethics_review: str | None = None


class RealSeedRow(BaseModel):
    model_config = ConfigDict(frozen=True, extra="allow")

    forum: str = Field(min_length=1)
    year: int
    status: str
    title: str = Field(min_length=1)
    authors: tuple[str, ...] = ()
    authorids: tuple[str, ...] = ()
    abstract: str = ""
    arxiv_id: str | None = None
    decision: str = ""
    meta_review: str = ""
    num_reviews: int = 0
    reviews: tuple[SeedReview, ...] = ()
    openreview_url: str | None = None
    paper_pdf: str | None = None
    paper_pdf_sha256: str | None = None
    paper_pdf_bytes: int | None = None
    code_repository: str | None = None
    code_url: str | None = None
    code_commit: str | None = None
    code_archive: str | None = None
    code_archive_sha256: str | None = None
    code_archive_bytes: int | None = None
    authors_source: str | None = None
    provenance: dict[str, str] | None = None

    @property
    def is_rejected(self) -> bool:
        return self.status.strip().casefold() == "rejected"

    @property
    def review_count_matches(self) -> bool:
        return self.num_reviews == len(self.reviews)


DecidedCategory = Literal["peer_reviewed_rejection", "unknown"]
