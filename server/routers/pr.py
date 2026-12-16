from fastapi import APIRouter, Depends, HTTPException

from core.config import Settings, get_settings
from core.session import require_github_token
from models.schemas import (
    PostCommentRequest,
    PostCommentResponse,
    PRAnalysisRequest,
    PRAnalysisResponse,
)
from services import github_service, review_service
from services.github_service import PRServiceError
from services.review_service import ReviewServiceError

router = APIRouter(prefix="/pr", tags=["pr"])


# Declared sync on purpose: PyGithub and the Anthropic client both block, so
# FastAPI runs these in a threadpool instead of stalling the event loop.
@router.post("/analyze", response_model=PRAnalysisResponse)
def analyze(
    payload: PRAnalysisRequest,
    token: str = Depends(require_github_token),
    settings: Settings = Depends(get_settings),
) -> PRAnalysisResponse:
    """Fetch a PR's diff and base-branch context, then have Claude review it."""
    try:
        metadata, files, context, skipped = github_service.fetch_pr_context(
            payload.pr_url, token, settings
        )
    except PRServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    try:
        review = review_service.generate_review(
            metadata, files, context, skipped, settings, payload.tone
        )
    except ReviewServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    return PRAnalysisResponse(
        pr=metadata,
        files=files,
        context_neighborhood=context,
        skipped_context=skipped,
        review=review,
    )


@router.post("/comments", response_model=PostCommentResponse, status_code=201)
def post_comment(
    payload: PostCommentRequest,
    token: str = Depends(require_github_token),
) -> PostCommentResponse:
    """Post one inline review comment to the PR as the authenticated user."""
    try:
        comment_id, html_url = github_service.post_review_comment(
            payload.pr_url, payload.file, payload.line, payload.comment, token
        )
    except PRServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    return PostCommentResponse(
        id=comment_id,
        html_url=html_url,
        file=payload.file,
        line=payload.line,
    )
