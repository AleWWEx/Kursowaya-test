"""
10 серверных тестов — сценарии совпадают с таблицей «Server» в tools/fill_three_test_tables.py
"""
from __future__ import annotations

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from apps.salon.models import Appointment, Service
from apps.salon.tests._helpers import bearer_client, future_start, seed_roles, seed_service, seed_statuses, unique_email

User = get_user_model()


class ServerReportTenTests(TestCase):
    """Ровно 10 проверок API (отчёт: серверная часть)."""

    def setUp(self):
        self.client = APIClient()
        self.client_r, self.master_r, self.admin_r = seed_roles()
        self.statuses = seed_statuses()
        self.service = seed_service()
        self.master = User.objects.create_user(
            username=f"m_{unique_email('m')}",
            email=unique_email("master"),
            password="passwordpass1",
            full_name="Мастер Тестовый Тестович",
            role=self.master_r,
        )
        self.admin = User.objects.create_superuser(
            username="superadmin",
            email=unique_email("adm"),
            password="passwordpass1",
            full_name="Админ Админович",
        )

    def test_01_register_client_201_hashed_password(self):
        email = unique_email("reg")
        payload = {
            "full_name": "Иванов Иван Иванович",
            "email": email,
            "password": "secretpass1",
        }
        r = self.client.post("/api/auth/register/", payload, format="json")
        self.assertEqual(r.status_code, status.HTTP_201_CREATED)
        u = User.objects.get(email__iexact=email)
        self.assertEqual((u.role.role_name or "").lower(), "client")
        self.assertTrue(u.check_password("secretpass1"))

    def test_02_register_short_password_400(self):
        email = unique_email("short")
        r = self.client.post(
            "/api/auth/register/",
            {
                "full_name": "Петров Пётр Петрович",
                "email": email,
                "password": "short1",
            },
            format="json",
        )
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("password", r.data)
        self.assertFalse(User.objects.filter(email__iexact=email).exists())

    def test_03_login_returns_jwt_and_user(self):
        email = unique_email("login")
        User.objects.create_user(
            username=email,
            email=email,
            password="passwordpass1",
            full_name="Сидоров Сидор Сидорович",
            role=self.client_r,
        )
        r = self.client.post(
            "/api/auth/login/",
            {"username": email, "password": "passwordpass1"},
            format="json",
        )
        self.assertEqual(r.status_code, status.HTTP_200_OK)
        self.assertIn("access", r.data)
        self.assertIn("refresh", r.data)
        self.assertEqual((r.data.get("user") or {}).get("email"), email.lower())

    def test_04_profile_without_token_401(self):
        r = self.client.get("/api/auth/profile/")
        self.assertEqual(r.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_05_services_list_public_200(self):
        r = self.client.get("/api/services/")
        self.assertEqual(r.status_code, status.HTTP_200_OK)
        self.assertIsInstance(r.data, list)
        self.assertGreaterEqual(len(r.data), 1)
        row = next(x for x in r.data if x["id"] == self.service.id)
        for key in ("id", "service_name", "price", "category"):
            self.assertIn(key, row)

    def test_06_create_service_as_client_forbidden(self):
        u = User.objects.create_user(
            username=unique_email("c"),
            email=unique_email("c"),
            password="passwordpass1",
            full_name="Клиент Клиент Клиентович",
            role=self.client_r,
        )
        c = bearer_client(u)
        r = c.post(
            "/api/services/",
            {
                "service_name": "Несуществующая услуга",
                "duration_minutes": 30,
                "price": "500.00",
                "category": "Тест",
            },
            format="json",
        )
        self.assertEqual(r.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(Service.objects.filter(service_name="Несуществующая услуга").exists())

    def test_07_appointment_start_in_past_400(self):
        u = User.objects.create_user(
            username=unique_email("past"),
            email=unique_email("past"),
            password="passwordpass1",
            full_name="Прошлое Время Тестович",
            role=self.client_r,
        )
        c = bearer_client(u)
        past = (timezone.now() - timedelta(days=1)).replace(second=0, microsecond=0)
        r = c.post(
            "/api/appointments/",
            {
                "master_id": self.master.id,
                "service_id": self.service.id,
                "status_id": self.statuses["pending"].id,
                "start_datetime": past.isoformat(),
            },
            format="json",
        )
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("start_datetime", r.data)

    def test_08_overlapping_appointments_second_400(self):
        c1 = User.objects.create_user(
            username=unique_email("a"),
            email=unique_email("a"),
            password="passwordpass1",
            full_name="Клиент А А А",
            role=self.client_r,
        )
        c2 = User.objects.create_user(
            username=unique_email("b"),
            email=unique_email("b"),
            password="passwordpass1",
            full_name="Клиент Б Б Б",
            role=self.client_r,
        )
        t0 = future_start(80)
        t1 = t0 + timedelta(minutes=30)
        p = self.statuses["pending"]
        ca, cb = bearer_client(c1), bearer_client(c2)
        r1 = ca.post(
            "/api/appointments/",
            {
                "master_id": self.master.id,
                "service_id": self.service.id,
                "status_id": p.id,
                "start_datetime": t0.isoformat(),
            },
            format="json",
        )
        self.assertEqual(r1.status_code, status.HTTP_201_CREATED)
        r2 = cb.post(
            "/api/appointments/",
            {
                "master_id": self.master.id,
                "service_id": self.service.id,
                "status_id": p.id,
                "start_datetime": t1.isoformat(),
            },
            format="json",
        )
        self.assertEqual(r2.status_code, status.HTTP_400_BAD_REQUEST)

    def test_09_client_list_only_own_appointments(self):
        c_a = User.objects.create_user(
            username=unique_email("ca"),
            email=unique_email("ca"),
            password="passwordpass1",
            full_name="Альфа Клиент Клиентович",
            role=self.client_r,
        )
        c_b = User.objects.create_user(
            username=unique_email("cb"),
            email=unique_email("cb"),
            password="passwordpass1",
            full_name="Бета Клиент Клиентович",
            role=self.client_r,
        )
        p = self.statuses["pending"]
        t_a = future_start(100)
        t_b = future_start(120)
        ap_a = Appointment.objects.create(
            client=c_a,
            master=self.master,
            service=self.service,
            status=p,
            start_datetime=t_a,
        )
        Appointment.objects.create(
            client=c_b,
            master=self.master,
            service=self.service,
            status=p,
            start_datetime=t_b,
        )
        r = bearer_client(c_a).get("/api/appointments/")
        self.assertEqual(r.status_code, status.HTTP_200_OK)
        ids = {x["id"] for x in r.data}
        self.assertIn(ap_a.id, ids)
        self.assertEqual(len([i for i in ids if i != ap_a.id]), 0)

    def test_10_admin_pay_creates_transaction_and_paid(self):
        cl = User.objects.create_user(
            username=unique_email("paycl"),
            email=unique_email("paycl"),
            password="passwordpass1",
            full_name="Платёж Клиент Клиентович",
            role=self.client_r,
        )
        p = self.statuses["pending"]
        ap = Appointment.objects.create(
            client=cl,
            master=self.master,
            service=self.service,
            status=p,
            start_datetime=future_start(140),
        )
        adm = bearer_client(self.admin)
        r = adm.post(f"/api/appointments/{ap.id}/pay/", {"amount": "100.00"}, format="json")
        self.assertEqual(r.status_code, status.HTTP_201_CREATED)
        ap.refresh_from_db()
        self.assertEqual(ap.payment_status, Appointment.PaymentStatus.PAID)
        self.assertTrue(ap.transactions.exists())
