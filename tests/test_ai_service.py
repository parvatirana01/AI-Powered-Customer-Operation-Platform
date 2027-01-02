from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json

import httpx
import pytest
from sqlalchemy.orm import Session

from app.ai.client import (
    DEFAULT_LLM_BASE_URL,
    DEFAULT_LLM_MODEL,
    OpenAICompatibleLLMClient,
    build_llm_client_from_env,
)
from app.ai.models import GenerationMode
from app.ai.service import answer_customer_question, generate_customer_brief
from app.db.models import Base
from app.db.repositories import save_customer, save_subscription
from app.db.session import create_db_engine
from app.domain.models import (
    BillingCycle,
    Customer,
    CustomerTier,
    Subscription,
    SubscriptionStatus,
)

AS_OF = datetime(2026, 4, 15, 12, 0, tzinfo=timezone.utc)


@pytest.fixture()
def session() -> Session:
    db_engine = create_db_engine("sqlite:///:memory:")
    Base.metadata.create_all(db_engine)
    with Session(db_engine) as db_session:
        yield db_session
    db_engine.dispose()


def _seed_customer(session: Session, customer_id: str = "cus-1") -> None:
    save_customer(
        session,
        Customer(
            customer_id=customer_id,
            name="Acme Corp",
            tier=CustomerTier.ENTERPRISE,
            created_at=AS_OF - timedelta(days=90),
        ),
    )
    save_subscription(
        session,
        Subscription(
            subscription_id="sub-1",
            customer_id=customer_id,
            billing_cycle=BillingCycle.MONTHLY,
            amount=Decimal("500.00"),
            status=SubscriptionStatus.ACTIVE,
            start_date=date(2026, 1, 1),
        ),
    )
    session.commit()


class StubLLMClient:
    def __init__(self, response: str | Exception) -> None:
        self._response = response

    def generate_json(self, _prompt: str) -> str:
        if isinstance(self._response, Exception):
            raise self._response
        return self._response


def test_valid_mocked_llm_response_strips_fake_citations(session: Session) -> None:
    _seed_customer(session)

    ask_payload = json.dumps(
        {
            "answer": "Acme Corp is healthy with score 100 and $500.00 MRR.",
            "key_metrics": {"health_score": "100", "active_mrr": "500.00"},
            "sources": ["customer:cus-1", "ticket:tkt-hallucinated-999", "subscription:sub-1"],
        }
    )
    ans = answer_customer_question(
        session, "cus-1", "How is Acme?", AS_OF, StubLLMClient(ask_payload)
    )
    assert ans is not None
    assert ans.mode is GenerationMode.LLM
    assert ans.fallback_reason is None
    assert ans.sources == ("customer:cus-1", "subscription:sub-1")
    assert "ticket:tkt-hallucinated-999" not in ans.sources

    # If ALL citations are hallucinated, anchor falls back to full real context.sources
    brief_payload = json.dumps(
        {
            "executive_summary": "Acme Corp is stable.",
            "risk_highlights": ["None"],
            "recommended_actions": ["Explore expansion."],
            "key_metrics": {"health_score": "100"},
            "sources": ["ticket:tkt-fake"],
        }
    )
    brief = generate_customer_brief(
        session, "cus-1", AS_OF, StubLLMClient(brief_payload)
    )
    assert brief is not None
    assert brief.mode is GenerationMode.LLM
    assert brief.fallback_reason is None
    assert "customer:cus-1" in brief.sources
    assert "ticket:tkt-fake" not in brief.sources


def test_unconfigured_llm_client_returns_fallback(session: Session) -> None:
    _seed_customer(session)

    ans = answer_customer_question(session, "cus-1", "Health?", AS_OF, llm_client=None)
    brief = generate_customer_brief(session, "cus-1", AS_OF, llm_client=None)

    assert ans is not None
    assert ans.mode is GenerationMode.FALLBACK
    assert ans.fallback_reason == "llm_unconfigured"

    assert brief is not None
    assert brief.mode is GenerationMode.FALLBACK
    assert brief.fallback_reason == "llm_unconfigured"


