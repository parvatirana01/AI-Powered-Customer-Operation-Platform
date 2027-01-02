from decimal import Decimal

from app.ai.models import (
    AskAnswer,
    CustomerBrief,
    CustomerContext,
    GenerationMode,
)
from app.intelligence.models import ChurnRisk


def _money_str(value: Decimal) -> str:
    return str(Decimal(value).quantize(Decimal("0.01")))


def _build_key_metrics(context: CustomerContext) -> dict[str, str]:
    usage_str = (
        f"{context.health.usage_change_pct:.2f}%"
        if context.health.usage_change_pct is not None
        else "unavailable"
    )
    return {
        "health_score": str(context.health.score),
        "churn_risk": context.health.churn_risk.value,
        "active_mrr": _money_str(context.health.active_mrr),
        "total_arr": _money_str(context.total_arr),
        "usage_change_pct": usage_str,
        "open_p1_count": str(context.health.open_p1_count),
        "sla_breached_count": str(len(context.health.sla_breached_ticket_ids)),
    }


def _matches_any(text: str, keywords: tuple[str, ...]) -> bool:
    return any(keyword in text for keyword in keywords)


def generate_fallback_ask(
    context: CustomerContext,
    question: str,
    reason: str = "llm_unconfigured",
) -> AskAnswer:
    """Deterministic keyword-routed Q&A grounded strictly in CustomerContext."""
    lowered = question.lower()
    health = context.health
    name = context.customer.name
    mrr_str = _money_str(health.active_mrr)
    arr_str = _money_str(context.total_arr)

    if _matches_any(lowered, ("health", "score", "risk", "churn")):
        reasons_text = "; ".join(health.reasons)
        answer = (
            f"{name} has a health score of {health.score}/100 "
            f"({health.churn_risk.value.upper()} churn risk). "
            f"Drivers: {reasons_text}."
        )
    elif _matches_any(lowered, ("mrr", "arr", "revenue", "billing", "subscription", "money")):
        statuses = sorted({sub.status.value for sub in context.subscriptions})
        status_text = ", ".join(statuses) if statuses else "none"
        answer = (
            f"{name} currently has active MRR of ${mrr_str} and total ARR of "
            f"${arr_str} across {len(context.subscriptions)} subscription(s) "
            f"(statuses: {status_text})."
        )
    elif _matches_any(lowered, ("ticket", "sla", "p1", "breach", "support", "issue")):
        breached = (
            ", ".join(health.sla_breached_ticket_ids)
            if health.sla_breached_ticket_ids
            else "none"
        )
        answer = (
            f"{name} has {health.open_p1_count} open P1 ticket(s) and "
            f"{len(health.sla_breached_ticket_ids)} active SLA breach(es) "
            f"({breached}). Showing {len(context.recent_tickets)} recent ticket(s)."
        )
    elif _matches_any(lowered, ("usage", "drop", "seat", "metric", "activity", "trend")):
        if health.usage_change_pct is None:
            usage_sentence = (
                "usage change cannot be computed due to an insufficient baseline"
            )
        else:
            usage_sentence = f"usage changed by {health.usage_change_pct:.2f}% over the last 7 days"
        answer = (
            f"For {name}, {usage_sentence}. "
            f"There are {len(context.recent_metrics)} recent metric event(s) in context."
        )
    else:
        usage_summary = (
            f"{health.usage_change_pct:.2f}%"
            if health.usage_change_pct is not None
            else "unavailable"
        )
        answer = (
            f"{name} ({context.customer.tier.value}) has health score "
            f"{health.score}/100 ({health.churn_risk.value.upper()} risk), "
            f"active MRR ${mrr_str}, total ARR ${arr_str}, "
            f"{health.open_p1_count} open P1 ticket(s), "
            f"{len(health.sla_breached_ticket_ids)} SLA breach(es), "
            f"and 7-day usage change {usage_summary}."
        )

    return AskAnswer(
        customer_id=context.customer.customer_id,
        question=question,
        answer=answer,
        key_metrics=_build_key_metrics(context),
        sources=context.sources,
        mode=GenerationMode.FALLBACK,
        fallback_reason=reason,
    )


def generate_fallback_brief(
    context: CustomerContext,
    reason: str = "llm_unconfigured",
) -> CustomerBrief:
    """Deterministic executive brief grounded strictly in CustomerContext."""
    health = context.health
    name = context.customer.name
    mrr_str = _money_str(health.active_mrr)
    arr_str = _money_str(context.total_arr)

    executive_summary = (
        f"{name} ({context.customer.tier.value} tier) is rated "
        f"{health.churn_risk.value.upper()} risk with a health score of "
        f"{health.score}/100, active MRR of ${mrr_str}, and total ARR of ${arr_str}."
    )

    risk_highlights: list[str] = list(health.reasons)
    if health.sla_breached_ticket_ids:
        breached_list = ", ".join(health.sla_breached_ticket_ids)
        highlight = f"Active SLA breach on ticket(s): {breached_list}"
        if not any(breached_list in item for item in risk_highlights):
            risk_highlights.append(highlight)

    recommended_actions: list[str] = []
    if health.churn_risk is ChurnRisk.CRITICAL:
        recommended_actions.append(
            "Trigger immediate CSM and executive sponsor outreach with a retention plan."
        )
    elif health.churn_risk is ChurnRisk.MEDIUM:
        recommended_actions.append(
            "Schedule a proactive account check-in this week to stabilize health."
        )
    else:
        recommended_actions.append(
            "Maintain standard monitoring cadence and review expansion opportunities."
        )

    if health.sla_breached_ticket_ids:
        recommended_actions.append(
            f"Escalate SLA-breached ticket(s) ({', '.join(health.sla_breached_ticket_ids)}) "
            "to on-call engineering."
        )
    if health.usage_change_pct is not None and health.usage_change_pct <= -25.0:
        recommended_actions.append(
            "Investigate recent usage contraction with product adoption training."
        )
    if health.open_p1_count > 0:
        recommended_actions.append(
            f"Track {health.open_p1_count} open P1 ticket(s) through resolution and send status updates."
        )

    return CustomerBrief(
        customer_id=context.customer.customer_id,
        executive_summary=executive_summary,
        risk_highlights=tuple(risk_highlights),
        recommended_actions=tuple(recommended_actions),
        key_metrics=_build_key_metrics(context),
        sources=context.sources,
        mode=GenerationMode.FALLBACK,
        fallback_reason=reason,
    )
