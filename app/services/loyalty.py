"""باشگاه مشتریان اسلیپر پاز.

سطح مشتری از مجموع خرید پرداخت‌شده‌ش (تومان) تعیین می‌شه و بعد از هر خرید موفق،
یک «کد تخفیف خرید بعدی» شخصی با درصد همون سطح صادر می‌شه (۳۰ روز اعتبار،
یک‌بار مصرف، فقط برای خود کاربر).
"""
import logging
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import Coupon, Order, User

log = logging.getLogger(__name__)

CODE_PREFIX = "PAZ-"
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # بدون حروف/اعداد شبیه هم (O/0, I/1)
COUPON_VALID_DAYS = 30
# سفارش‌های لغو/مرجوعی جزو خرید حساب نمی‌شن
EXCLUDED_ORDER_STATUSES = (6, 7)


@dataclass(frozen=True)
class Tier:
    key: str
    label: str
    min_spend: int  # تومان
    percent: int    # درصد تخفیف کد خرید بعدی
    perks: tuple[str, ...]


TIERS: tuple[Tier, ...] = (
    Tier("bronze", "برنزی", 0, 5, ("۵٪ تخفیف خرید بعدی بعد از هر خرید",)),
    Tier("silver", "نقره‌ای", 5_000_000, 7, ("۷٪ تخفیف خرید بعدی بعد از هر خرید", "اطلاع زودتر از تخفیف‌ها و محصولات جدید")),
    Tier("gold", "طلایی", 15_000_000, 10, ("۱۰٪ تخفیف خرید بعدی بعد از هر خرید", "اطلاع زودتر از تخفیف‌ها و محصولات جدید", "اولویت پشتیبانی")),
)


def tier_for(spend: int) -> Tier:
    current = TIERS[0]
    for t in TIERS:
        if spend >= t.min_spend:
            current = t
    return current


def next_tier(tier: Tier) -> Tier | None:
    idx = TIERS.index(tier)
    return TIERS[idx + 1] if idx + 1 < len(TIERS) else None


def lifetime_spend(db: Session, user_id: int) -> int:
    """مجموع خرید پرداخت‌شده‌ی کاربر (بعد از کسر تخفیف، بدون هزینه‌ی ارسال)."""
    total = (
        db.query(func.coalesce(func.sum(Order.total_amount - func.coalesce(Order.coupon_amount, 0)), 0))
        .filter(Order.user_id == user_id, Order.payment_status == 1, Order.order_status.notin_(EXCLUDED_ORDER_STATUSES))
        .scalar()
    )
    return int(total or 0)


def paid_orders_count(db: Session, user_id: int) -> int:
    return (
        db.query(func.count(Order.id))
        .filter(Order.user_id == user_id, Order.payment_status == 1, Order.order_status.notin_(EXCLUDED_ORDER_STATUSES))
        .scalar() or 0
    )


def _new_code(db: Session) -> str:
    while True:
        code = CODE_PREFIX + "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
        if db.query(Coupon.id).filter(Coupon.code == code).first() is None:
            return code


def coupon_used(db: Session, coupon: Coupon) -> bool:
    return db.query(Order.id).filter(Order.coupon_id == coupon.id, Order.payment_status == 1).first() is not None


def active_coupons(db: Session, user_id: int, now: datetime | None = None) -> list[Coupon]:
    """کدهای باشگاه این کاربر که هنوز منقضی و مصرف نشدن."""
    now = now or datetime.utcnow()
    rows = (
        db.query(Coupon)
        .filter(Coupon.user_id == user_id, Coupon.source == "loyalty", Coupon.expired_at > now, Coupon.deleted_at.is_(None))
        .order_by(Coupon.expired_at.desc())
        .all()
    )
    return [c for c in rows if not coupon_used(db, c)]


def on_order_paid(db: Session, order: Order) -> Coupon | None:
    """بعد از پرداخت موفق صدا زده می‌شه: کد خرید بعدی رو صادر (یا ارتقا/تمدید) می‌کنه.

    اگه کاربر همین الان یک کد باشگاه مصرف‌نشده داره، کد جدید نمی‌سازیم؛ فقط درصدش
    (اگه سطح بالا رفته) و مدت اعتبارش به‌روز می‌شه تا کدها تلنبار نشن.
    """
    user = db.query(User).filter(User.id == order.user_id).first()
    if user is None:
        return None
    db.flush()  # خود این سفارش هم توی مجموع خرید حساب بشه
    tier = tier_for(lifetime_spend(db, user.id))
    expires = datetime.utcnow() + timedelta(days=COUPON_VALID_DAYS)

    existing = [c for c in active_coupons(db, user.id) if c.id != order.coupon_id]
    if existing:
        coupon = existing[0]
        coupon.percentage = max(coupon.percentage, tier.percent)
        coupon.expired_at = expires
    else:
        coupon = Coupon(code=_new_code(db), percentage=tier.percent, expired_at=expires, user_id=user.id, source="loyalty")
        db.add(coupon)
    db.flush()

    if settings.SMS_LOYALTY_TEMPLATE_ID and user.cellphone:
        try:
            from app.services.sms import sms_service
            sms_service.send_template(user.cellphone, settings.SMS_LOYALTY_TEMPLATE_ID,
                                      {"Code": coupon.code, "Percent": str(coupon.percentage)})
        except Exception:  # پیامک نباید هیچ‌وقت جلوی ثبت سفارش رو بگیره
            log.exception("loyalty sms failed")
    return coupon
