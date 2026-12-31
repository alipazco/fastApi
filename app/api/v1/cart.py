import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session, joinedload

from app.api.deps import get_current_user
from app.api.v1.products import _is_on_sale
from app.db.session import get_db
from app.models import Box, BoxItem, Cart, CartItem, Product, ProductColor, ProductSize, User
from app.schemas.cart import CartBoxIn, CartItemIn, CartItemUpdate
from app.services.boxes import box_final_price
from app.services.storage import image_url
from app.utils.response import success_response, error_response

router = APIRouter(prefix="/cart", tags=["cart"])

PRODUCT_IMAGE_SUBDIR = "products"


def _get_or_create_cart(db: Session, user: User) -> Cart:
    cart = (
        db.query(Cart)
        .options(
            joinedload(Cart.items).joinedload(CartItem.product),
            joinedload(Cart.items).joinedload(CartItem.color),
            joinedload(Cart.items).joinedload(CartItem.size),
            joinedload(Cart.items).joinedload(CartItem.box),
        )
        .filter(Cart.user_id == user.id)
        .first()
    )
    if cart is None:
        cart = Cart(user_id=user.id)
        db.add(cart)
        db.commit()
        db.refresh(cart)
    return cart


def _unit_price(item: CartItem) -> int:
    base = item.size.price if item.size is not None else (item.product.price or 0)
    return item.product.sale_price if _is_on_sale(item.product) else base


def _serialize_item(item: CartItem) -> dict:
    unit_price = _unit_price(item)
    return {
        "id": item.id,
        "product_id": item.product_id,
        "product_name": item.product.name,
        "product_image": image_url(item.product.primary_image, PRODUCT_IMAGE_SUBDIR),
        "product_color_id": item.product_color_id,
        "color_name": item.color.name if item.color else None,
        "color_code": item.color.color_code if item.color else None,
        "color_image": image_url(item.color.image, PRODUCT_IMAGE_SUBDIR) if item.color else None,
        "product_size_id": item.product_size_id,
        "size": item.size.size if item.size else None,
        "unit_price": unit_price,
        "quantity": item.quantity,
        "subtotal": unit_price * item.quantity,
        "in_stock": (item.size.quantity if item.size else item.product.quantity) >= item.quantity,
    }


def _box_available(box: Box | None) -> bool:
    return box is not None and box.deleted_at is None and box.status == 1


def _serialize_box_group(items: list[CartItem]) -> dict:
    box = items[0].box
    price = box_final_price(box) if box is not None else 0
    lines = [_serialize_item(i) for i in items]
    return {
        "bundle_key": items[0].bundle_key,
        "box_id": items[0].box_id,
        "name": box.name if box else "باکس",
        "slug": box.slug if box else None,
        "image": (
            (image_url(box.image, "boxes") if box and box.image else None)
            or (lines[0]["product_image"] if lines else None)
        ),
        "quantity": 1,
        "unit_price": price,
        "subtotal": price,
        "available": _box_available(box),
        "in_stock": all(l["in_stock"] for l in lines),
        "items": [
            {k: l[k] for k in ("id", "product_id", "product_name", "product_image", "color_name",
                               "color_code", "size", "quantity")}
            for l in lines
        ],
    }


def _serialize_cart(cart: Cart) -> dict:
    normal = [i for i in cart.items if not i.bundle_key]
    groups: dict[str, list[CartItem]] = {}
    for i in cart.items:
        if i.bundle_key:
            groups.setdefault(i.bundle_key, []).append(i)
    items = [_serialize_item(i) for i in normal]
    boxes = [_serialize_box_group(g) for g in groups.values()]
    return {
        "id": cart.id,
        "items": items,
        "boxes": boxes,
        "items_count": sum(i["quantity"] for i in items) + len(boxes),
        "total_amount": sum(i["subtotal"] for i in items) + sum(b["subtotal"] for b in boxes),
    }


