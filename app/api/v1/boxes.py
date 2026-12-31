import json
from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from sqlalchemy.orm import Session, joinedload

from app.api.deps import get_current_admin
from app.api.v1.products import (
    _is_on_sale, _min_price, _serialize_product, _total_quantity, _with_variants,
)
from app.db.session import get_db
from app.models import Box, BoxItem, Product, ProductColor, User
from app.services.boxes import box_final_price, make_unique_box_slug
from app.services.storage import delete_upload, image_url, save_upload
from app.utils.pagination import paginate
from app.utils.response import error_response, success_response

router = APIRouter(tags=["boxes"])
admin_router = APIRouter(prefix="/admin-panel", tags=["admin-boxes"])

IMAGE_SUBDIR = "boxes"
PRODUCT_IMAGE_SUBDIR = "products"


def _box_query(db: Session):
    return (
        db.query(Box)
        .options(
            joinedload(Box.items).joinedload(BoxItem.product).joinedload(Product.colors).joinedload(ProductColor.sizes),
            joinedload(Box.items).joinedload(BoxItem.product).joinedload(Product.category),
            joinedload(Box.items).joinedload(BoxItem.product).joinedload(Product.images),
        )
        .filter(Box.deleted_at.is_(None))
    )


def _live_items(box: Box):
    return [i for i in box.items if i.product is not None and i.product.deleted_at is None]


def serialize_box(box: Box, full: bool = True) -> dict:
    items = _live_items(box)
    on_sale = _is_on_sale(box)
    regular = box.price or 0
    final = box_final_price(box)
    # ارزش جداگانه‌ی اقلام = جمع قیمت فعلی هر قلم (برای نشان دادن «صرفه‌جویی»)
    items_value = sum(
        (p.sale_price if _is_on_sale(p) else _min_price(p)) * i.quantity
        for i in items for p in [i.product]
    )
    in_stock = bool(items) and all(_total_quantity(i.product) >= i.quantity for i in items)
    cover = image_url(box.image, IMAGE_SUBDIR) or (
        image_url(items[0].product.primary_image, PRODUCT_IMAGE_SUBDIR) if items else None
    )
    data = {
        "id": box.id,
        "name": box.name,
        "slug": box.slug,
        "description": box.description,
        "image": cover,
        "has_own_image": bool(box.image),
        "status_value": box.status,
        "price": final,
        "regular_price": regular,
        "final_price": final,
        "sale_price": box.sale_price or 0,
        "on_sale": on_sale,
        "discount_percent": round((1 - box.sale_price / regular) * 100) if on_sale and regular else 0,
        "date_on_sale_from": box.date_on_sale_from.isoformat() if box.date_on_sale_from else None,
        "date_on_sale_to": box.date_on_sale_to.isoformat() if box.date_on_sale_to else None,
        "items_value": items_value,
        "savings": max(0, items_value - final),
        "in_stock": in_stock,
        "items_count": sum(i.quantity for i in items),
        "items": [
            {
                "id": i.id,
                "product_id": i.product_id,
                "quantity": i.quantity,
                "product": _serialize_product(i.product) if full else {
                    "id": i.product.id, "name": i.product.name,
                    "primary_image": image_url(i.product.primary_image, PRODUCT_IMAGE_SUBDIR),
                },
            }
            for i in items
        ],
    }
    return data


# ---------------------------------------------------------------------------
# Public
# ---------------------------------------------------------------------------
@router.get("/boxes")
def list_boxes(limit: int = 24, db: Session = Depends(get_db)):
    boxes = (
        _box_query(db).filter(Box.status == 1)
        .order_by(Box.created_at.desc()).limit(min(max(limit, 1), 60)).all()
    )
    out = [serialize_box(b, full=False) for b in boxes]
    out = [b for b in out if b["items_count"] > 0]
    return success_response({"boxes": out, "total": len(out)})


@router.get("/boxes/{slug}")
def show_box(slug: str, db: Session = Depends(get_db)):
    box = _box_query(db).filter(Box.slug == slug, Box.status == 1).first()
    if box is None:
        return error_response("باکس پیدا نشد", 404)
    return success_response(serialize_box(box))


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------
def _parse_items(items_json: str, db: Session):
    """[{"product_id": 1, "quantity": 1}, ...] → (rows, error)"""
    try:
        raw = json.loads(items_json or "[]")
    except ValueError:
        return None, "فرمت اقلام باکس نامعتبر است"
    merged: dict[int, int] = {}
    for row in raw if isinstance(raw, list) else []:
        try:
            pid, qty = int(row["product_id"]), int(row.get("quantity", 1))
        except (KeyError, TypeError, ValueError):
            return None, "فرمت اقلام باکس نامعتبر است"
        if qty < 1 or qty > 20:
            return None, "تعداد هر قلم باید بین ۱ تا ۲۰ باشد"
        merged[pid] = merged.get(pid, 0) + qty
    if sum(merged.values()) < 2:
        return None, "یک باکس باید حداقل دو قلم (یا دو عدد) داشته باشد"
    found = {
        p.id for p in db.query(Product.id).filter(Product.id.in_(list(merged)), Product.deleted_at.is_(None)).all()
    }
    if found != set(merged):
        return None, "یکی از محصولات انتخاب‌شده پیدا نشد"
    return list(merged.items()), None


