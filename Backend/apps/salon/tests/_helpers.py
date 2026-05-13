from __future__ import annotations

import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from apps.salon.models import Service, Status
from apps.users.models import Role as UserRole

User = get_user_model()


def unique_email(prefix: str = "u") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@test.local"


def bearer_client(user) -> APIClient:
    c = APIClient()
    c.force_authenticate(user=user)
    return c


def seed_roles() -> tuple[UserRole, UserRole, UserRole]:
    client_r, _ = UserRole.objects.get_or_create(
        role_name="client",
        defaults={"role_description": "Клиент"},
    )
    master_r, _ = UserRole.objects.get_or_create(
        role_name="master",
        defaults={"role_description": "Мастер"},
    )
    admin_r, _ = UserRole.objects.get_or_create(
        role_name="admin",
        defaults={"role_description": "Администратор"},
    )
    return client_r, master_r, admin_r


def seed_statuses() -> dict[str, Status]:
    codes = [
        ("pending", "Ожидает", "active", ""),
        ("confirmed", "Подтверждена", "active", ""),
        ("completed", "Выполнена", "done", ""),
        ("cancelled", "Отменена", "cancelled", ""),
    ]
    out: dict[str, Status] = {}
    for code, name, group, color in codes:
        st, _ = Status.objects.get_or_create(
            status_code=code,
            defaults={
                "status_name": name,
                "status_group": group,
                "color_indicator": color,
            },
        )
        out[code] = st
    return out


def seed_service() -> Service:
    name = f"Услуга_{uuid.uuid4().hex[:8]}"
    return Service.objects.create(
        service_name=name,
        duration_minutes=60,
        price="1500.00",
        category="Стрижка",
    )


def future_start(hours: float = 72):
    dt = timezone.now() + timedelta(hours=hours)
    return dt.replace(second=0, microsecond=0)
