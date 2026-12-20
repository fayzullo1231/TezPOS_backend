from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0016_stockreceipt_payment_bonus"),
    ]

    operations = [
        migrations.AddField(
            model_name="stockreceipt",
            name="client_id",
            field=models.CharField(blank=True, db_index=True, max_length=64),
        ),
        migrations.AddConstraint(
            model_name="stockreceipt",
            constraint=models.UniqueConstraint(
                condition=~models.Q(client_id=""),
                fields=("tenant", "client_id"),
                name="receipt_tenant_client_id_uniq",
            ),
        ),
    ]
