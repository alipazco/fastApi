from sqlalchemy import Boolean, ForeignKey, Integer, SmallInteger, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base
from app.models.mixins import TimestampMixin

# وضعیت نظر: تا تأیید ادمین عمومی نمی‌شه (برای جلوگیری از عکس/متن نامناسب و اسپم)
REVIEW_PENDING, REVIEW_APPROVED, REVIEW_REJECTED = 0, 1, 2


class ProductReview(Base, TimestampMixin):
    __tablename__ = "product_reviews"
    __table_args__ = (UniqueConstraint("product_id", "user_id", name="uq_review_product_user"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    rating: Mapped[int] = mapped_column(SmallInteger)
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[int] = mapped_column(SmallInteger, default=REVIEW_PENDING, index=True)
    verified_purchase: Mapped[bool] = mapped_column(Boolean, default=False)
    admin_reply: Mapped[str | None] = mapped_column(Text, nullable=True)

    product: Mapped["Product"] = relationship()
    user: Mapped["User"] = relationship()
    images: Mapped[list["ReviewImage"]] = relationship(
        back_populates="review", cascade="all, delete-orphan", order_by="ReviewImage.id"
    )


class ReviewImage(Base, TimestampMixin):
    __tablename__ = "review_images"

    id: Mapped[int] = mapped_column(primary_key=True)
    review_id: Mapped[int] = mapped_column(ForeignKey("product_reviews.id", ondelete="CASCADE"))
    image: Mapped[str] = mapped_column(String(255))

    review: Mapped["ProductReview"] = relationship(back_populates="images")
