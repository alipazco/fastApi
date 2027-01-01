import io
from collections import Counter

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from PIL import Image
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.api.deps import get_current_admin, get_current_user, get_current_user_optional
from app.db.session import get_db
from app.models import Order, OrderItems, Product, ProductReview, ReviewImage, User
from app.models.review import REVIEW_APPROVED, REVIEW_PENDING, REVIEW_REJECTED
from app.services.storage import delete_upload, image_url, save_upload
from app.utils.pagination import paginate
from app.utils.response import error_response, success_response

router = APIRouter(tags=["reviews"])
admin_router = APIRouter(prefix="/admin-panel", tags=["admin-reviews"])

IMAGE_SUBDIR = "reviews"
MAX_IMAGES = 4
MAX_IMAGE_BYTES = 6 * 1024 * 1024
MIN_BODY, MAX_BODY = 5, 2000


def _display_name(user: User) -> str:
    """نام عمومی نویسنده: اسم کوچک + حرف اول فامیل (حریم خصوصی)."""
    parts = (user.name or "").split()
    if not parts:
        return "کاربر اسلیپر پاز"
    return parts[0] if len(parts) == 1 else f"{parts[0]} {parts[-1][0]}."


def _serialize(r: ProductReview, *, admin: bool = False) -> dict:
    data = {
        "id": r.id,
        "rating": r.rating,
        "body": r.body,
        "author": _display_name(r.user),
        "verified_purchase": bool(r.verified_purchase),
        "admin_reply": r.admin_reply,
        "status": r.status,
        "created_at": r.created_at.isoformat() + "Z" if r.created_at else None,
        "images": [image_url(i.image, IMAGE_SUBDIR) for i in r.images],
    }
    if admin:
        data["product"] = {"id": r.product_id, "name": r.product.name if r.product else None, "slug": r.product.slug if r.product else None}
        data["user_phone"] = r.user.cellphone if r.user else None
    return data


def _summary(db: Session, product_id: int) -> dict:
    rows = (
        db.query(ProductReview.rating, func.count(ProductReview.id))
        .filter(ProductReview.product_id == product_id, ProductReview.status == REVIEW_APPROVED)
        .group_by(ProductReview.rating).all()
    )
    dist = {i: 0 for i in range(1, 6)}
    dist.update({int(k): int(v) for k, v in rows})
    count = sum(dist.values())
    avg = round(sum(k * v for k, v in dist.items()) / count, 1) if count else 0
    return {"average": avg, "count": count, "distribution": dist}


def _product_or_none(db: Session, slug: str) -> Product | None:
    return db.query(Product).filter(Product.slug == slug, Product.deleted_at.is_(None)).first()


def _validated_images(files: list[UploadFile]) -> tuple[list[UploadFile], str | None]:
    files = [f for f in files if f is not None and f.filename]
    if len(files) > MAX_IMAGES:
        return [], f"حداکثر {MAX_IMAGES} عکس می‌توانید بفرستید"
    for f in files:
        raw = f.file.read(MAX_IMAGE_BYTES + 1)
        if len(raw) > MAX_IMAGE_BYTES:
            return [], "حجم هر عکس حداکثر ۶ مگابایت است"
        try:
            with Image.open(io.BytesIO(raw)) as im:
                im.verify()
        except Exception:
            return [], "فقط فایل عکس مجاز است"
        f.file.seek(0)
    return files, None


# ---------------------------------------------------------------------------
# Public
# ---------------------------------------------------------------------------
@router.get("/products/{slug}/reviews")
def list_reviews(
    slug: str, request: Request, page: int = 1, with_photos: bool = False,
    db: Session = Depends(get_db), user: User | None = Depends(get_current_user_optional),
):
    product = _product_or_none(db, slug)
    if product is None:
        return error_response("محصول پیدا نشد", 404)
    q = (
        db.query(ProductReview).options(joinedload(ProductReview.user), joinedload(ProductReview.images))
        .filter(ProductReview.product_id == product.id, ProductReview.status == REVIEW_APPROVED)
    )
    if with_photos:
        q = q.filter(ProductReview.images.any())
    items, _, meta = paginate(q.order_by(ProductReview.created_at.desc()), request, page, per_page=8)
    mine = None
    if user is not None:
        m = (
            db.query(ProductReview).options(joinedload(ProductReview.user), joinedload(ProductReview.images))
            .filter(ProductReview.product_id == product.id, ProductReview.user_id == user.id).first()
        )
        mine = _serialize(m) if m else None
    return success_response({
        "summary": _summary(db, product.id),
        "reviews": [_serialize(r) for r in items],
        "meta": {"current_page": meta["current_page"], "last_page": meta["last_page"], "total": meta.get("total")},
        "mine": mine,
    })


