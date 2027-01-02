from datetime import datetime, timezone

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Response,
    status,
)
from sqlalchemy.orm import Session, sessionmaker

from app.ai.client import LLMClient
from app.ai.service import answer_customer_question, generate_customer_brief
from app.api.deps import get_db, get_llm_client, get_notifier, get_session_factory
from app.api.schemas import (
    AskRequest,
    AskResponse,
    AutomationEvaluateResponse,
    AutomationLogResponse,
    CustomerBriefResponse,
    CustomerCreate,
    CustomerResponse,
    HealthReportResponse,
    HealthSnapshotSaveResponse,
    SubscriptionCreate,
    SubscriptionResponse,
    TicketCreate,
    TicketResponse,
    UsageMetricCreate,
    UsageMetricResponse,
)
from app.automation.models import AutomationStatus
from app.automation.notifiers import AlertNotifier
from app.automation.service import (
    dispatch_automation_events,
    evaluate_and_queue_alerts,
)
from app.db.repositories import (
    add_usage_metric,
    get_customer,
    get_subscription,
    get_ticket,
    list_automation_logs,
    list_customers,
    list_health_history,
    list_subscriptions,
    list_tickets,
    list_usage_metrics,
    save_customer,
    save_health_report,
    save_subscription,
    save_ticket,
)
from app.domain.models import Customer, Subscription, SupportTicket, UsageMetric
from app.intelligence.engine import evaluate_customer_health, evaluate_portfolio

router = APIRouter(prefix="/api/v1")


@router.post(
    "/customers",
    response_model=CustomerResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_customer(
    payload: CustomerCreate,
    db: Session = Depends(get_db),
) -> CustomerResponse:
    if get_customer(db, payload.customer_id) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Customer '{payload.customer_id}' already exists",
        )

    customer = Customer(
        customer_id=payload.customer_id,
        name=payload.name,
        tier=payload.tier,
        created_at=payload.created_at,
    )
    save_customer(db, customer)
    db.commit()
    return CustomerResponse.from_domain(customer)


@router.get("/customers", response_model=list[CustomerResponse])
def get_customers(db: Session = Depends(get_db)) -> list[CustomerResponse]:
    return [CustomerResponse.from_domain(c) for c in list_customers(db)]


@router.get("/customers/{customer_id}", response_model=CustomerResponse)
def get_customer_by_id(
    customer_id: str,
    db: Session = Depends(get_db),
) -> CustomerResponse:
    customer = get_customer(db, customer_id)
    if customer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Customer '{customer_id}' not found",
        )
    return CustomerResponse.from_domain(customer)


@router.post(
    "/subscriptions",
    response_model=SubscriptionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_subscription(
    payload: SubscriptionCreate,
    db: Session = Depends(get_db),
) -> SubscriptionResponse:
    if get_customer(db, payload.customer_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Customer '{payload.customer_id}' not found",
        )
    if get_subscription(db, payload.subscription_id) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Subscription '{payload.subscription_id}' already exists",
        )

    subscription = Subscription(
        subscription_id=payload.subscription_id,
        customer_id=payload.customer_id,
        billing_cycle=payload.billing_cycle,
        amount=payload.amount,
        status=payload.status,
        start_date=payload.start_date,
        end_date=payload.end_date,
    )
    save_subscription(db, subscription)
    db.commit()
    return SubscriptionResponse.from_domain(subscription)


@router.get("/subscriptions", response_model=list[SubscriptionResponse])
def get_subscriptions(
    customer_id: str | None = None,
    db: Session = Depends(get_db),
) -> list[SubscriptionResponse]:
    return [
        SubscriptionResponse.from_domain(sub)
        for sub in list_subscriptions(db, customer_id=customer_id)
    ]


