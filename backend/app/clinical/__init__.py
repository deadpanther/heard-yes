"""Read-only chart access and provenance. No prescribing authority is implemented here."""

from app.clinical.chart import reader_from_ehr

__all__ = ["reader_from_ehr"]
