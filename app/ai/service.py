from datetime import datetime
import json
import logging

import httpx
from pydantic import BaseModel, ValidationError, field_validator
from sqlalchemy.orm import Session

from app.ai.client import LLMClient
from app.ai.context import build_customer_context
from app.ai.fallback import generate_fallback_ask, generate_fallback_brief
from app.ai.models import AskAnswer, CustomerBrief, GenerationMode
from app.ai.prompts import build_ask_prompt, build_brief_prompt

logger = logging.getLogger(__name__)


class _LLMAskPayload(BaseModel):
    answer: str
    key_metrics: dict[str, str]
    sources: list[str]

    @field_validator("answer")
    @classmethod
    def require_non_empty_answer(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("answer must be non-empty")
        return cleaned


class _LLMBriefPayload(BaseModel):
    executive_summary: str
    risk_highlights: list[str]
    recommended_actions: list[str]
    key_metrics: dict[str, str]
    sources: list[str]

    @field_validator("executive_summary")
    @classmethod
    def require_non_empty_summary(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("executive_summary must be non-empty")
        return cleaned


def _anchor_sources(
    returned_sources: list[str],
    allowed_sources: tuple[str, ...],
) -> tuple[str, ...]:
    """Filter LLM-returned citations against real context sources.

    Prevents hallucinated ticket/subscription IDs from leaking into responses.
    Falls back to the full context source list if none of the returned citations
    match.
    """
    allowed = set(allowed_sources)
    anchored = tuple(
        dict.fromkeys(src for src in returned_sources if src in allowed)
    )
    return anchored if anchored else allowed_sources


def _classify_llm_error(exc: Exception) -> str:
    if isinstance(exc, httpx.TimeoutException):
        return "llm_timeout"
    if isinstance(exc, httpx.HTTPStatusError):
        return "llm_http_error"
    if isinstance(exc, (json.JSONDecodeError, ValidationError, ValueError)):
        return "llm_invalid_output"
    return "llm_error"


def answer_customer_question(
    db: Session,
    customer_id: str,
    question: str,
    as_of: datetime,
    llm_client: LLMClient | None,
    metric_name: str | None = None,
) -> AskAnswer | None:
    """Answer a customer question using LLM JSON mode with deterministic fallback.

    Returns None when the customer does not exist.
    """
    context = build_customer_context(
        db=db,
        customer_id=customer_id,
        as_of=as_of,
        metric_name=metric_name,
    )
    if context is None:
        return None
    if llm_client is None:
        return generate_fallback_ask(context, question, reason="llm_unconfigured")

    try:
        raw = llm_client.generate_json(build_ask_prompt(context, question))
        parsed = _LLMAskPayload.model_validate(json.loads(raw))
    except Exception as exc:
        reason = _classify_llm_error(exc)
        logger.warning(
            "AI ask fallback: customer_id=%s reason=%s error_type=%s",
            customer_id,
            reason,
            type(exc).__name__,
        )
        return generate_fallback_ask(context, question, reason=reason)

    return AskAnswer(
        customer_id=context.customer.customer_id,
        question=question,
        answer=parsed.answer,
        key_metrics=parsed.key_metrics,
        sources=_anchor_sources(parsed.sources, context.sources),
        mode=GenerationMode.LLM,
        fallback_reason=None,
    )


def generate_customer_brief(
    db: Session,
    customer_id: str,
    as_of: datetime,
    llm_client: LLMClient | None,
    metric_name: str | None = None,
) -> CustomerBrief | None:
    """Generate an executive brief using LLM JSON mode with deterministic fallback.

    Returns None when the customer does not exist.
    """
    context = build_customer_context(
        db=db,
        customer_id=customer_id,
        as_of=as_of,
        metric_name=metric_name,
    )
    if context is None:
        return None
    if llm_client is None:
        return generate_fallback_brief(context, reason="llm_unconfigured")

    try:
        raw = llm_client.generate_json(build_brief_prompt(context))
        parsed = _LLMBriefPayload.model_validate(json.loads(raw))
    except Exception as exc:
        reason = _classify_llm_error(exc)
        logger.warning(
            "AI brief fallback: customer_id=%s reason=%s error_type=%s",
            customer_id,
            reason,
            type(exc).__name__,
        )
        return generate_fallback_brief(context, reason=reason)

    return CustomerBrief(
        customer_id=context.customer.customer_id,
        executive_summary=parsed.executive_summary,
        risk_highlights=tuple(parsed.risk_highlights),
        recommended_actions=tuple(parsed.recommended_actions),
        key_metrics=parsed.key_metrics,
        sources=_anchor_sources(parsed.sources, context.sources),
        mode=GenerationMode.LLM,
        fallback_reason=None,
    )
