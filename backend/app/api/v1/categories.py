"""Public/authenticated product categories endpoint."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models import User
from app.schemas.marketplace import CategoryResponse
from app.services import marketplace_service

router = APIRouter(prefix="/categories", tags=["Categories"])


@router.get("", response_model=list[CategoryResponse])
def get_categories(
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[CategoryResponse]:
    """Return active top-level categories with nested subcategories."""
    return marketplace_service.list_categories(db, include_inactive=False)
