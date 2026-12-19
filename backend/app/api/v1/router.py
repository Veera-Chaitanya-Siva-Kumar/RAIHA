from fastapi import APIRouter

from app.api.v1 import (
    agents,
    ai,
    auth,
    chats,
    documents,
    github,
    health,
    knowledge_base,
    processing,
    projects,
    rag,
    reports,
    search,
    settings,
    team,
)

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(health.router)
api_v1_router.include_router(auth.router)
api_v1_router.include_router(projects.router)
api_v1_router.include_router(documents.router)
api_v1_router.include_router(processing.router)
api_v1_router.include_router(search.router)
api_v1_router.include_router(rag.router)
api_v1_router.include_router(ai.router)
api_v1_router.include_router(github.router)
api_v1_router.include_router(knowledge_base.router)
api_v1_router.include_router(agents.router)
api_v1_router.include_router(chats.router)
api_v1_router.include_router(reports.router)
api_v1_router.include_router(team.router)
api_v1_router.include_router(settings.router)
