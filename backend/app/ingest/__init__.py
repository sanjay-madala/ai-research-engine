"""Corpus acquisition adapters (spec section 4.1)."""

from app.ingest.adapter import (
    Adapter,
    BaseAdapter,
    Checkpoint,
    CheckpointStore,
    DiscoveryPage,
    InMemoryCheckpointStore,
    NormalizedRecord,
    RawRecord,
    ReplyLister,
    VersionLister,
)
from app.ingest.corpus import FixtureCorpus
from app.ingest.coverage import (
    CoverageReport,
    IntakeRecord,
    build_coverage_report,
    normalize_decision,
    primary_rejection_cohort,
)
from app.ingest.retry import (
    ManifestMismatchError,
    PermissionDeniedError,
    RetryPolicy,
    SourceError,
    SourceIntegrityError,
    TransientSourceError,
    VersionUnavailableError,
    retry_async,
)
from app.ingest.rights_matrix import RightsMatrix

__all__ = [
    "Adapter",
    "BaseAdapter",
    "Checkpoint",
    "CheckpointStore",
    "CoverageReport",
    "DiscoveryPage",
    "FixtureCorpus",
    "InMemoryCheckpointStore",
    "IntakeRecord",
    "ManifestMismatchError",
    "NormalizedRecord",
    "PermissionDeniedError",
    "RawRecord",
    "ReplyLister",
    "RetryPolicy",
    "RightsMatrix",
    "SourceError",
    "SourceIntegrityError",
    "TransientSourceError",
    "VersionLister",
    "VersionUnavailableError",
    "build_coverage_report",
    "normalize_decision",
    "primary_rejection_cohort",
    "retry_async",
]
