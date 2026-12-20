"""FIFO partiya ombori.

Product.quantity — haqiqiy qoldiq (minus bo'lishi mumkin): sotuv aynan sotilgan
miqdorni ayiradi, kirim/qaytarish qo'shadi. StockBatch.qty_remaining — tannarx
(FIFO) uchun; minus holatda keyingi kirim avval overdraftni yopadi.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Iterable

from django.db import transaction
from django.db.models import Max, Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .models import Product, StockBatch, StockMovement


ZERO = Decimal("0")
Q3 = Decimal("0.001")


class InsufficientStockError(Exception):
    def __init__(self, product: Product, available: Decimal, requested: Decimal):
        self.product = product
        self.available = available
        self.requested = requested
        name = getattr(product, "name", "") or "Mahsulot"
        super().__init__(
            f"Omborda yetarli mahsulot mavjud emas.\n"
            f"Mahsulot: {name}\n"
            f"Mavjud: {available} dona\n"
            f"So'ralgan: {requested} dona"
        )

    def as_validation_error(self) -> ValidationError:
        return ValidationError(
            {
                "detail": str(self),
                "code": "insufficient_stock",
                "product_id": str(self.product.id),
                "product_name": self.product.name,
                "available": str(self.available),
                "requested": str(self.requested),
            }
        )


def _d(value) -> Decimal:
    if value is None:
        return ZERO
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def batch_remaining_sum(product: Product) -> Decimal:
    total = (
        StockBatch.objects.filter(product_id=product.pk, qty_remaining__gt=0).aggregate(
            s=Sum("qty_remaining")
        )["s"]
    )
    return _d(total)


def sync_product_quantity(
    product: Product,
    *,
    also_cost_from_newest: bool = False,
    preserve_overdraft: bool = True,
) -> Decimal:
    """Product.quantity = SUM(aktiv partiya qoldiqlari).

    preserve_overdraft=True: quantity < batch sum bo'lsa (minus sotuv),
    sync overdraftni o'chirmaydi — aks holda kirim -2+72 → 72 bo'lib ketadi.
    """
    total = batch_remaining_sum(product)
    current = _d(product.quantity)
    update_fields = ["updated_at"]
    if preserve_overdraft and current < total:
        pass
    else:
        product.quantity = total
        update_fields.append("quantity")
    if also_cost_from_newest:
        newest = (
            StockBatch.objects.filter(product_id=product.pk, qty_remaining__gt=0)
            .order_by("-received_at", "-batch_number")
            .only("unit_cost")
            .first()
        )
        if newest is not None:
            product.cost_price = newest.unit_cost
            update_fields.append("cost_price")
    product.save(update_fields=update_fields)
    return _d(product.quantity)


def next_batch_number(tenant_id) -> int:
    last = (
        StockBatch.objects.filter(tenant_id=tenant_id)
        .aggregate(m=Max("batch_number"))["m"]
        or 0
    )
    return int(last) + 1


def _log_movement(
    *,
    tenant,
    product: Product,
    batch: StockBatch | None,
    movement_type: str,
    quantity: Decimal,
    unit_cost: Decimal,
    reference_type: str = "",
    reference_id=None,
    note: str = "",
) -> StockMovement:
    return StockMovement.objects.create(
        tenant=tenant,
        product=product,
        batch=batch,
        movement_type=movement_type,
        quantity=quantity,
        unit_cost=unit_cost,
        reference_type=reference_type or "",
        reference_id=reference_id,
        note=note or "",
    )


@transaction.atomic
def create_batch(
    product: Product,
    quantity: Decimal,
    unit_cost: Decimal,
    *,
    source_type: str,
    source_id=None,
    receipt_item=None,
    received_at=None,
    note: str = "",
    set_product_cost: bool = False,
    absorb_overdraft: bool = True,
) -> StockBatch:
    """Yangi kirim/qaytarish/reviziya partiyasi. Eski partiyalar o'zgarmaydi."""
    qty = _d(quantity)
    cost = _d(unit_cost)
    if qty <= ZERO:
        raise ValidationError({"quantity": "Miqdor 0 dan katta bo'lishi kerak."})

    product = Product.objects.select_for_update().get(pk=product.pk)
    prev_qty = _d(product.quantity)
    # Minusda sotilgan dona partiyasiz ketgan — yangi partiya avval shuni yopadi,
    # aks holda keyingi sotuvda partiya yig'indisi qoldiqdan katta bo'lib qoladi.
    remaining = qty
    if absorb_overdraft and prev_qty < ZERO:
        remaining = max(ZERO, qty + prev_qty)
    batch = StockBatch.objects.create(
        tenant_id=product.tenant_id,
        product=product,
        batch_number=next_batch_number(product.tenant_id),
        qty_received=qty,
        qty_remaining=remaining,
        unit_cost=cost,
        received_at=received_at or timezone.now(),
        source_type=source_type,
        source_id=source_id,
        receipt_item=receipt_item,
        note=note or "",
    )
    move_type = {
        StockBatch.SOURCE_RECEIPT: StockMovement.TYPE_RECEIPT,
        StockBatch.SOURCE_RETURN: StockMovement.TYPE_RETURN,
        StockBatch.SOURCE_AUDIT: StockMovement.TYPE_AUDIT,
        StockBatch.SOURCE_OPENING: StockMovement.TYPE_OPENING,
        StockBatch.SOURCE_ADJUSTMENT: StockMovement.TYPE_ADJUSTMENT,
    }.get(source_type, StockMovement.TYPE_RECEIPT)

    _log_movement(
        tenant=product.tenant,
        product=product,
        batch=batch,
        movement_type=move_type,
        quantity=qty,
        unit_cost=cost,
        reference_type=source_type,
        reference_id=source_id or (receipt_item.id if receipt_item else None),
        note=note,
    )

    # Minus qoldiq saqlanadi: -2 + 72 = 70 (batch sumga sync qilinsa 72 bo'lib ketardi)
    update_fields = ["quantity", "updated_at"]
    product.quantity = prev_qty + qty
    if set_product_cost:
        product.cost_price = cost
        update_fields.append("cost_price")
    product.save(update_fields=update_fields)
    return batch


