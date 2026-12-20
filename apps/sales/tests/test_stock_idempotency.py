"""Sotuv, qaytarish va kirim qayta so'rovda qoldiqni ikki marta o'zgartirmasin."""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import Tenant
from apps.catalog.fifo import create_batch
from apps.catalog.models import Product, StockBatch, StockMovement, StockReceipt
from apps.sales.models import Sale, SaleReturn


User = get_user_model()


def _dec(value):
    return Decimal(str(value))


class StockIdempotencyTests(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(
            server_name="stock-idem", display_name="Stock Idem", is_active=True
        )
        self.user = User.objects.create_user(
            username="stock_cashier",
            password="x",
            tenant=self.tenant,
            role="cashier",
        )
        self.user.refresh_from_db()
        self.client = APIClient()
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Token {self.user.api_token}",
            HTTP_X_SERVER_NAME="stock-idem",
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Fanta",
            barcode="8600000000003",
            price=_dec("5000"),
            cost_price=_dec("3000"),
            quantity=_dec("0"),
        )
        create_batch(
            self.product,
            _dec("100.375"),
            _dec("3000"),
            source_type=StockBatch.SOURCE_OPENING,
        )
        self.product.refresh_from_db()

    def _sale(self, client_id, qty="1"):
        return self.client.post(
            "/api/sales/",
            {
                "client_id": client_id,
                "payment_type": "cash",
                "status": "completed",
                "items": [
                    {
                        "product_id": str(self.product.id),
                        "quantity": qty,
                        "unit_price": "5000",
                    }
                ],
            },
            format="json",
        )

    def test_duplicate_sale_keeps_one_receipt(self):
        first = self._sale("sale-same")
        second = self._sale("sale-same")
        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(second.status_code, 200, second.data)
        self.assertEqual(first.data["id"], second.data["id"])
        self.assertEqual(Sale.objects.filter(tenant=self.tenant).count(), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, _dec("99.375"))

    def test_duplicate_return_and_receipt(self):
        sold = self._sale("sale-for-return")
        self.assertEqual(sold.status_code, 201, sold.data)
        payload = {
            "client_id": "return-same",
            "payment_type": "cash",
            "status": "completed",
            "items": [
                {
                    "product_id": str(self.product.id),
                    "quantity": "1",
                    "unit_price": "5000",
                }
            ],
        }
        first = self.client.post("/api/sales/returns/", payload, format="json")
        second = self.client.post("/api/sales/returns/", payload, format="json")
        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(second.status_code, 200, second.data)
        self.assertEqual(SaleReturn.objects.filter(tenant=self.tenant).count(), 1)

        receipt = {
            "client_id": "receipt-same",
            "warehouse": "Asosiy",
            "items": [
                {
                    "product_id": str(self.product.id),
                    "quantity": "2.5",
                    "cost_price": "3000",
                }
            ],
        }
        r1 = self.client.post("/api/catalog/stock-receipts/", receipt, format="json")
        r2 = self.client.post("/api/catalog/stock-receipts/", receipt, format="json")
        self.assertEqual(r1.status_code, 201, r1.data)
        self.assertEqual(r2.status_code, 200, r2.data)
        self.assertEqual(StockReceipt.objects.filter(tenant=self.tenant).count(), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, _dec("102.875"))

    def test_online_oversell_goes_negative_and_keeps_decreasing(self):
        self.product.quantity = _dec("2")
        self.product.save(update_fields=["quantity"])
        first = self._sale("sale-over", qty="4")
        self.assertEqual(first.status_code, 201, first.data)
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, _dec("-2"))

        second = self._sale("sale-over-again", qty="3")
        self.assertEqual(second.status_code, 201, second.data)
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, _dec("-5"))

        sold = self._sale("sale-report", qty="1.125")
        self.assertEqual(sold.status_code, 201, sold.data)
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, _dec("-6.125"))
        report = self.client.get(f"/api/catalog/products/{self.product.id}/today-sales/")
        self.assertEqual(report.status_code, 200, report.data)
        self.assertEqual(_dec(report.data["sold_today"]), _dec("8.125"))
        moved = sum(
            (
                row.quantity
                for row in StockMovement.objects.filter(
                    product=self.product, movement_type=StockMovement.TYPE_SALE
                )
            ),
            _dec("0"),
        )
        self.assertEqual(moved, _dec("8.125"))

    def test_sync_oversell_logs_full_quantity(self):
        response = self.client.post(
            "/api/sales/sync/",
            [
                {
                    "client_id": "offline-over",
                    "payment_type": "cash",
                    "status": "completed",
                    "items": [
                        {
                            "product_id": str(self.product.id),
                            "quantity": "105",
                            "unit_price": "5000",
                        }
                    ],
                }
            ],
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["failed"], [])
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, _dec("-4.625"))
        moved = sum(
            (
                row.quantity
                for row in StockMovement.objects.filter(
                    product=self.product,
                    movement_type=StockMovement.TYPE_SALE,
                    reference_id=Sale.objects.get(client_id="offline-over").id,
                )
            ),
            _dec("0"),
        )
        self.assertEqual(moved, _dec("105"))
