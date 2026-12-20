"""Bir xil client_id bilan qayta kelgan so'rov yangi hujjat yaratmasin."""

from __future__ import annotations


def normalize_client_id(value) -> str:
    return str(value or "").strip()[:64]


def replay_existing(model, tenant, client_id: str):
    client_id = normalize_client_id(client_id)
    if not client_id:
        return None
    return (
        model.objects.select_for_update()
        .filter(tenant=tenant, client_id=client_id)
        .order_by("created_at", "id")
        .first()
    )