@transaction.atomic
def consume_fifo(
    product: Product,
    quantity: Decimal,
    *,
    sale_item=None,
    reference_type: str = "sale",
    reference_id=None,
    allow_negative: bool = False,
) -> list[dict]:
    """FIFO: eng eski partiyadan sarflash. SaleItemBatch yozuvlari yaratiladi."""
    from apps.sales.models import SaleItemBatch

    qty = _d(quantity)
    if qty <= ZERO:
        return []

    product = Product.objects.select_for_update().get(pk=product.pk)
    before = _d(product.quantity)
    batches = list(
        StockBatch.objects.select_for_update()
        .filter(product_id=product.pk, qty_remaining__gt=0)
        .order_by("received_at", "batch_number", "created_at")
    )
    # Kassada ko'rinadigan qoldiq — Product.quantity. allow_negative=False
    # bo'lsa sotuv shu qoldiqdan oshmaydi. Kassa sotuvi allow_negative=True:
    # qoldiq yetmasa ham ayiriladi va manfiy bo'lib kamayishda davom etadi.
    sellable = before if before > ZERO else ZERO

    if not allow_negative and qty > sellable:
        raise InsufficientStockError(product, sellable, qty)

    remaining = qty
    allocations: list[dict] = []

    for batch in batches:
        if remaining <= ZERO:
            break
        take = min(_d(batch.qty_remaining), remaining)
        if take <= ZERO:
            continue
        batch.qty_remaining = _d(batch.qty_remaining) - take
        batch.save(update_fields=["qty_remaining", "updated_at"])

        if sale_item is not None:
            SaleItemBatch.objects.create(
                sale_item=sale_item,
                batch=batch,
                quantity=take,
                unit_cost=batch.unit_cost,
            )

        _log_movement(
            tenant=product.tenant,
            product=product,
            batch=batch,
            movement_type=StockMovement.TYPE_SALE,
            quantity=take,
            unit_cost=batch.unit_cost,
            reference_type=reference_type,
            reference_id=reference_id or (sale_item.id if sale_item else None),
        )
        allocations.append(
            {
                "batch_id": str(batch.id),
                "batch_number": batch.batch_number,
                "quantity": str(take),
                "unit_cost": str(batch.unit_cost),
            }
        )
        remaining -= take

    # Partiya yetmasa ham sotilgan dona harakat jurnaliga to'liq yoziladi.
    if remaining > ZERO:
        _log_movement(
            tenant=product.tenant,
            product=product,
            batch=None,
            movement_type=StockMovement.TYPE_SALE,
            quantity=remaining,
            unit_cost=_d(product.cost_price),
            reference_type=reference_type,
            reference_id=reference_id or (sale_item.id if sale_item else None),
            note="Partiyasiz chiqim",
        )
        remaining = ZERO

    # Yakuniy qoldiq = sotuvdan oldingi qoldiq − sotilgan miqdor (partiyalar
    # yig'indisidan qayta hisoblanmaydi: 13 bo'lsa 13 sotilsa 0, 0−1 = −1).
    product.quantity = before - qty
    product.save(update_fields=["quantity", "updated_at"])
    return allocations