@router.post("/products/{slug}/reviews")
def create_review(
    slug: str,
    rating: int = Form(...),
    body: str = Form(...),
    images: list[UploadFile] = File(default=[]),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    product = _product_or_none(db, slug)
    if product is None:
        return error_response("محصول پیدا نشد", 404)
    body = (body or "").strip()
    if not 1 <= rating <= 5:
        return error_response({"rating": ["امتیاز باید بین ۱ تا ۵ باشد"]}, 422)
    if not MIN_BODY <= len(body) <= MAX_BODY:
        return error_response({"body": [f"متن نظر باید بین {MIN_BODY} تا {MAX_BODY} کاراکتر باشد"]}, 422)
    if db.query(ProductReview.id).filter(ProductReview.product_id == product.id, ProductReview.user_id == user.id).first():
        return error_response({"body": ["قبلاً برای این محصول نظر ثبت کرده‌اید"]}, 422)
    files, err = _validated_images(images)
    if err:
        return error_response({"images": [err]}, 422)

    bought = (
        db.query(OrderItems.id).join(Order, OrderItems.order_id == Order.id)
        .filter(Order.user_id == user.id, Order.payment_status == 1, OrderItems.product_id == product.id).first()
    ) is not None

    review = ProductReview(product_id=product.id, user_id=user.id, rating=rating, body=body,
                           status=REVIEW_PENDING, verified_purchase=bought)
    db.add(review)
    db.flush()
    for f in files:
        db.add(ReviewImage(review_id=review.id, image=save_upload(f, IMAGE_SUBDIR)))
    db.commit()
    review = (
        db.query(ProductReview).options(joinedload(ProductReview.user), joinedload(ProductReview.images))
        .filter(ProductReview.id == review.id).first()
    )
    return success_response(_serialize(review), 201)


@router.delete("/products/{slug}/reviews/mine")
def delete_my_review(slug: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    product = _product_or_none(db, slug)
    review = product and db.query(ProductReview).filter(
        ProductReview.product_id == product.id, ProductReview.user_id == user.id).first()
    if not review:
        return error_response("نظری پیدا نشد", 404)
    _remove(db, review)
    return success_response({"deleted": True})


def _remove(db: Session, review: ProductReview) -> None:
    for img in review.images:
        delete_upload(img.image, IMAGE_SUBDIR)
    db.delete(review)
    db.commit()


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------
@admin_router.get("/reviews")
def admin_index(
    request: Request, page: int = 1, status: int | None = None,
    db: Session = Depends(get_db), _: User = Depends(get_current_admin),
):
    q = db.query(ProductReview).options(
        joinedload(ProductReview.user), joinedload(ProductReview.images), joinedload(ProductReview.product)
    )
    if status is not None:
        q = q.filter(ProductReview.status == status)
    items, _, meta = paginate(q.order_by(ProductReview.created_at.desc()), request, page, per_page=10)
    counts = Counter(s for (s,) in db.query(ProductReview.status).all())
    return success_response({
        "reviews": [_serialize(r, admin=True) for r in items], "meta": meta,
        "counts": {"pending": counts[REVIEW_PENDING], "approved": counts[REVIEW_APPROVED], "rejected": counts[REVIEW_REJECTED]},
    })


class ReviewModeration(BaseModel):
    status: int | None = None
    admin_reply: str | None = None


@admin_router.patch("/reviews/{review_id}")
def admin_moderate(review_id: int, payload: ReviewModeration, db: Session = Depends(get_db), _: User = Depends(get_current_admin)):
    review = db.query(ProductReview).options(joinedload(ProductReview.user), joinedload(ProductReview.images),
                                             joinedload(ProductReview.product)).filter(ProductReview.id == review_id).first()
    if review is None:
        return error_response("نظر پیدا نشد", 404)
    if payload.status is not None:
        if payload.status not in (REVIEW_PENDING, REVIEW_APPROVED, REVIEW_REJECTED):
            return error_response({"status": ["وضعیت نامعتبر است"]}, 422)
        review.status = payload.status
    if payload.admin_reply is not None:
        review.admin_reply = payload.admin_reply.strip() or None
    db.commit()
    return success_response(_serialize(review, admin=True))


@admin_router.delete("/reviews/{review_id}")
def admin_destroy(review_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_admin)):
    review = db.query(ProductReview).options(joinedload(ProductReview.images)).filter(ProductReview.id == review_id).first()
    if review is None:
        return error_response("نظر پیدا نشد", 404)
    _remove(db, review)
    return success_response({"deleted": True})
