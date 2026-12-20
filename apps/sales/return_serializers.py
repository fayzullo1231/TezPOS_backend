from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import serializers

from apps.catalog.fifo import create_return_batch, stock_snapshot
from apps.catalog.models import Product

from .debt_utils import apply_customer_debt_delta, resolve_customer
from .idempotency import normalize_client_id, replay_existing
from .models import SaleReturn, SaleReturnItem


class SaleReturnItemSerializer(serializers.ModelSerializer):
    product_id = serializers.UUIDField(required=False)
    sort_order = serializers.IntegerField(required=False, default=0)

    class Meta:
        model = SaleReturnItem
        fields = [
            "id",
            "product_id",
            "product_name",
            "quantity",
            "unit_price",
            "discount",
            "total",
            "sort_order",
        ]
        read_only_fields = ["id", "product_name", "total"]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        pid = getattr(instance, "product_id", None)
        data["product_id"] = str(pid) if pid else None
        return data


class SaleReturnSerializer(serializers.ModelSerializer):
    items = SaleReturnItemSerializer(many=True)
    customer_id = serializers.UUIDField(
        write_only=True, required=False, allow_null=True
    )
    stock_updates = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = SaleReturn
        fields = [
            "id",
            "client_id",
            "customer",
            "customer_id",
            "customer_name",
            "status",
            "payment_type",
            "subtotal",
            "discount_amount",
            "total",
            "paid_amount",
            "debt_amount",
            "comment",
            "receipt_number",
            "items",
            "created_at",
            "completed_at",
            "stock_updates",
        ]
        read_only_fields = [
            "id",
            "receipt_number",
            "subtotal",
            "total",
            "created_at",
            "completed_at",
            "stock_updates",
        ]

    def get_stock_updates(self, obj):
        return getattr(obj, "_stock_updates", [])

    def create(self, validated_data):
        try:
            return self._create_return(validated_data)
        except IntegrityError:
            client_id = normalize_client_id(validated_data.get("client_id"))
            existing = SaleReturn.objects.filter(
                tenant=self.context["request"].user.tenant, client_id=client_id
            ).first()
            if not client_id or existing is None:
                raise
            return self._replay_return(existing)

    def _replay_return(self, sale_return):
        pids = list(sale_return.items.values_list("product_id", flat=True))
        sale_return._stock_updates = stock_snapshot(
            Product.objects.filter(tenant=sale_return.tenant, id__in=pids)
        )
        sale_return._idempotent_replay = True
        return sale_return

    def _create_return(self, validated_data):
        items_data = validated_data.pop("items", [])
        customer_id = validated_data.pop("customer_id", None)
        request = self.context["request"]
        tenant = request.user.tenant
        user = validated_data.pop("user", None) or request.user
        shift = validated_data.pop("shift", None)
        client_id = normalize_client_id(validated_data.get("client_id"))
        if client_id:
            validated_data["client_id"] = client_id

        with transaction.atomic():
            existing = replay_existing(SaleReturn, tenant, client_id)
            if existing:
                return self._replay_return(existing)

            customer = resolve_customer(
                tenant,
                customer=validated_data.get("customer"),
                customer_id=customer_id,
                customer_name=validated_data.get("customer_name", ""),
                create_if_missing=False,
            )
            if customer:
                validated_data["customer"] = customer

            last = (
                SaleReturn.objects.filter(tenant=tenant)
                .order_by("-receipt_number")
                .values_list("receipt_number", flat=True)
                .first()
            )
            receipt_number = (last or 0) + 1

            sale_return = SaleReturn.objects.create(
                tenant=tenant,
                user=user,
                shift=shift,
                receipt_number=receipt_number,
                **validated_data,
            )

            subtotal = Decimal("0")
            for idx, item_data in enumerate(items_data):
                product = Product.objects.select_for_update().get(
                    id=item_data["product_id"], tenant=tenant
                )
                qty = Decimal(str(item_data["quantity"]))
                unit_price = Decimal(str(item_data.get("unit_price", product.price)))
                discount = Decimal(str(item_data.get("discount", 0)))
                line_total = qty * unit_price - discount
                sort_order = item_data.get("sort_order")
                if sort_order is None:
                    sort_order = idx

                return_item = SaleReturnItem.objects.create(
                    sale_return=sale_return,
                    product=product,
                    product_name=product.name,
                    quantity=qty,
                    unit_price=unit_price,
                    discount=discount,
                    total=line_total,
                    sort_order=int(sort_order),
                )
                subtotal += line_total

                if sale_return.status == SaleReturn.STATUS_COMPLETED:
                    create_return_batch(
                        product,
                        qty,
                        return_item=return_item,
                        unit_cost=product.cost_price,
                        reference_id=sale_return.id,
                    )

            sale_return.subtotal = subtotal
            sale_return.discount_amount = validated_data.get(
                "discount_amount", Decimal("0")
            )
            sale_return.total = subtotal - sale_return.discount_amount
            paid = validated_data.get("paid_amount")
            if paid is not None:
                sale_return.paid_amount = Decimal(str(paid))
                sale_return.debt_amount = max(
                    Decimal("0"), sale_return.total - sale_return.paid_amount
                )
            elif sale_return.payment_type == SaleReturn.PAYMENT_CREDIT:
                sale_return.paid_amount = Decimal("0")
                sale_return.debt_amount = sale_return.total
            else:
                sale_return.paid_amount = sale_return.total
                sale_return.debt_amount = Decimal("0")
            if sale_return.status == SaleReturn.STATUS_COMPLETED:
                sale_return.completed_at = timezone.now()
                sale_return.synced_at = timezone.now()
            sale_return.save()

            # Qarzga olingan tovar qaytarilsa — qoldiqdan ayiriladi
            if (
                sale_return.status == SaleReturn.STATUS_COMPLETED
                and sale_return.debt_amount
                and sale_return.debt_amount > 0
            ):
                if not sale_return.customer_id:
                    customer = resolve_customer(
                        tenant,
                        customer_name=sale_return.customer_name,
                        create_if_missing=False,
                    )
                    if customer:
                        sale_return.customer = customer
                        sale_return.save(update_fields=["customer"])
                if sale_return.customer_id:
                    apply_customer_debt_delta(
                        sale_return.customer, -sale_return.debt_amount
                    )

            if sale_return.status == SaleReturn.STATUS_COMPLETED:
                pids = [row["product_id"] for row in items_data]
                products = Product.objects.filter(tenant=tenant, id__in=pids)
                sale_return._stock_updates = stock_snapshot(products)

        return sale_return


class SaleReturnListSerializer(serializers.ModelSerializer):
    items_count = serializers.IntegerField(source="items.count", read_only=True)

    class Meta:
        model = SaleReturn
        fields = [
            "id",
            "receipt_number",
            "customer_name",
            "subtotal",
            "discount_amount",
            "total",
            "paid_amount",
            "debt_amount",
            "status",
            "payment_type",
            "comment",
            "items_count",
            "synced_at",
            "created_at",
            "completed_at",
        ]