@router.get("")
def view_cart(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    cart = _get_or_create_cart(db, current_user)
    return success_response(_serialize_cart(cart))


@router.post("/items")
def add_item(
    payload: CartItemIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if payload.quantity < 1:
        return error_response({"quantity": ["تعداد باید حداقل ۱ باشد"]}, 422)

    if payload.product_size_id is not None:
        size = db.query(ProductSize).filter(ProductSize.id == payload.product_size_id).first()
        if size is None:
            return error_response({"product_size_id": ["سایز پیدا نشد"]}, 422)
        if size.quantity < payload.quantity:
            return error_response({"quantity": ["موجودی کافی نیست"]}, 422)
    else:
        # محصول ساده (بدون سایز) - موجودی مستقیم روی خود محصوله
        product = db.query(Product).filter(Product.id == payload.product_id).first()
        if product is None:
            return error_response({"product_id": ["محصول پیدا نشد"]}, 422)
        if (product.quantity or 0) < payload.quantity:
            return error_response({"quantity": ["موجودی کافی نیست"]}, 422)

    cart = _get_or_create_cart(db, current_user)

    existing = (
        db.query(CartItem)
        .filter(
            CartItem.cart_id == cart.id,
            CartItem.product_id == payload.product_id,
            CartItem.product_color_id == payload.product_color_id,
            CartItem.product_size_id == payload.product_size_id,
            CartItem.bundle_key == "",
        )
        .first()
    )
    if existing:
        existing.quantity += payload.quantity
    else:
        db.add(
            CartItem(
                cart_id=cart.id,
                product_id=payload.product_id,
                product_color_id=payload.product_color_id,
                product_size_id=payload.product_size_id,
                quantity=payload.quantity,
            )
        )
    db.commit()

    cart = _get_or_create_cart(db, current_user)
    return success_response(_serialize_cart(cart), 201)


@router.patch("/items/{item_id}")
def update_item(
    item_id: int,
    payload: CartItemUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    cart = _get_or_create_cart(db, current_user)
    item = next((i for i in cart.items if i.id == item_id), None)
    if item is None:
        return error_response("آیتم سبد خرید پیدا نشد", 404)

    if payload.quantity < 1:
        return error_response({"quantity": ["تعداد باید حداقل ۱ باشد"]}, 422)
    if item.bundle_key:
        return error_response({"quantity": ["تعداد اقلام داخل باکس قابل تغییر نیست"]}, 422)

    item.quantity = payload.quantity
    db.commit()

    cart = _get_or_create_cart(db, current_user)
    return success_response(_serialize_cart(cart))


@router.delete("/items/{item_id}")
def remove_item(
    item_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    cart = _get_or_create_cart(db, current_user)
    item = next((i for i in cart.items if i.id == item_id), None)
    if item is None:
        return error_response("آیتم سبد خرید پیدا نشد", 404)

    # حذف یک قلم از باکس = حذف کل باکس
    targets = [i for i in cart.items if i.bundle_key == item.bundle_key] if item.bundle_key else [item]
    for t in targets:
        db.delete(t)
    db.commit()

    cart = _get_or_create_cart(db, current_user)
    return success_response(_serialize_cart(cart))


@router.post("/boxes")
def add_box(
    payload: CartBoxIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """اضافه کردن یک اسلیپرباکس: مشتری برای هر قلم رنگ/سایز خودش رو انتخاب می‌کنه."""
    box = (
        db.query(Box)
        .options(joinedload(Box.items).joinedload(BoxItem.product))
        .filter(Box.id == payload.box_id, Box.deleted_at.is_(None), Box.status == 1)
        .first()
    )
    if box is None:
        return error_response({"box_id": ["این باکس موجود نیست"]}, 422)
    box_items = [i for i in box.items if i.product is not None and i.product.deleted_at is None]
    if not box_items:
        return error_response({"box_id": ["این باکس موجود نیست"]}, 422)

    chosen = {s.box_item_id: s for s in payload.selections}
    rows: list[dict] = []
    for bi in box_items:
        product = bi.product
        has_variants = (
            db.query(ProductSize.id)
            .join(ProductColor, ProductSize.product_color_id == ProductColor.id)
            .filter(ProductColor.product_id == product.id, ProductColor.deleted_at.is_(None),
                    ProductSize.deleted_at.is_(None))
            .first()
            is not None
        )
        sel = chosen.get(bi.id)
        if has_variants:
            if sel is None or sel.product_size_id is None:
                return error_response({"selections": [f"برای «{product.name}» رنگ و سایز را انتخاب کنید"]}, 422)
            size = (
                db.query(ProductSize)
                .join(ProductColor, ProductSize.product_color_id == ProductColor.id)
                .filter(ProductSize.id == sel.product_size_id, ProductColor.product_id == product.id,
                        ProductSize.deleted_at.is_(None), ProductColor.deleted_at.is_(None))
                .first()
            )
            if size is None:
                return error_response({"selections": [f"سایز انتخاب‌شده برای «{product.name}» معتبر نیست"]}, 422)
            if size.quantity < bi.quantity:
                return error_response({"selections": [f"موجودی «{product.name}» (سایز {size.size}) کافی نیست"]}, 422)
            rows.append({"product_id": product.id, "color_id": size.product_color_id,
                         "size_id": size.id, "qty": bi.quantity})
        else:
            if (product.quantity or 0) < bi.quantity:
                return error_response({"selections": [f"موجودی «{product.name}» کافی نیست"]}, 422)
            rows.append({"product_id": product.id, "color_id": None, "size_id": None, "qty": bi.quantity})

    cart = _get_or_create_cart(db, current_user)
    key = uuid.uuid4().hex
    for r in rows:
        db.add(CartItem(
            cart_id=cart.id, product_id=r["product_id"], product_color_id=r["color_id"],
            product_size_id=r["size_id"], quantity=r["qty"], bundle_key=key, box_id=box.id,
        ))
    db.commit()

    cart = _get_or_create_cart(db, current_user)
    return success_response(_serialize_cart(cart), 201)


@router.delete("/boxes/{bundle_key}")
def remove_box(
    bundle_key: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    cart = _get_or_create_cart(db, current_user)
    targets = [i for i in cart.items if i.bundle_key == bundle_key and bundle_key]
    if not targets:
        return error_response("باکس در سبد خرید پیدا نشد", 404)
    for t in targets:
        db.delete(t)
    db.commit()

    cart = _get_or_create_cart(db, current_user)
    return success_response(_serialize_cart(cart))


@router.delete("")
def clear_cart(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    cart = _get_or_create_cart(db, current_user)
    for item in list(cart.items):
        db.delete(item)
    db.commit()
    return success_response({"data": ["cart cleared"]})