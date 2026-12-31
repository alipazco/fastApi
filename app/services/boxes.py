"""منطق مشترک اسلیپرباکس (قیمت‌گذاری و سهم‌بندی قیمت واحد بین اقلام)."""

from sqlalchemy.orm import Session

from app.api.v1.products import _is_on_sale
from app.models import Box
from app.services.slug import slugify


def box_final_price(box: Box) -> int:
    """قیمت نهایی باکس همین الان (تخفیف فقط در بازه‌ی تاریخش اعمال می‌شه)."""
    return box.sale_price if _is_on_sale(box) else (box.price or 0)


def component_unit_price(product, size) -> int:
    """قیمت جداگانه‌ی یک قلم باکس - همون منطق سبد خرید."""
    base = size.price if size is not None else (product.price or 0)
    return product.sale_price if _is_on_sale(product) else base


def allocate(total: int, weights: list[int]) -> list[int]:
    """total رو متناسب با weights تقسیم می‌کنه؛ جمع نتیجه دقیقاً برابر total
    می‌مونه (باقی‌مانده‌ی گرد کردن می‌ره روی آخرین قلم)."""
    if not weights:
        return []
    w_sum = sum(weights)
    if w_sum <= 0:
        weights, w_sum = [1] * len(weights), len(weights)
    parts = [total * w // w_sum for w in weights]
    parts[-1] += total - sum(parts)
    return parts


def make_unique_box_slug(db: Session, name: str, exclude_id: int | None = None) -> str:
    base = slugify(name) or "box"
    candidate, n = base, 0
    while True:
        q = db.query(Box.id).filter(Box.slug == candidate)
        if exclude_id:
            q = q.filter(Box.id != exclude_id)
        if q.first() is None:
            return candidate
        n += 1
        candidate = f"{base}-{n}"
