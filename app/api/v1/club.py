from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import get_current_admin, get_current_user
from app.db.session import get_db
from app.models import Coupon, Order, User
from app.services import loyalty
from app.utils.response import success_response

router = APIRouter(tags=["club"])
admin_router = APIRouter(prefix="/admin-panel", tags=["admin-club"])


def _coupon_json(c: Coupon) -> dict:
    return {"code": c.code, "percentage": c.percentage, "expires_at": c.expired_at.isoformat() + "Z"}


def _tiers_json() -> list[dict]:
    return [
        {"key": t.key, "label": t.label, "min_spend": t.min_spend, "percent": t.percent, "perks": list(t.perks)}
        for t in loyalty.TIERS
    ]


@router.get("/profile/club")
def my_club(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    spend = loyalty.lifetime_spend(db, current_user.id)
    tier = loyalty.tier_for(spend)
    nxt = loyalty.next_tier(tier)
    progress = 100
    if nxt:
        span = nxt.min_spend - tier.min_spend
        progress = max(0, min(100, int((spend - tier.min_spend) * 100 / span)))
    return success_response({
        "tier": {"key": tier.key, "label": tier.label, "percent": tier.percent, "perks": list(tier.perks)},
        "lifetime_spend": spend,
        "orders_count": loyalty.paid_orders_count(db, current_user.id),
        "next_tier": {"key": nxt.key, "label": nxt.label, "percent": nxt.percent,
                      "remaining": max(0, nxt.min_spend - spend)} if nxt else None,
        "progress": progress,
        "coupons": [_coupon_json(c) for c in loyalty.active_coupons(db, current_user.id)],
        "tiers": _tiers_json(),
        "valid_days": loyalty.COUPON_VALID_DAYS,
    })


@admin_router.get("/club")
def admin_club(db: Session = Depends(get_db), admin: User = Depends(get_current_admin)):
    rows = (
        db.query(
            Order.user_id,
            func.coalesce(func.sum(Order.total_amount - func.coalesce(Order.coupon_amount, 0)), 0).label("spend"),
            func.count(Order.id).label("cnt"),
        )
        .filter(Order.payment_status == 1, Order.order_status.notin_(loyalty.EXCLUDED_ORDER_STATUSES))
        .group_by(Order.user_id)
        .all()
    )
    counts = {t.key: 0 for t in loyalty.TIERS}
    for r in rows:
        counts[loyalty.tier_for(int(r.spend)).key] += 1

    top = sorted(rows, key=lambda r: int(r.spend), reverse=True)[:10]
    users = {u.id: u for u in db.query(User).filter(User.id.in_([r.user_id for r in top])).all()} if top else {}
    top_json = [{
        "user_id": r.user_id,
        "name": users[r.user_id].name if r.user_id in users else None,
        "cellphone": users[r.user_id].cellphone if r.user_id in users else None,
        "spend": int(r.spend), "orders": int(r.cnt),
        "tier": loyalty.tier_for(int(r.spend)).label,
    } for r in top]

    issued = db.query(Coupon).filter(Coupon.source == "loyalty", Coupon.deleted_at.is_(None)).all()
    redeemed = sum(1 for c in issued if loyalty.coupon_used(db, c))
    now = datetime.utcnow()
    active = sum(1 for c in issued if c.expired_at > now and not loyalty.coupon_used(db, c))
    return success_response({
        "members": len(rows),
        "tiers": [{**t, "members": counts[t["key"]]} for t in _tiers_json()],
        "coupons": {"issued": len(issued), "redeemed": redeemed, "active": active,
                    "redeem_rate": round(redeemed * 100 / len(issued)) if issued else 0},
        "top_customers": top_json,
    })
