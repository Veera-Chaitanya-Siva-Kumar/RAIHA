from fastapi import APIRouter

from app.api.v1 import ai, auth, documents, github, health, processing, projects, rag, search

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
