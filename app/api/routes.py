from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.schemas import (
    CustomerCreate,
    CustomerResponse,
    SubscriptionCreate,
    SubscriptionResponse,
)
from app.db.repositories import (
    get_customer,
    get_subscription,
    list_customers,
    list_subscriptions,
    save_customer,
    save_subscription,
)
from app.domain.models import Customer, Subscription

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