@transaction.atomic
def restore_sale_allocations(sale) -> None:
    """Sotuv bekor/o'chirilganda — partiyalarga qaytarish (tarixiy tannarx saqlanadi)."""
    from apps.sales.models import SaleItemBatch

    if sale.status != sale.STATUS_COMPLETED:
        return

    items = list(sale.items.select_related("product").prefetch_related("batch_allocations"))
    add_back: dict = {}

    for item in items:
        allocs = list(item.batch_allocations.select_related("batch"))
        if allocs:
            add_back[item.product_id] = add_back.get(item.product_id, ZERO) + _d(
                item.quantity
            )
            for alloc in allocs:
                batch = StockBatch.objects.select_for_update().get(pk=alloc.batch_id)
                batch.qty_remaining = _d(batch.qty_remaining) + _d(alloc.quantity)
                batch.save(update_fields=["qty_remaining", "updated_at"])
                product = Product.objects.select_for_update().get(pk=item.product_id)
                _log_movement(
                    tenant=product.tenant,
                    product=product,
                    batch=batch,
                    movement_type=StockMovement.TYPE_SALE_CANCEL,
                    quantity=_d(alloc.quantity),
                    unit_cost=alloc.unit_cost,
                    reference_type="sale",
                    reference_id=sale.id,
                )
        else:
            # Migratsiyadan oldingi sotuv — yangi adjustment partiya
            product = Product.objects.select_for_update().get(pk=item.product_id)
            create_batch(
                product,
                _d(item.quantity),
                _d(product.cost_price),
                source_type=StockBatch.SOURCE_ADJUSTMENT,
                source_id=sale.id,
                note=f"Sotuv #{sale.receipt_number} bekor (eski yozuv)",
                set_product_cost=False,
            )

    for pid, qty in add_back.items():
        product = Product.objects.select_for_update().get(pk=pid)
        product.quantity = _d(product.quantity) + qty
        product.save(update_fields=["quantity", "updated_at"])


@transaction.atomic
def create_return_batch(
    product: Product,
    quantity: Decimal,
    *,
    return_item=None,
    unit_cost: Decimal | None = None,
    reference_id=None,
) -> StockBatch:
    """Qaytarish — yangi partiya (agar asl sotuv partiyasi bog'lanmagan)."""
    from apps.sales.models import SaleReturnItemBatch

    product = Product.objects.select_for_update().get(pk=product.pk)
    cost = _d(unit_cost if unit_cost is not None else product.cost_price)
    batch = create_batch(
        product,
        _d(quantity),
        cost,
        source_type=StockBatch.SOURCE_RETURN,
        source_id=reference_id or (return_item.id if return_item else None),
        note="Qaytarish",
        set_product_cost=False,
    )
    if return_item is not None:
        SaleReturnItemBatch.objects.create(
            return_item=return_item,
            batch=batch,
            quantity=_d(quantity),
            unit_cost=cost,
        )
    return batch


