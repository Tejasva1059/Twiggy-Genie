"""Abstract LLM provider interface."""
from abc import ABC, abstractmethod
from typing import AsyncIterator
from google.genai import types
from app.ai.usage_tracker import UsageRecord


class LLMProvider(ABC):
    """Provider abstraction for conversational tool-calling models."""

    @abstractmethod
    async def generate(
        self,
        contents: list[types.Content],
        system_instruction: str,
        tools: list[types.Tool],
        usage: UsageRecord,
    ) -> types.GenerateContentResponse:
        """Generate a single model turn (may include function calls or text)."""

    @abstractmethod
    async def generate_stream(
        self,
        contents: list[types.Content],
        system_instruction: str,
        tools: list[types.Tool],
        usage: UsageRecord,
    ) -> AsyncIterator[types.GenerateContentResponse]:
        """Stream incremental model responses."""
