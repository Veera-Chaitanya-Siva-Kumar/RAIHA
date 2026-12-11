"""Typed exceptions for RAIHA's Qdrant vector storage abstraction."""

from fastapi import status


class VectorStoreError(Exception):
    """Base exception for vector database operations."""

    status_code: int = status.HTTP_503_SERVICE_UNAVAILABLE
    error_code: str = "VECTOR_STORE_ERROR"
    is_transient: bool = True

    def __init__(self, message: str, *, collection_name: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.collection_name = collection_name


class VectorStoreConnectionError(VectorStoreError):
    error_code = "VECTOR_STORE_UNAVAILABLE"
    is_transient = True


class VectorStoreOperationError(VectorStoreError):
    error_code = "VECTOR_STORE_OPERATION_FAILED"
    is_transient = True


class VectorStoreCompatibilityError(VectorStoreError):
    """Raised when an existing collection's dimensions or distance metric conflict."""

    status_code = status.HTTP_409_CONFLICT
    error_code = "VECTOR_COLLECTION_INCOMPATIBLE"
    is_transient = False
