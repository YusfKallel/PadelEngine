"""Master API router — aggregates all v1 sub-routers."""
from fastapi import APIRouter

from app.api.v1.routers import (
    auth,
    clubs,
    courts,
    members,
    matches,
    videos,
    cv,
    analytics,
    highlights,
    reports,
    admin,
    websockets,
    sse,
    uploads,
)

api_router = APIRouter()

api_router.include_router(auth.router,       prefix="/auth",       tags=["Authentication"])
api_router.include_router(clubs.router,      prefix="/clubs",      tags=["Clubs"])
api_router.include_router(courts.router,     prefix="",            tags=["Courts"])
api_router.include_router(members.router,    prefix="/members",    tags=["Members"])
api_router.include_router(matches.router,    prefix="",            tags=["Matches"])
api_router.include_router(videos.router,     prefix="/videos",     tags=["Video & Streaming"])
api_router.include_router(cv.router,         prefix="/cv",         tags=["CV Pipeline"])
api_router.include_router(analytics.router,  prefix="",            tags=["Analytics"])
api_router.include_router(highlights.router, prefix="",            tags=["Highlights"])
api_router.include_router(reports.router,    prefix="",            tags=["Reports"])
api_router.include_router(admin.router,      prefix="/admin",      tags=["Admin"])
api_router.include_router(websockets.router,                       tags=["WebSocket"])
api_router.include_router(sse.router,                                tags=["Server-Sent Events"])
api_router.include_router(uploads.router,    prefix="",            tags=["Uploads"])
