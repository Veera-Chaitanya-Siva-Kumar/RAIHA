"""Embedding provider adapters for Google Gemini, OpenAI, and Ollama."""

from app.ai.embeddings.adapters.gemini_embeddings import GeminiEmbeddingAdapter
from app.ai.embeddings.adapters.ollama_embeddings import OllamaEmbeddingAdapter
from app.ai.embeddings.adapters.openai_embeddings import OpenAIEmbeddingAdapter

__all__ = [
    "GeminiEmbeddingAdapter",
    "OllamaEmbeddingAdapter",
    "OpenAIEmbeddingAdapter",
]
