"""Application port for recording exceptions and confirming rechecks."""
from datetime import datetime
from typing import Protocol
from uuid import UUID

from .models import Failure, RecheckRecord, Resolution


class IntegrationError(Exception):
    def __init__(self, code: str, *, ambiguous: bool = False, retry_after: int | None = None):
        super().__init__(code)
        self.code = code
        self.ambiguous = ambiguous
        self.retry_after = retry_after


class WorkItemProvider(Protocol):
    open_status: str

    def find_failure(self, failure: Failure) -> UUID | None: ...
    def create_failure(self, failure: Failure) -> UUID: ...
    def confirm_failure(self, remote_id: UUID, failure: Failure) -> bool: ...
    def get_resolution(self, remote_id: UUID, newer_than: datetime | None) -> Resolution | None: ...
    def status_block(self, remote_id: UUID, failure: Failure | None = None) -> UUID: ...
    def read_status(self, remote_id: UUID, block_id: UUID) -> str: ...
    def encode_recheck(self, record: RecheckRecord) -> str: ...
    def publish_recheck(self, block_id: UUID, status: str) -> None: ...
