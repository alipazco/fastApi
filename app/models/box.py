from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base
from app.models.mixins import SoftDeleteMixin, TimestampMixin


class Box(Base, TimestampMixin, SoftDeleteMixin):
    """اسلیپرباکس: چند محصول (مثلاً اسلیپر کاپلی + جوراب) که با یک قیمت و
    یک تخفیف واحد فروخته می‌شن."""

    __tablename__ = "boxes"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    slug: Mapped[str] = mapped_column(String(255), unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    image: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[int] = mapped_column(SmallInteger, default=1)

    # قیمت واحد کل باکس + تخفیف (همون منطق تاریخ‌دار محصولات)
    price: Mapped[int] = mapped_column(Integer, default=0)
    sale_price: Mapped[int] = mapped_column(Integer, default=0)
    date_on_sale_from: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    date_on_sale_to: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    items: Mapped[list["BoxItem"]] = relationship(
        back_populates="box", cascade="all, delete-orphan", order_by="BoxItem.position"
    )


class BoxItem(Base, TimestampMixin):
    __tablename__ = "box_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    box_id: Mapped[int] = mapped_column(ForeignKey("boxes.id", ondelete="CASCADE"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"))
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    position: Mapped[int] = mapped_column(Integer, default=0)

    box: Mapped["Box"] = relationship(back_populates="items")
    product: Mapped["Product"] = relationship()
