"""Photo uploads into an album (TASK-6)."""

from uuid import UUID

from fastapi import APIRouter, Depends, File, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_session
from app.dependencies import get_photo_jobs, get_storage, require_dump_id
from app.models import User
from app.schemas.photos import UploadResponse
from app.services import photo_service
from app.services.photo_jobs import PhotoJobs
from app.services.storage import PhotoStorage

router = APIRouter(prefix="/api/v1", tags=["photos"])


@router.post("/trips/{trip_id}/photos", response_model=UploadResponse)
async def upload_photos(
    trip_id: UUID,
    files: list[UploadFile] = File(default_factory=list),  # noqa: B008
    session: AsyncSession = Depends(get_session),  # noqa: B008
    storage: PhotoStorage = Depends(get_storage),  # noqa: B008
    jobs: PhotoJobs = Depends(get_photo_jobs),  # noqa: B008
    user: User = Depends(require_dump_id),  # noqa: B008
) -> UploadResponse:
    """Members only. Up to 10 JPEG, PNG or HEIC files of up to 50 MB each."""
    results = await photo_service.upload_photos(
        session, storage, jobs, trip_id, user.id, files
    )
    return UploadResponse(results=results)