@router.post(
    "/tickets",
    response_model=TicketResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_ticket(
    payload: TicketCreate,
    db: Session = Depends(get_db),
) -> TicketResponse:
    if get_customer(db, payload.customer_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Customer '{payload.customer_id}' not found",
        )
    if get_ticket(db, payload.ticket_id) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Ticket '{payload.ticket_id}' already exists",
        )

    ticket = SupportTicket(
        ticket_id=payload.ticket_id,
        customer_id=payload.customer_id,
        priority=payload.priority,
        status=payload.status,
        created_at=payload.created_at,
        resolved_at=payload.resolved_at,
    )
    save_ticket(db, ticket)
    db.commit()
    return TicketResponse.from_domain(ticket)


@router.get("/tickets", response_model=list[TicketResponse])
def get_tickets(
    customer_id: str | None = None,
    db: Session = Depends(get_db),
) -> list[TicketResponse]:
    return [
        TicketResponse.from_domain(ticket)
        for ticket in list_tickets(db, customer_id=customer_id)
    ]


@router.post(
    "/metrics",
    response_model=UsageMetricResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_usage_metric(
    payload: UsageMetricCreate,
    db: Session = Depends(get_db),
) -> UsageMetricResponse:
    if get_customer(db, payload.customer_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Customer '{payload.customer_id}' not found",
        )

    metric = UsageMetric(
        customer_id=payload.customer_id,
        metric_name=payload.metric_name,
        value=payload.value,
        recorded_at=payload.recorded_at,
    )
    add_usage_metric(db, metric)
    db.commit()
    return UsageMetricResponse.from_domain(metric)


@router.get("/metrics", response_model=list[UsageMetricResponse])
def get_usage_metrics(
    customer_id: str | None = None,
    metric_name: str | None = None,
    db: Session = Depends(get_db),
) -> list[UsageMetricResponse]:
    return [
        UsageMetricResponse.from_domain(metric)
        for metric in list_usage_metrics(
            db, customer_id=customer_id, metric_name=metric_name
        )
    ]


def _resolve_as_of(as_of: datetime | None) -> datetime:
    return as_of if as_of is not None else datetime.now(timezone.utc)


def _evaluate_for_customer(
    db: Session,
    customer_id: str,
    as_of: datetime,
    metric_name: str | None,
) -> HealthReportResponse:
    customer = get_customer(db, customer_id)
    if customer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Customer '{customer_id}' not found",
        )
    report = evaluate_customer_health(
        customer=customer,
        subscriptions=list_subscriptions(db, customer_id=customer_id),
        tickets=list_tickets(db, customer_id=customer_id),
        metrics=list_usage_metrics(db, customer_id=customer_id),
        as_of=as_of,
        metric_name=metric_name,
    )
    return HealthReportResponse.from_domain(report)


@router.get(
    "/customers/{customer_id}/health",
    response_model=HealthReportResponse,
)
def get_customer_health(
    customer_id: str,
    as_of: datetime | None = None,
    metric_name: str | None = None,
    db: Session = Depends(get_db),
) -> HealthReportResponse:
    return _evaluate_for_customer(db, customer_id, _resolve_as_of(as_of), metric_name)


@router.post(
    "/customers/{customer_id}/health/snapshots",
    response_model=HealthSnapshotSaveResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_customer_health_snapshot(
    customer_id: str,
    response: Response,
    as_of: datetime | None = None,
    metric_name: str | None = None,
    db: Session = Depends(get_db),
) -> HealthSnapshotSaveResponse:
    customer = get_customer(db, customer_id)
    if customer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Customer '{customer_id}' not found",
        )

    eval_as_of = _resolve_as_of(as_of)
    report = evaluate_customer_health(
        customer=customer,
        subscriptions=list_subscriptions(db, customer_id=customer_id),
        tickets=list_tickets(db, customer_id=customer_id),
        metrics=list_usage_metrics(db, customer_id=customer_id),
        as_of=eval_as_of,
        metric_name=metric_name,
    )
    _, created = save_health_report(db, report)
    db.commit()
    if not created:
        response.status_code = status.HTTP_200_OK
    return HealthSnapshotSaveResponse(
        created=created,
        report=HealthReportResponse.from_domain(report),
    )


