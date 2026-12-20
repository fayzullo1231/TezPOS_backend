import uuid

from django.db import models

from apps.accounts.models import Tenant


class Category(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="categories")
    name = models.CharField(max_length=200)
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="children"
    )
    sort_order = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name_plural = "Kategoriyalar"
        ordering = ["sort_order", "name"]
        unique_together = [("tenant", "name")]

    def __str__(self):
        return self.name


class Brand(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="brands")
    name = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        unique_together = [("tenant", "name")]
        verbose_name = "Brend"
        verbose_name_plural = "Brendlar"

    def __str__(self):
        return self.name


class Supplier(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="suppliers")
    name = models.CharField(max_length=200)
    phone = models.CharField(max_length=20, blank=True)
    address = models.TextField(blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class UnitOfMeasure(models.Model):
    """O'lchov birligi — tortiladigan (kg) yoki dona."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="units")
    name = models.CharField(max_length=50)
    is_weighable = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        unique_together = [("tenant", "name")]
        verbose_name = "O'lchov birligi"
        verbose_name_plural = "O'lchov birliklari"

    def __str__(self):
        return self.name


class Product(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="products")
    name = models.CharField(max_length=300)
    barcode = models.CharField(max_length=64, blank=True, db_index=True)
    sku = models.CharField(max_length=64, blank=True)
    price = models.DecimalField(max_digits=14, decimal_places=2)
    cost_price = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    quantity = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    min_stock = models.DecimalField(
        max_digits=14,
        decimal_places=3,
        default=0,
        help_text="Shu qiymatga yetganda kam qoldiq ogohlantiriladi",
    )
    unit = models.CharField(max_length=20, default="dona")
    unit_ref = models.ForeignKey(
        UnitOfMeasure,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="products",
    )
    category = models.ForeignKey(
        Category, null=True, blank=True, on_delete=models.SET_NULL, related_name="products"
    )
    brand = models.ForeignKey(
        Brand, null=True, blank=True, on_delete=models.SET_NULL, related_name="products"
    )
    supplier = models.ForeignKey(
        Supplier, null=True, blank=True, on_delete=models.SET_NULL, related_name="products"
    )
    image = models.ImageField(upload_to="products/%Y/%m/", blank=True, null=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        indexes = [
            models.Index(fields=["tenant", "barcode"]),
            models.Index(fields=["tenant", "name"]),
            models.Index(fields=["tenant", "is_active"]),
            models.Index(fields=["tenant", "updated_at"]),
            models.Index(fields=["tenant", "category"]),
        ]

    def __str__(self):
        return self.name

    def sync_primary_barcode(self):
        first = self.barcodes.order_by("created_at").values_list("code", flat=True).first()
        primary = first or ""
        if self.barcode != primary:
            self.barcode = primary
            self.save(update_fields=["barcode", "updated_at"])


class ProductBarcode(models.Model):
    """Bitta mahsulotda cheksiz shtrix kod."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="product_barcodes")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="barcodes")
    code = models.CharField(max_length=64, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        unique_together = [("tenant", "code")]
        indexes = [models.Index(fields=["tenant", "code"])]

    def __str__(self):
        return self.code


class ProductImage(models.Model):
    """Mahsulot rasmlari — bitta mahsulotda cheksiz."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="product_images")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="images")
    image = models.ImageField(upload_to="products/%Y/%m/")
    sort_order = models.IntegerField(default=0)
    is_primary = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sort_order", "created_at"]
        verbose_name = "Mahsulot rasmi"
        verbose_name_plural = "Mahsulot rasmlari"


class PriceList(models.Model):
    """Narxlar ro'yxati — kirim va sotuvda tanlanadi."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="price_lists")
    name = models.CharField(max_length=120)
    is_selling = models.BooleanField(
        default=False,
        help_text="Mahsulotning asosiy sotuv narxi (product.price)",
    )
    sort_order = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sort_order", "name"]
        unique_together = [("tenant", "name")]
        verbose_name = "Narxlar ro'yxati"
        verbose_name_plural = "Narxlar ro'yxatlari"

    def __str__(self):
        return self.name


class ProductPrice(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="product_prices")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="list_prices")
    price_list = models.ForeignKey(PriceList, on_delete=models.CASCADE, related_name="product_prices")
    price = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    class Meta:
        unique_together = [("product", "price_list")]
        verbose_name = "Mahsulot narxi"
        verbose_name_plural = "Mahsulot narxlari"


class StockReceipt(models.Model):
    """Kirim qilish cheki."""

    STATUS_DRAFT = "draft"
    STATUS_COMPLETED = "completed"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "Qoralama"),
        (STATUS_COMPLETED, "Yakunlangan"),
    ]

    PAYMENT_CASH = "cash"
    PAYMENT_CREDIT = "credit"
    PAYMENT_BONUS = "bonus"
    PAYMENT_CHOICES = [
        (PAYMENT_CASH, "Naqd"),
        (PAYMENT_CREDIT, "Qarzga"),
        (PAYMENT_BONUS, "Bonus"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="stock_receipts")
    user = models.ForeignKey(
        "accounts.User", null=True, on_delete=models.SET_NULL, related_name="stock_receipts"
    )
    supplier = models.ForeignKey(
        Supplier, null=True, blank=True, on_delete=models.SET_NULL, related_name="stock_receipts"
    )
    supplier_name = models.CharField(max_length=200, blank=True)
    warehouse = models.CharField(max_length=120, default="Asosiy")
    currency = models.CharField(max_length=10, default="SUM")
    receipt_number = models.PositiveIntegerField(default=0, db_index=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_COMPLETED)
    payment_type = models.CharField(
        max_length=20, choices=PAYMENT_CHOICES, default=PAYMENT_CASH, db_index=True
    )
    price_list_ids = models.JSONField(default=list, blank=True)
    include_selling_price = models.BooleanField(default=True)
    total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    client_id = models.CharField(max_length=64, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Kirim cheki"
        verbose_name_plural = "Kirim cheklari"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "client_id"],
                condition=~models.Q(client_id=""),
                name="receipt_tenant_client_id_uniq",
            ),
        ]


class StockReceiptItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    receipt = models.ForeignKey(
        StockReceipt, on_delete=models.CASCADE, related_name="items"
    )
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="stock_receipt_items")
    product_name = models.CharField(max_length=300)
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    cost_price = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    sale_price = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    list_prices = models.JSONField(default=dict, blank=True)
    line_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    class Meta:
        verbose_name = "Kirim qatori"
        verbose_name_plural = "Kirim qatorlari"


class SupplierReturn(models.Model):
    """Yetkazib beruvchiga qaytarish — ombordan chiqim (qoldiq kamayadi)."""

    STATUS_COMPLETED = "completed"
    STATUS_CHOICES = [(STATUS_COMPLETED, "Yakunlangan")]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="supplier_returns")
    user = models.ForeignKey(
        "accounts.User", null=True, on_delete=models.SET_NULL, related_name="supplier_returns"
    )
    shift = models.ForeignKey(
        "accounts.Shift", null=True, blank=True, on_delete=models.SET_NULL, related_name="supplier_returns"
    )
    supplier = models.ForeignKey(
        Supplier, null=True, blank=True, on_delete=models.SET_NULL, related_name="supplier_returns"
    )
    supplier_name = models.CharField(max_length=200, blank=True)
    return_number = models.PositiveIntegerField(default=0, db_index=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_COMPLETED)
    total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Yetkazib beruvchiga qaytarish"
        verbose_name_plural = "Yetkazib beruvchiga qaytarishlar"


class SupplierReturnItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    supplier_return = models.ForeignKey(
        SupplierReturn, on_delete=models.CASCADE, related_name="items"
    )
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="supplier_return_items")
    product_name = models.CharField(max_length=300)
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    cost_price = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    line_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    class Meta:
        verbose_name = "Qaytarish qatori"
        verbose_name_plural = "Qaytarish qatorlari"


class StockAudit(models.Model):
    """Reviziya cheki."""

    STATUS_COMPLETED = "completed"
    STATUS_CHOICES = [(STATUS_COMPLETED, "Yakunlangan")]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="stock_audits")
    user = models.ForeignKey(
        "accounts.User", null=True, on_delete=models.SET_NULL, related_name="stock_audits"
    )
    warehouse = models.CharField(max_length=120, default="Asosiy")
    currency = models.CharField(max_length=10, default="SUM")
    audit_number = models.PositiveIntegerField(default=0, db_index=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_COMPLETED)
    price_list_ids = models.JSONField(default=list, blank=True)
    include_selling_price = models.BooleanField(default=False)
    include_stock = models.BooleanField(default=True)
    include_cost_price = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Reviziya cheki"
        verbose_name_plural = "Reviziya cheklari"


class StockAuditItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    audit = models.ForeignKey(StockAudit, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="stock_audit_items")
    product_name = models.CharField(max_length=300)
    quantity_before = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    quantity_after = models.DecimalField(max_digits=14, decimal_places=3, null=True, blank=True)
    cost_price = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    sale_price = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    list_prices = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name = "Reviziya qatori"
        verbose_name_plural = "Reviziya qatorlari"


class StockBatch(models.Model):
    """FIFO partiya — haqiqiy qoldiq manbai (qty_remaining)."""

    SOURCE_OPENING = "opening"
    SOURCE_RECEIPT = "receipt"
    SOURCE_RETURN = "return"
    SOURCE_AUDIT = "audit"
    SOURCE_ADJUSTMENT = "adjustment"
    SOURCE_CHOICES = [
        (SOURCE_OPENING, "Boshlang'ich"),
        (SOURCE_RECEIPT, "Kirim"),
        (SOURCE_RETURN, "Qaytarish"),
        (SOURCE_AUDIT, "Reviziya"),
        (SOURCE_ADJUSTMENT, "Tuzatish"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="stock_batches")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="stock_batches")
    batch_number = models.PositiveIntegerField(db_index=True)
    qty_received = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    qty_remaining = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    unit_cost = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    received_at = models.DateTimeField(db_index=True)
    source_type = models.CharField(max_length=20, choices=SOURCE_CHOICES, default=SOURCE_RECEIPT)
    source_id = models.UUIDField(null=True, blank=True)
    receipt_item = models.OneToOneField(
        StockReceiptItem,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="batch",
    )
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["received_at", "batch_number", "created_at"]
        verbose_name = "Ombor partiyasi"
        verbose_name_plural = "Ombor partiyalari"
        indexes = [
            models.Index(fields=["tenant", "product", "received_at"]),
            models.Index(fields=["product", "qty_remaining"]),
        ]

    def __str__(self):
        return f"#{self.batch_number} {self.product_id} qoldiq={self.qty_remaining}"


class StockMovement(models.Model):
    """Ombor harakati tarixi — KIRIM / SOTUV / RETURN / BEKOR."""

    TYPE_OPENING = "opening"
    TYPE_RECEIPT = "receipt"
    TYPE_SALE = "sale"
    TYPE_RETURN = "return"
    TYPE_SALE_CANCEL = "sale_cancel"
    TYPE_RETURN_CANCEL = "return_cancel"
    TYPE_AUDIT = "audit"
    TYPE_ADJUSTMENT = "adjustment"
    TYPE_SUPPLIER_RETURN = "supp_return"
    TYPE_CHOICES = [
        (TYPE_OPENING, "Boshlang'ich"),
        (TYPE_RECEIPT, "Kirim"),
        (TYPE_SALE, "Sotuv"),
        (TYPE_RETURN, "Qaytarish"),
        (TYPE_SALE_CANCEL, "Sotuv bekor"),
        (TYPE_RETURN_CANCEL, "Qaytarish bekor"),
        (TYPE_AUDIT, "Reviziya"),
        (TYPE_ADJUSTMENT, "Tuzatish"),
        (TYPE_SUPPLIER_RETURN, "Yetkazib beruvchiga qaytarish"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="stock_movements")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="stock_movements")
    batch = models.ForeignKey(
        StockBatch, null=True, blank=True, on_delete=models.SET_NULL, related_name="movements"
    )
    movement_type = models.CharField(max_length=20, choices=TYPE_CHOICES)
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    unit_cost = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    reference_type = models.CharField(max_length=40, blank=True)
    reference_id = models.UUIDField(null=True, blank=True)
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Ombor harakati"
        verbose_name_plural = "Ombor harakatlari"
        indexes = [
            models.Index(fields=["tenant", "product", "-created_at"]),
            models.Index(fields=["reference_type", "reference_id"]),
        ]