@transaction.atomic
def reverse_return_batches(sale_return) -> None:
    """Qaytarish o'chirilganda — yaratilgan partiyalardan miqdorni ayirish."""
    from apps.sales.models import SaleReturnItemBatch

    if sale_return.status != sale_return.STATUS_COMPLETED:
        return

    for item in sale_return.items.all():
        allocs = list(
            SaleReturnItemBatch.objects.select_related("batch").filter(return_item=item)
        )
        product = Product.objects.select_for_update().get(pk=item.product_id)
        before = _d(product.quantity)
        if allocs:
            for alloc in allocs:
                batch = StockBatch.objects.select_for_update().get(pk=alloc.batch_id)
                take = _d(alloc.quantity)
                have = _d(batch.qty_remaining)
                if have >= take:
                    batch.qty_remaining = have - take
                    batch.save(update_fields=["qty_remaining", "updated_at"])
                    _log_movement(
                        tenant=product.tenant,
                        product=product,
                        batch=batch,
                        movement_type=StockMovement.TYPE_RETURN_CANCEL,
                        quantity=take,
                        unit_cost=alloc.unit_cost,
                        reference_type="return",
                        reference_id=sale_return.id,
                    )
                else:
                    if have > ZERO:
                        batch.qty_remaining = ZERO
                        batch.save(update_fields=["qty_remaining", "updated_at"])
                    need = take - have
                    if need > ZERO:
                        consume_fifo(
                            product,
                            need,
                            reference_type="return_cancel",
                            reference_id=sale_return.id,
                            allow_negative=True,
                        )
        else:
            # Eski qaytarish — FIFO dan ayirish
            consume_fifo(
                product,
                _d(item.quantity),
                reference_type="return_cancel",
                reference_id=sale_return.id,
                allow_negative=True,
            )
        product = Product.objects.select_for_update().get(pk=item.product_id)
        product.quantity = before - _d(item.quantity)
        product.save(update_fields=["quantity", "updated_at"])


@transaction.atomic
def set_stock_absolute(
    product: Product,
    target_qty: Decimal,
    *,
    unit_cost: Decimal | None = None,
    audit_item=None,
) -> Decimal:
    """Reviziya: qoldiqni aniq qiymatga keltirish (partiyalar orqali)."""
    product = Product.objects.select_for_update().get(pk=product.pk)
    target = _d(target_qty)

    current = batch_remaining_sum(product)
    cost = _d(unit_cost if unit_cost is not None else product.cost_price)

    # Manfiy qoldiqdagi mahsulotni reviziya qilish mumkin: partiyalar nolga
    # tushadi, kassadagi qoldiq esa kiritilgan manfiy songa tenglanadi.
    if target < ZERO:
        if current > ZERO:
            consume_fifo(
                product,
                current,
                reference_type="audit",
                reference_id=audit_item.id if audit_item else None,
                allow_negative=True,
            )
        product = Product.objects.select_for_update().get(pk=product.pk)
        product.quantity = target
        product.save(update_fields=["quantity", "updated_at"])
        return target

    delta = target - current

    if delta > ZERO:
        create_batch(
            product,
            delta,
            cost,
            source_type=StockBatch.SOURCE_AUDIT,
            source_id=audit_item.id if audit_item else None,
            note="Reviziya (+)",
            set_product_cost=False,
            absorb_overdraft=False,
        )
    elif delta < ZERO:
        consume_fifo(
            product,
            -delta,
            reference_type="audit",
            reference_id=audit_item.id if audit_item else None,
            allow_negative=False,
        )

    # Reviziya aniq qiymat — minus overdraftni ham tozalaydi
    return sync_product_quantity(product, preserve_overdraft=False)


def stock_snapshot(products: Iterable[Product]) -> list[dict]:
    """Frontend cache uchun qoldiq + narxlar (DB bilan bir xil)."""
    from apps.catalog.serializers import product_list_prices_dict

    qs = products
    if hasattr(products, "prefetch_related"):
        qs = products.prefetch_related("list_prices__price_list", "barcodes")
    out = []
    for p in qs:
        out.append(
            {
                "product_id": str(p.id),
                "name": p.name,
                "stock": str(p.quantity),
                "quantity": str(p.quantity),
                "last_cost": str(p.cost_price),
                "cost_price": str(p.cost_price),
                "price": str(p.price),
                "barcode": p.barcode or "",
                "list_prices": product_list_prices_dict(p),
            }
        )
    return out