@pytest.mark.parametrize(
    "failure, expected_reason",
    [
        (httpx.ReadTimeout("timed out"), "llm_timeout"),
        (
            httpx.HTTPStatusError(
                "rate limited",
                request=httpx.Request("POST", "https://api.example.test/v1/chat/completions"),
                response=httpx.Response(429),
            ),
            "llm_http_error",
        ),
        (
            httpx.HTTPStatusError(
                "server error",
                request=httpx.Request("POST", "https://api.example.test/v1/chat/completions"),
                response=httpx.Response(500),
            ),
            "llm_http_error",
        ),
        ("{not valid json", "llm_invalid_output"),
        (json.dumps({"wrong_key": "oops"}), "llm_invalid_output"),
        (
            json.dumps(
                {"answer": "   ", "key_metrics": {}, "sources": []}
            ),
            "llm_invalid_output",
        ),
        (RuntimeError("unexpected failure"), "llm_error"),
    ],
)
def test_llm_failures_map_to_expected_fallback_reasons(
    session: Session,
    failure: str | Exception,
    expected_reason: str,
) -> None:
    _seed_customer(session)
    client = StubLLMClient(failure)

    ans = answer_customer_question(session, "cus-1", "Status?", AS_OF, client)
    brief = generate_customer_brief(session, "cus-1", AS_OF, client)

    assert ans is not None
    assert ans.mode is GenerationMode.FALLBACK
    assert ans.fallback_reason == expected_reason

    assert brief is not None
    assert brief.mode is GenerationMode.FALLBACK
    assert brief.fallback_reason == expected_reason


def test_missing_customer_returns_none(session: Session) -> None:
    assert answer_customer_question(session, "missing", "Status?", AS_OF, None) is None
    assert generate_customer_brief(session, "missing", AS_OF, None) is None


def test_openai_compatible_client_sends_auth_and_json_mode() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": json.dumps({"answer": "ok"})}}
                ]
            },
        )

    client = OpenAICompatibleLLMClient(
        api_key="test-key",
        model="gpt-4o-mini",
        base_url="https://api.example.test/v1/",
        timeout_seconds=7.5,
        transport=httpx.MockTransport(handler),
    )
    output = client.generate_json("hello prompt")

    assert json.loads(output) == {"answer": "ok"}
    assert captured["url"] == "https://api.example.test/v1/chat/completions"
    assert captured["auth"] == "Bearer test-key"
    body = captured["body"]
    assert isinstance(body, dict)
    assert body["response_format"] == {"type": "json_object"}
    assert body["model"] == "gpt-4o-mini"
    assert body["messages"][0]["role"] == "system"
    assert body["messages"][1] == {"role": "user", "content": "hello prompt"}


def test_build_llm_client_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    assert build_llm_client_from_env() is None

    monkeypatch.setenv("LLM_API_KEY", "   ")
    assert build_llm_client_from_env() is None

    monkeypatch.setenv("LLM_API_KEY", "sk-placeholder")
    monkeypatch.setenv("LLM_MODEL", "custom-model")
    monkeypatch.setenv("LLM_BASE_URL", "https://gateway.example.test/v1")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "9")
    client = build_llm_client_from_env()
    assert isinstance(client, OpenAICompatibleLLMClient)
    assert client.model == "custom-model"
    assert client.base_url == "https://gateway.example.test/v1"
    assert client.timeout_seconds == 9.0

    # Defaults when optional vars omitted
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_TIMEOUT_SECONDS", raising=False)
    default_client = build_llm_client_from_env()
    assert isinstance(default_client, OpenAICompatibleLLMClient)
    assert default_client.model == DEFAULT_LLM_MODEL
    assert default_client.base_url == DEFAULT_LLM_BASE_URL


@pytest.mark.parametrize("timeout", [0, -2.0, True, float("nan")])
def test_openai_compatible_client_validates_timeout(timeout: float) -> None:
    with pytest.raises(ValueError):
        OpenAICompatibleLLMClient(api_key="test-key", timeout_seconds=timeout)
