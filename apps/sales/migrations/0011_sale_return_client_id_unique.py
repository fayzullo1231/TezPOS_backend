from django.db import migrations, models


def dedupe_client_ids(apps, schema_editor):
    for model_name in ("Sale", "SaleReturn"):
        model = apps.get_model("sales", model_name)
        seen = set()
        rows = (
            model.objects.exclude(client_id="")
            .order_by("created_at", "id")
            .values_list("id", "tenant_id", "client_id")
        )
        for pk, tenant_id, client_id in rows:
            key = (str(tenant_id), client_id)
            if key not in seen:
                seen.add(key)
                continue
            model.objects.filter(pk=pk).update(client_id=f"{client_id[:40]}-dup-{str(pk)[:8]}")


class Migration(migrations.Migration):

    dependencies = [
        ("sales", "0010_debtpayment_shift"),
    ]

    operations = [
        migrations.RunPython(dedupe_client_ids, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="sale",
            constraint=models.UniqueConstraint(
                condition=~models.Q(client_id=""),
                fields=("tenant", "client_id"),
                name="sale_tenant_client_id_uniq",
            ),
        ),
        migrations.AddConstraint(
            model_name="salereturn",
            constraint=models.UniqueConstraint(
                condition=~models.Q(client_id=""),
                fields=("tenant", "client_id"),
                name="return_tenant_client_id_uniq",
            ),
        ),
    ]
