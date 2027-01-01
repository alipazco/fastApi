from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base
from app.models.mixins import TimestampMixin, SoftDeleteMixin


class Coupon(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "coupons"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(255), unique=True)
    percentage: Mapped[int] = mapped_column(Integer)
    expired_at: Mapped[datetime] = mapped_column(DateTime)

    # باشگاه مشتریان: کد خرید بعدی فقط برای یک کاربر معتبره (user_id) و
    # source='loyalty' داره؛ کدهای دستی ادمین user_id=None و source='manual'.
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    source: Mapped[str] = mapped_column(String(16), default="manual", server_default="manual")

    orders: Mapped[list["Order"]] = relationship(back_populates="coupon")
