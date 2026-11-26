"""
Plans, demo checkout and the free allowance.

Free plan: FREE_QUERY_LIMIT questions; once they are used up the user waits
FREE_REFRESH_HOURS (counted from the moment the limit was reached) before the
counter resets. Paid plans (monthly / quarterly) are unlimited until they expire.
This mirrors the web app's own rules so both sides agree.

A question takes its place in the allowance *before* the answer is produced
(reserve_question: one atomic UPDATE ... WHERE used < limit), so parallel
requests cannot go over the limit. If no answer is delivered the place is
given back (release_question).
"""

import secrets
from datetime import timedelta

from sqlalchemy import and_, case, select, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing.models import FreeUsage, Payment, Subscription
from app.common.exceptions import BadRequestError, ForbiddenError, PaymentRequiredError
from app.common.time import as_utc, utcnow
from config.constants import FREE_PLAN_ID, FREE_QUERY_LIMIT, FREE_REFRESH_HOURS, PLANS
from config.settings import get_settings

ALLOWANCE_USED_MESSAGE = (
    f"You've used all {FREE_QUERY_LIMIT} free questions. Upgrade your plan or wait for the allowance to reset."
)


def list_plans() -> list[dict]:
    return [{"id": pid, **info} for pid, info in PLANS.items()]


async def get_subscription(db: AsyncSession, user_id: str) -> Subscription | None:
    """The user's paid subscription if it is still running, else None."""
    sub = (await db.execute(select(Subscription).where(Subscription.user_id == user_id))).scalar_one_or_none()
    if sub is None or sub.status != "active" or as_utc(sub.expires_at) <= utcnow():
        return None
    return sub


async def active_plans(db: AsyncSession, user_ids: list[str] | None = None) -> dict[str, str]:
    """{user_id: plan_id} for running paid plans (all users, or just these)."""
    stmt = select(Subscription.user_id, Subscription.plan_id).where(
        Subscription.status == "active", Subscription.expires_at > utcnow()
    )
    if user_ids is not None:
        if not user_ids:
            return {}
        stmt = stmt.where(Subscription.user_id.in_(user_ids))
    return dict((await db.execute(stmt)).all())


async def subscription_summary(db: AsyncSession, user_id: str) -> dict:
    sub = await get_subscription(db, user_id)
    if sub is None:
        return {"plan_id": FREE_PLAN_ID, "status": "active", "started_at": None, "expires_at": None}
    return {"plan_id": sub.plan_id, "status": sub.status, "started_at": sub.started_at, "expires_at": sub.expires_at}


async def checkout(db: AsyncSession, user_id: str, plan_id: str) -> dict:
    """
    DEMO checkout: confirms the plan immediately and records a payment with a
    DEMO- reference. No card is charged and no payment gateway is called, so it
    only works with BILLING_DEMO_MODE=true. To go live, create the gateway
    charge here and activate the plan only from the gateway's signed webhook.
    """
    if not get_settings().billing_demo_mode:
        raise ForbiddenError("Online payment is not available yet")
    plan = PLANS.get(plan_id)
    if plan is None or plan["period_days"] is None:
        raise BadRequestError("Choose the monthly or quarterly plan")

    now = utcnow()
    sub = (
        await db.execute(select(Subscription).where(Subscription.user_id == user_id).with_for_update())
    ).scalar_one_or_none()
    # Renewing early keeps the days already paid for.
    base = now
    if sub is not None and sub.status == "active" and as_utc(sub.expires_at) > now:
        base = as_utc(sub.expires_at)
    expires_at = base + timedelta(days=plan["period_days"])

    if sub is None:
        db.add(Subscription(user_id=user_id, plan_id=plan_id, status="active", started_at=now, expires_at=expires_at))
    else:
        sub.plan_id, sub.status, sub.started_at, sub.expires_at = plan_id, "active", now, expires_at

    reference = f"DEMO-{secrets.token_hex(4).upper()}"
    db.add(Payment(user_id=user_id, plan_id=plan_id, amount_pkr=plan["price_pkr"], reference=reference, paid_at=now))
    await db.commit()
    return {"reference": reference, "plan_id": plan_id, "paid_at": now, "expires_at": expires_at, "demo": True}


# ------------------------------------------------------------- free allowance

def _reset_due(limit_reached_at, now) -> bool:
    reached = as_utc(limit_reached_at)
    return reached is not None and now >= reached + timedelta(hours=FREE_REFRESH_HOURS)


async def get_usage(db: AsyncSession, user_id: str) -> dict:
    """What the user has left. Read-only."""
    sub = await get_subscription(db, user_id)
    if sub is not None:
        return {
            "plan_id": sub.plan_id, "unlimited": True, "used": 0, "limit": None,
            "remaining": None, "limit_reached_at": None, "reset_at": None,
        }
    usage = await db.get(FreeUsage, user_id)
    used, reached = (usage.used, as_utc(usage.limit_reached_at)) if usage else (0, None)
    if _reset_due(reached, utcnow()):
        used, reached = 0, None
    return {
        "plan_id": FREE_PLAN_ID,
        "unlimited": False,
        "used": used,
        "limit": FREE_QUERY_LIMIT,
        "remaining": max(0, FREE_QUERY_LIMIT - used),
        "limit_reached_at": reached,
        "reset_at": reached + timedelta(hours=FREE_REFRESH_HOURS) if reached else None,
    }


async def reserve_question(db: AsyncSession, user_id: str) -> bool:
    """
    Take one question from the free allowance (commits at once, so parallel
    requests see it). Returns False for paid plans (nothing to give back),
    True when a place was reserved, and raises 402 when none is left.
    """
    if await get_subscription(db, user_id) is not None:
        return False
    now = utcnow()
    insert = postgresql.insert if db.bind.dialect.name == "postgresql" else sqlite.insert
    await db.execute(insert(FreeUsage).values(user_id=user_id, used=0).on_conflict_do_nothing())
    # The waiting period is over: start a new allowance.
    await db.execute(
        update(FreeUsage)
        .where(
            FreeUsage.user_id == user_id,
            FreeUsage.limit_reached_at.is_not(None),
            FreeUsage.limit_reached_at <= now - timedelta(hours=FREE_REFRESH_HOURS),
        )
        .values(used=0, limit_reached_at=None)
    )
    reserved = await db.execute(
        update(FreeUsage)
        .where(FreeUsage.user_id == user_id, FreeUsage.used < FREE_QUERY_LIMIT)
        .values(
            used=FreeUsage.used + 1,
            limit_reached_at=case(
                (and_(FreeUsage.used + 1 >= FREE_QUERY_LIMIT, FreeUsage.limit_reached_at.is_(None)), now),
                else_=FreeUsage.limit_reached_at,
            ),
        )
        .returning(FreeUsage.used)
    )
    ok = reserved.scalar_one_or_none() is not None
    await db.commit()
    if not ok:
        raise PaymentRequiredError(ALLOWANCE_USED_MESSAGE)
    return True


async def release_question(db: AsyncSession, user_id: str) -> None:
    """Give back a reserved question whose answer was never delivered (commits)."""
    await db.execute(
        update(FreeUsage)
        .where(FreeUsage.user_id == user_id, FreeUsage.used > 0)
        .values(
            used=FreeUsage.used - 1,
            limit_reached_at=case((FreeUsage.used - 1 < FREE_QUERY_LIMIT, None), else_=FreeUsage.limit_reached_at),
        )
    )
    await db.commit()