@router.get(
    "/customers/{customer_id}/health/history",
    response_model=list[HealthReportResponse],
)
def get_customer_health_history(
    customer_id: str,
    db: Session = Depends(get_db),
) -> list[HealthReportResponse]:
    if get_customer(db, customer_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Customer '{customer_id}' not found",
        )
    return [
        HealthReportResponse.from_domain(report)
        for report in list_health_history(db, customer_id)
    ]


@router.get(
    "/portfolio/health",
    response_model=list[HealthReportResponse],
)
def get_portfolio_health(
    as_of: datetime | None = None,
    metric_name: str | None = None,
    db: Session = Depends(get_db),
) -> list[HealthReportResponse]:
    reports = evaluate_portfolio(
        customers=list_customers(db),
        subscriptions=list_subscriptions(db),
        tickets=list_tickets(db),
        metrics=list_usage_metrics(db),
        as_of=_resolve_as_of(as_of),
        metric_name=metric_name,
    )
    return [HealthReportResponse.from_domain(report) for report in reports]


@router.post(
    "/automation/evaluate",
    response_model=AutomationEvaluateResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def evaluate_automation_alerts(
    background_tasks: BackgroundTasks,
    as_of: datetime | None = None,
    metric_name: str | None = None,
    db: Session = Depends(get_db),
    session_factory: sessionmaker[Session] = Depends(get_session_factory),
    notifier: AlertNotifier = Depends(get_notifier),
) -> AutomationEvaluateResponse:
    eval_as_of = _resolve_as_of(as_of)
    result = evaluate_and_queue_alerts(
        db=db, as_of=eval_as_of, metric_name=metric_name
    )
    # Commit PENDING rows before scheduling background delivery so the fresh
    # session inside dispatch_automation_events can read and update them.
    db.commit()

    if result.created_events:
        background_tasks.add_task(
            dispatch_automation_events,
            session_factory,
            result.created_events,
            notifier,
        )

    return AutomationEvaluateResponse(
        queued_count=len(result.created_records),
        skipped_count=result.skipped_count,
        events=[
            AutomationLogResponse.from_domain(record)
            for record in result.created_records
        ],
    )


@router.get(
    "/automation/logs",
    response_model=list[AutomationLogResponse],
)
def get_automation_logs(
    customer_id: str | None = None,
    status: AutomationStatus | None = None,
    db: Session = Depends(get_db),
) -> list[AutomationLogResponse]:
    return [
        AutomationLogResponse.from_domain(record)
        for record in list_automation_logs(
            db, customer_id=customer_id, status=status
        )
    ]


@router.post(
    "/ai/ask",
    response_model=AskResponse,
)
def ask_ai(
    payload: AskRequest,
    db: Session = Depends(get_db),
    llm_client: LLMClient | None = Depends(get_llm_client),
) -> AskResponse:
    answer = answer_customer_question(
        db=db,
        customer_id=payload.customer_id,
        question=payload.question,
        as_of=_resolve_as_of(payload.as_of),
        llm_client=llm_client,
        metric_name=payload.metric_name,
    )
    if answer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Customer '{payload.customer_id}' not found",
        )
    return AskResponse.from_domain(answer)


@router.get(
    "/ai/customers/{customer_id}/brief",
    response_model=CustomerBriefResponse,
)
def get_ai_customer_brief(
    customer_id: str,
    as_of: datetime | None = None,
    metric_name: str | None = None,
    db: Session = Depends(get_db),
    llm_client: LLMClient | None = Depends(get_llm_client),
) -> CustomerBriefResponse:
    brief = generate_customer_brief(
        db=db,
        customer_id=customer_id,
        as_of=_resolve_as_of(as_of),
        llm_client=llm_client,
        metric_name=metric_name,
    )
    if brief is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Customer '{customer_id}' not found",
        )
    return CustomerBriefResponse.from_domain(brief)