def _validate_pricing(price: int, sale_price: int | None):
    if price is None or price <= 0:
        return "قیمت باکس را وارد کنید"
    if sale_price and sale_price >= price:
        return "قیمت با تخفیف باید کمتر از قیمت باکس باشد"
    return None


def _dt(v: str | None):
    return datetime.fromisoformat(v) if v else None


@admin_router.get("/boxes/product-options")
def product_options(q: str = "", db: Session = Depends(get_db), _: User = Depends(get_current_admin)):
    query = (
        _with_variants(db.query(Product)).filter(Product.deleted_at.is_(None), Product.status == 1)
    )
    if q.strip():
        query = query.filter(Product.name.like(f"%{q.strip()}%"))
    rows = query.order_by(Product.created_at.desc()).limit(30).all()
    return success_response({"products": [
        {
            "id": p.id, "name": p.name,
            "image": image_url(p.primary_image, PRODUCT_IMAGE_SUBDIR),
            "price": p.sale_price if _is_on_sale(p) else _min_price(p),
            "has_variants": any(c.deleted_at is None and c.sizes for c in p.colors),
            "quantity": _total_quantity(p),
        } for p in rows
    ]})


@admin_router.get("/boxes")
def admin_index(request: Request, page: int = 1, db: Session = Depends(get_db), _: User = Depends(get_current_admin)):
    query = _box_query(db).order_by(Box.created_at.desc())
    items, links, meta = paginate(query, request, page, per_page=12)
    return success_response({"boxes": [serialize_box(b, full=False) for b in items], "links": links, "meta": meta})


@admin_router.get("/boxes/{box_id}")
def admin_show(box_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_admin)):
    box = _box_query(db).filter(Box.id == box_id).first()
    if box is None:
        return error_response("باکس پیدا نشد", 404)
    return success_response(serialize_box(box, full=False))


@admin_router.post("/boxes")
def admin_store(
    name: str = Form(...),
    price: int = Form(...),
    description: str | None = Form(None),
    status: int = Form(1),
    sale_price: int | None = Form(None),
    date_on_sale_from: str | None = Form(None),
    date_on_sale_to: str | None = Form(None),
    items_json: str = Form(...),
    image: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_admin),
):
    err = _validate_pricing(price, sale_price)
    if err:
        return error_response({"price": [err]}, 422)
    rows, err = _parse_items(items_json, db)
    if err:
        return error_response({"items": [err]}, 422)

    box = Box(
        name=name.strip(), slug=make_unique_box_slug(db, name), description=description,
        status=status, price=price, sale_price=sale_price or 0,
        date_on_sale_from=_dt(date_on_sale_from), date_on_sale_to=_dt(date_on_sale_to),
        image=save_upload(image, IMAGE_SUBDIR) if image is not None and image.filename else None,
    )
    db.add(box)
    db.flush()
    for pos, (pid, qty) in enumerate(rows):
        db.add(BoxItem(box_id=box.id, product_id=pid, quantity=qty, position=pos))
    db.commit()
    box = _box_query(db).filter(Box.id == box.id).first()
    return success_response(serialize_box(box, full=False), 201)


@admin_router.put("/boxes/{box_id}")
@admin_router.post("/boxes/{box_id}")
def admin_update(
    box_id: int,
    name: str = Form(...),
    price: int = Form(...),
    description: str | None = Form(None),
    status: int = Form(1),
    sale_price: int | None = Form(None),
    date_on_sale_from: str | None = Form(None),
    date_on_sale_to: str | None = Form(None),
    items_json: str = Form(...),
    image: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_admin),
):
    box = _box_query(db).filter(Box.id == box_id).first()
    if box is None:
        return error_response("باکس پیدا نشد", 404)
    err = _validate_pricing(price, sale_price)
    if err:
        return error_response({"price": [err]}, 422)
    rows, err = _parse_items(items_json, db)
    if err:
        return error_response({"items": [err]}, 422)

    if name.strip() != box.name:
        box.slug = make_unique_box_slug(db, name, exclude_id=box.id)
    box.name = name.strip()
    box.description = description
    box.status = status
    box.price = price
    box.sale_price = sale_price or 0
    box.date_on_sale_from = _dt(date_on_sale_from)
    box.date_on_sale_to = _dt(date_on_sale_to)
    if image is not None and image.filename:
        old = box.image
        box.image = save_upload(image, IMAGE_SUBDIR)
        if old:
            delete_upload(old, IMAGE_SUBDIR)

    box.items.clear()
    db.flush()
    for pos, (pid, qty) in enumerate(rows):
        box.items.append(BoxItem(product_id=pid, quantity=qty, position=pos))
    db.commit()
    box = _box_query(db).filter(Box.id == box_id).first()
    return success_response(serialize_box(box, full=False))


@admin_router.patch("/boxes/{box_id}/toggle")
def admin_toggle(box_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_admin)):
    box = db.query(Box).filter(Box.id == box_id, Box.deleted_at.is_(None)).first()
    if box is None:
        return error_response("باکس پیدا نشد", 404)
    box.status = 0 if box.status == 1 else 1
    db.commit()
    return success_response({"id": box.id, "status_value": box.status})


@admin_router.delete("/boxes/{box_id}")
def admin_destroy(box_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_admin)):
    box = db.query(Box).filter(Box.id == box_id, Box.deleted_at.is_(None)).first()
    if box is None:
        return error_response("باکس پیدا نشد", 404)
    box.deleted_at = datetime.utcnow()
    db.commit()
    return success_response({"deleted": True})
