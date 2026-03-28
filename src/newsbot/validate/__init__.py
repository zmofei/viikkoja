"""Validation steps for generated reports."""

from newsbot.validate.source_links import (
    SourceLinkValidationResult,
    validate_report_source_links,
)

__all__ = ["SourceLinkValidationResult", "validate_report_source_links"]
