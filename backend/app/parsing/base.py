"""Binary document parsing contract (spec sections 5.1 step 1 and 14).

Owned by the orchestrator. Implementations live in app/parsing/. Parsers
produce the same ParsedDocument representation as the text pipeline, where
ParsedDocument.text is the retained text and every offset resolves against it.
"""

from __future__ import annotations

from typing import Protocol

from app.extract.parser import ParsedDocument


class ParserUnavailable(Exception):
    """The parser's external service (e.g. GROBID) is not configured or reachable."""


class BinaryDocumentParser(Protocol):
    def parse(
        self, version_id: str, content: bytes, content_type: str = "application/pdf"
    ) -> ParsedDocument: ...
