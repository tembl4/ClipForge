from __future__ import annotations

from fastapi import Request

from app.services.job_manager import JobManager
from app.services.storage import StorageManager


def get_job_manager(request: Request) -> JobManager:
    return request.app.state.job_manager


def get_storage(request: Request) -> StorageManager:
    return request.app.state.storage
