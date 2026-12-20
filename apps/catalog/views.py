from django.db.models import Q
from django.db.models import Count, Max, Sum
from django.http import HttpResponse
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response

from .barcode_lookup import (
    find_product_by_barcode,
    lookup_external_barcode,
    normalize_barcode,
)
from .import_excel import import_products_from_excel, preview_excel_columns
from .template_excel import build_import_template
from .models import Brand, Category, Product, ProductImage, Supplier, UnitOfMeasure
from .serializers import (
    BrandSerializer,
    CategorySerializer,
    ProductListSerializer,
    ProductSerializer,
    SupplierSerializer,
    UnitOfMeasureSerializer,
    attach_product_image,
    product_images_payload,
)


class TenantMixin:
    def get_queryset(self):
        return self.queryset.filter(tenant=self.request.user.tenant)

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.user.tenant)


class CategoryViewSet(TenantMixin, viewsets.ModelViewSet):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer

    def paginate_queryset(self, queryset):
        if self.action == "list" and self.request.query_params.get("all") == "true":
            return None
        return super().paginate_queryset(queryset)


class BrandViewSet(TenantMixin, viewsets.ModelViewSet):
    queryset = Brand.objects.filter(is_active=True)
    serializer_class = BrandSerializer

    def paginate_queryset(self, queryset):
        if self.action == "list" and self.request.query_params.get("all") == "true":
            return None
        return super().paginate_queryset(queryset)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        instance.is_active = False
        instance.save(update_fields=["is_active"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class SupplierViewSet(TenantMixin, viewsets.ModelViewSet):
    queryset = Supplier.objects.all()
    serializer_class = SupplierSerializer

    def paginate_queryset(self, queryset):
        if self.action == "list" and self.request.query_params.get("all") == "true":
            return None
        return super().paginate_queryset(queryset)


class UnitOfMeasureViewSet(TenantMixin, viewsets.ModelViewSet):
    queryset = UnitOfMeasure.objects.all()
    serializer_class = UnitOfMeasureSerializer

    def paginate_queryset(self, queryset):
        if self.action == "list" and self.request.query_params.get("all") == "true":
            return None
        return super().paginate_queryset(queryset)


class ProductViewSet(TenantMixin, viewsets.ModelViewSet):
    queryset = Product.objects.select_related(
        "category", "supplier", "unit_ref", "brand"
    ).prefetch_related(
        "barcodes", "list_prices__price_list", "images"
    )
    serializer_class = ProductSerializer

    @staticmethod
    def _external_product_payload(external: dict) -> dict:
        code = external.get("barcode", "")
        return {
            "id": None,
            "name": external.get("name", ""),
            "barcode": code,
            "barcodes": [code] if code else [],
            "price": "0.00",
            "cost_price": "0.00",
            "quantity": "0.000",
            "min_stock": "0.000",
            "unit": "dona",
            "unit_ref": None,
            "unit_is_weighable": False,
            "category": None,
            "category_name": external.get("category") or "",
            "brand": None,
            "brand_name": external.get("brand") or "",
            "image_url": external.get("image"),
            "list_prices": {},
            "is_active": True,
            "found_in_catalog": False,
            "external": True,
            "source": external.get("source", ""),
            "success": external.get("success", True),
            "suggest_create": True,
        }

    def list(self, request, *args, **kwargs):
        code = normalize_barcode(request.query_params.get("barcode", ""))
        if code:
            product = find_product_by_barcode(request.user.tenant, code)
            if product:
                data = ProductListSerializer(
                    [product], many=True, context={"request": request}
                ).data
                for item in data:
                    item["found_in_catalog"] = True
                return Response(data)

            external = lookup_external_barcode(code)
            if external:
                external["found_in_catalog"] = False
                return Response([self._external_product_payload(external)])

            return Response([])

        return super().list(request, *args, **kwargs)

    def get_serializer_class(self):
        if self.action == "list":
            return ProductListSerializer
        return ProductSerializer

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["request"] = self.request
        return ctx

    def paginate_queryset(self, queryset):
        if self.action == "list" and self.request.query_params.get("all") == "true":
            return None
        return super().paginate_queryset(queryset)

    def get_queryset(self):
        qs = super().get_queryset()
        search = self.request.query_params.get("search", "").strip()
        barcode = self.request.query_params.get("barcode", "").strip()
        category = self.request.query_params.get("category")

        if barcode:
            code = normalize_barcode(barcode)
            product = find_product_by_barcode(self.request.user.tenant, code)
            if product:
                return Product.objects.filter(pk=product.pk)
            return qs.none()
        if search:
            qs = qs.filter(
                Q(name__icontains=search)
                | Q(barcode__icontains=search)
                | Q(barcodes__code__icontains=search)
                | Q(sku__icontains=search)
            ).distinct()
        if category:
            qs = qs.filter(category_id=category)

        if self.action in ("retrieve", "update", "partial_update", "destroy"):
            return qs

        if self.action == "list":
            if self.request.query_params.get("all") == "true":
                return qs
            return qs.filter(is_active=True)
        return qs.filter(is_active=True)

    def perform_destroy(self, instance):
        """Sotuv yoki kirimda ishlatilgan mahsulot yashiriladi, qolgani o'chiriladi."""
        from apps.catalog.barcode_lookup import retire_product

        retire_product(instance)

    @action(detail=False, methods=["get"])
    def count(self, request):
        qs = Product.objects.filter(tenant=request.user.tenant)
        search = request.query_params.get("search", "").strip()
        if search:
            qs = qs.filter(
                Q(name__icontains=search)
                | Q(barcode__icontains=search)
                | Q(barcodes__code__icontains=search)
                | Q(sku__icontains=search)
            ).distinct()
        return Response({"count": qs.count()})

    @action(detail=False, methods=["get"], url_path="sync-state")
    def sync_state(self, request):
        """Yengil sinxron tekshiruv — boshqa kassalar narx/qoldiq o'zgarishini aniqlash.

        Faqat Max(updated_at) + Count — to'liq Sum/Price scan yo'q (poll tezligi uchun).
        """
        tenant = request.user.tenant
        agg = Product.objects.filter(tenant=tenant).aggregate(
            max_updated=Max("updated_at"),
            total=Count("id"),
            active_total=Count("id", filter=Q(is_active=True)),
            qty_sum=Sum("quantity"),
        )
        max_updated = agg["max_updated"]
        # qty_sum: har bir sotuv/qaytarishdan keyin revision o'zgaradi (multi-kassa)
        revision_parts = [
            max_updated.isoformat() if max_updated else "0",
            str(agg["total"] or 0),
            str(agg["active_total"] or 0),
            str(agg["qty_sum"] if agg["qty_sum"] is not None else 0),
        ]
        return Response(
            {
                "revision": ":".join(revision_parts),
                "updated_at": max_updated.isoformat() if max_updated else None,
                "product_count": agg["active_total"] or 0,
            }
        )

    @action(detail=True, methods=["get"], url_path="today-sales")
    def today_sales(self, request, pk=None):
        """Kunlik sotuvlar: chek, vaqt, miqdor, sotuvdan oldin/keyin qoldiq.

        ?date=YYYY-MM-DD — ixtiyoriy sana (default: bugun).
        Asosiy manba: SaleItem (serverda saqlangan sotuvlar).
        StockMovement — oldin/keyin qoldiq uchun.
        """
        from collections import OrderedDict
        from datetime import datetime, time
        from decimal import Decimal

        from django.db.models import Q
        from django.utils import timezone
        from django.utils.dateparse import parse_date

        from apps.catalog.models import StockMovement
        from apps.sales.models import Sale, SaleItem

        product = self.get_object()
        tenant = request.user.tenant
        today = timezone.localdate()
        day = parse_date((request.query_params.get("date") or "").strip()) or today
        start = timezone.make_aware(datetime.combine(day, time.min))
        end = timezone.make_aware(datetime.combine(day, time.max))
        current = Decimal(str(product.quantity or 0))

        OUT = {
            StockMovement.TYPE_SALE,
            StockMovement.TYPE_RETURN_CANCEL,
            StockMovement.TYPE_SUPPLIER_RETURN,
        }
        movements_from_start = list(
            StockMovement.objects.filter(
                tenant=tenant,
                product_id=product.id,
                created_at__gte=start,
            ).order_by("created_at", "id")
        )
        stock_at_day_start = current
        for m in reversed(movements_from_start):
            q = Decimal(str(m.quantity or 0))
            if m.movement_type in OUT:
                stock_at_day_start += q
            else:
                stock_at_day_start -= q

        # Harakatlar bo‘yicha sale_id → oldin/keyin
        move_meta: dict[str, dict] = {}
        running = stock_at_day_start
        for m in [x for x in movements_from_start if x.created_at <= end]:
            q = Decimal(str(m.quantity or 0))
            before = running
            if m.movement_type in OUT:
                running -= q
            else:
                running += q
            after = running
            if m.movement_type != StockMovement.TYPE_SALE or not m.reference_id:
                continue
            key = str(m.reference_id)
            row = move_meta.get(key)
            if not row:
                move_meta[key] = {
                    "quantity": q,
                    "stock_before": before,
                    "stock_after": after,
                }
            else:
                row["quantity"] += q
                row["stock_after"] = after

        # Server sotuvlari (asosiy) — offline sync ham shu yerda
        items = (
            SaleItem.objects.filter(
                sale__tenant=tenant,
                sale__status=Sale.STATUS_COMPLETED,
                product_id=product.id,
            )
            .filter(
                Q(sale__completed_at__gte=start, sale__completed_at__lte=end)
                | Q(
                    sale__completed_at__isnull=True,
                    sale__created_at__gte=start,
                    sale__created_at__lte=end,
                )
            )
            .select_related("sale")
            .only(
                "id",
                "quantity",
                "product_id",
                "sale_id",
                "sale__receipt_number",
                "sale__completed_at",
                "sale__created_at",
            )
            .order_by("sale__completed_at", "sale__created_at", "id")
        )

        sales_map: OrderedDict[str, dict] = OrderedDict()
        approx_stock = stock_at_day_start
        for it in items:
            sale = it.sale
            key = str(sale.id)
            qty = Decimal(str(it.quantity or 0))
            if qty <= 0:
                continue
            mm = move_meta.get(key) or move_meta.get(str(sale.pk))
            if mm:
                before = mm["stock_before"]
                # Harakat kam yozilgan bo'lsa ham sotilgan miqdor SaleItem dan olinadi.
                if mm["quantity"] == qty:
                    after = mm["stock_after"]
                else:
                    after = before - qty
            else:
                before = approx_stock
                after = approx_stock - qty
                approx_stock = after
            row = sales_map.get(key)
            when = sale.completed_at or sale.created_at
            if not row:
                sales_map[key] = {
                    "sale_id": key,
                    "receipt_number": sale.receipt_number,
                    "completed_at": when,
                    "quantity": qty,
                    "stock_before": before,
                    "stock_after": after,
                }
            else:
                row["quantity"] += qty
                if not mm:
                    row["stock_after"] = approx_stock

        # Faqat harakat bor, SaleItem yo‘q (eski yozuv) — qo‘shamiz
        for key, mm in move_meta.items():
            if key in sales_map:
                continue
            sales_map[key] = {
                "sale_id": key,
                "receipt_number": None,
                "completed_at": None,
                "quantity": mm["quantity"],
                "stock_before": mm["stock_before"],
                "stock_after": mm["stock_after"],
            }

        if any(r["receipt_number"] is None for r in sales_map.values()):
            missing = [k for k, r in sales_map.items() if r["receipt_number"] is None]
            for s in Sale.objects.filter(tenant=tenant, id__in=missing).only(
                "id", "receipt_number", "completed_at", "created_at"
            ):
                row = sales_map.get(str(s.id))
                if not row:
                    continue
                row["receipt_number"] = s.receipt_number
                row["completed_at"] = s.completed_at or s.created_at

        sold_today = Decimal("0")
        rows = []
        for key, row in sales_map.items():
            sold_today += Decimal(str(row["quantity"]))
            when = row.get("completed_at")
            rows.append(
                {
                    "sale_id": key,
                    "receipt_number": row.get("receipt_number"),
                    "completed_at": when.isoformat() if when else None,
                    "quantity": str(row["quantity"]),
                    "stock_before": str(row["stock_before"]),
                    "stock_after": str(row["stock_after"]),
                }
            )

        rows.sort(
            key=lambda r: r["completed_at"] or "",
            reverse=True,
        )
        return Response(
            {
                "product_id": str(product.id),
                "product_name": product.name,
                "current_stock": str(current),
                "sold_today": str(sold_today),
                "date": str(day),
                "sales": rows,
            }
        )

    @action(detail=False, methods=["get"], url_path="by_barcode")
    def by_barcode(self, request):
        code = normalize_barcode(request.query_params.get("code", ""))
        if not code:
            return Response({"detail": "Barcode kerak."}, status=400)
        product = find_product_by_barcode(request.user.tenant, code)
        if product:
            data = ProductSerializer(product, context={"request": request}).data
            data["found_in_catalog"] = True
            return Response(data)

        external = lookup_external_barcode(code)
        if external:
            payload = self._external_product_payload(external)
            payload["suggest_create"] = True
            return Response(payload)

        return Response(
            {
                "detail": "Mahsulot topilmadi.",
                "barcode": code,
                "found_in_catalog": False,
                "suggest_create": True,
            },
            status=404,
        )

    @action(detail=False, methods=["get"], url_path="import-template")
    def import_template(self, request):
        content = build_import_template(tenant=request.user.tenant)
        response = HttpResponse(
            content,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = 'attachment; filename="tezpos_mahsulot_shablon.xlsx"'
        return response

    @action(
        detail=False,
        methods=["post"],
        url_path="import-preview",
        parser_classes=[MultiPartParser, FormParser],
    )
    def import_preview(self, request):
        uploaded = request.FILES.get("file")
        if not uploaded:
            return Response({"detail": "Excel fayl yuklang."}, status=status.HTTP_400_BAD_REQUEST)

        name_lower = (uploaded.name or "").lower()
        if not name_lower.endswith((".xlsx", ".xlsm")):
            return Response(
                {"detail": "Faqat .xlsx yoki .xlsm fayllar qabul qilinadi."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            data = preview_excel_columns(uploaded, tenant=request.user.tenant)
        except Exception as exc:
            return Response(
                {"detail": f"Faylni o'qib bo'lmadi: {exc}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(data)

    @action(
        detail=False,
        methods=["post"],
        url_path="import",
        parser_classes=[MultiPartParser, FormParser],
    )
    def import_excel(self, request):
        uploaded = request.FILES.get("file")
        if not uploaded:
            return Response({"detail": "Excel fayl yuklang."}, status=status.HTTP_400_BAD_REQUEST)

        name_lower = (uploaded.name or "").lower()
        if not name_lower.endswith((".xlsx", ".xlsm")):
            return Response(
                {"detail": "Faqat .xlsx yoki .xlsm fayllar qabul qilinadi."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        column_targets = request.data.get("column_targets") or request.POST.get(
            "column_targets"
        )

        try:
            stats = import_products_from_excel(
                request.user.tenant,
                uploaded,
                column_targets=column_targets,
            )
        except Exception as exc:
            return Response(
                {"detail": f"Import xatosi: {exc}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(stats)

    @action(
        detail=True,
        methods=["post"],
        url_path="images",
        parser_classes=[MultiPartParser, FormParser],
    )
    def upload_images(self, request, pk=None):
        product = self.get_object()
        files = request.FILES.getlist("images")
        if not files:
            single = request.FILES.get("image")
            if single:
                files = [single]
        if not files:
            return Response({"detail": "Rasm fayli yuklang."}, status=status.HTTP_400_BAD_REQUEST)

        created = []
        for file in files:
            row = attach_product_image(
                product,
                file,
                is_primary=product.images.count() == 0 and len(created) == 0,
            )
            created.append(row)

        return Response(
            {
                "images": product_images_payload(product, request),
                "image_url": ProductSerializer(product, context={"request": request}).data.get(
                    "image_url"
                ),
            },
            status=status.HTTP_201_CREATED,
        )

    @action(
        detail=True,
        methods=["delete"],
        url_path=r"images/(?P<image_id>[^/.]+)",
    )
    def delete_image(self, request, pk=None, image_id=None):
        product = self.get_object()
        row = ProductImage.objects.filter(product=product, id=image_id).first()
        if not row:
            return Response({"detail": "Rasm topilmadi."}, status=status.HTTP_404_NOT_FOUND)

        was_primary = row.is_primary
        row.image.delete(save=False)
        row.delete()

        if was_primary:
            next_row = product.images.order_by("sort_order", "created_at").first()
            if next_row:
                next_row.is_primary = True
                next_row.save(update_fields=["is_primary"])
                product.image = next_row.image
                product.save(update_fields=["image", "updated_at"])
            else:
                product.image = None
                product.save(update_fields=["image", "updated_at"])

        return Response(
            {
                "images": product_images_payload(product, request),
                "image_url": ProductSerializer(product, context={"request": request}).data.get(
                    "image_url"
                ),
            }
        )

    @action(
        detail=True,
        methods=["post"],
        url_path=r"images/(?P<image_id>[^/.]+)/primary",
    )
    def set_primary_image(self, request, pk=None, image_id=None):
        product = self.get_object()
        row = ProductImage.objects.filter(product=product, id=image_id).first()
        if not row:
            return Response({"detail": "Rasm topilmadi."}, status=status.HTTP_404_NOT_FOUND)

        product.images.update(is_primary=False)
        row.is_primary = True
        row.save(update_fields=["is_primary"])
        if row.image and product.image != row.image:
            product.image = row.image
            product.save(update_fields=["image", "updated_at"])

        return Response(
            {
                "images": product_images_payload(product, request),
                "image_url": ProductSerializer(product, context={"request": request}).data.get(
                    "image_url"
                ),
            }
        )
