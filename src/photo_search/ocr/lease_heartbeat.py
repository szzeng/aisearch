"""Compatibility interface for OCR job lease heartbeats."""

from photo_search.scheduler.lease_heartbeat import JobLeaseHeartbeat


class OcrLeaseHeartbeat(JobLeaseHeartbeat):
    """Retain the OCR heartbeat interface and unbounded existing behavior."""
