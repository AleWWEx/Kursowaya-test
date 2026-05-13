"""
5 тестов бизнес-процессов — сценарии совпадают с таблицей «БП» в tools/fill_three_test_tables.py
"""
from __future__ import annotations

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from apps.salon.models import Appointment, AuditLog
from apps.salon.tests._helpers import bearer_client, future_start, seed_roles, seed_service, seed_statuses, unique_email

User = get_user_model()


class BusinessProcessReportFiveTests(TestCase):
    """Ровно 5 сквозных / интеграционных сценариев (отчёт: БП)."""

    def setUp(self):
        self.client = APIClient()
        self.client_r, self.master_r, _ = seed_roles()
        self.statuses = seed_statuses()
        self.service = seed_service()
        self.master = User.objects.create_user(
            username=f"m_{unique_email('mbp')}",
            email=unique_email("mbp"),
            password="passwordpass1",
            full_name="Мастер БП БПович",
            role=self.master_r,
        )
        self.admin = User.objects.create_superuser(
            username="bpadmin",
            email=unique_email("bpadm"),
            password="passwordpass1",
            full_name="Админ БП БПович",
        )

    def test_bp_01_register_login_chain_confirm_complete_pay_audit(self):
        email = unique_email("chain")
        reg = self.client.post(
            "/api/auth/register/",
            {
                "full_name": "Цепочка Тест Тестович",
                "email": email,
                "password": "passwordpass1",
            },
            format="json",
        )
        self.assertEqual(reg.status_code, status.HTTP_201_CREATED)
        tok = self.client.post(
            "/api/auth/login/",
            {"username": email, "password": "passwordpass1"},
            format="json",
        )
        self.assertEqual(tok.status_code, status.HTTP_200_OK)
        access = tok.data["access"]
        u = User.objects.get(email__iexact=email)
        cl = APIClient()
        cl.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        st = future_start(160)
        cr = cl.post(
            "/api/appointments/",
            {
                "master_id": self.master.id,
                "service_id": self.service.id,
                "status_id": self.statuses["pending"].id,
                "start_datetime": st.isoformat(),
            },
            format="json",
        )
        self.assertEqual(cr.status_code, status.HTTP_201_CREATED)
        aid = cr.data["id"]
        mcl = bearer_client(self.master)
        self.assertEqual(mcl.post(f"/api/appointments/{aid}/confirm/", {}, format="json").status_code, status.HTTP_200_OK)
        self.assertEqual(mcl.post(f"/api/appointments/{aid}/complete/", {}, format="json").status_code, status.HTTP_200_OK)
        adm = bearer_client(self.admin)
        pr = adm.post(f"/api/appointments/{aid}/pay/", {"amount": "200.00"}, format="json")
        self.assertEqual(pr.status_code, status.HTTP_201_CREATED)
        ap = Appointment.objects.get(pk=aid)
        self.assertEqual(ap.payment_status, Appointment.PaymentStatus.PAID)
        self.assertEqual(ap.status.status_code.lower(), "completed")
        types = set(
            AuditLog.objects.filter(action_object=f"appointment:{aid}").values_list("action_type", flat=True)
        )
        self.assertTrue({"created", "confirmed", "completed", "payment_created"}.issubset(types))

    def test_bp_02_double_booking_only_one_active(self):
        c1 = User.objects.create_user(
            username=unique_email("d1"),
            email=unique_email("d1"),
            password="passwordpass1",
            full_name="Дабл Один Одинович",
            role=self.client_r,
        )
        c2 = User.objects.create_user(
            username=unique_email("d2"),
            email=unique_email("d2"),
            password="passwordpass1",
            full_name="Дабл Два Дваович",
            role=self.client_r,
        )
        t0 = future_start(180)
        t1 = t0 + timedelta(minutes=30)
        p = self.statuses["pending"]
        ca, cb = bearer_client(c1), bearer_client(c2)
        self.assertEqual(
            ca.post(
                "/api/appointments/",
                {
                    "master_id": self.master.id,
                    "service_id": self.service.id,
                    "status_id": p.id,
                    "start_datetime": t0.isoformat(),
                },
                format="json",
            ).status_code,
            status.HTTP_201_CREATED,
        )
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
        active = Appointment.objects.filter(
            master=self.master,
            start_datetime__lt=t0 + timedelta(minutes=60),
            end_datetime__gt=t0,
        ).exclude(status__status_code__iexact="cancelled")
        self.assertEqual(active.count(), 1)

    def test_bp_03_client_cancel_delete_sets_cancelled_and_comment(self):
        cl = User.objects.create_user(
            username=unique_email("can"),
            email=unique_email("can"),
            password="passwordpass1",
            full_name="Отмена Клиент Клиентович",
            role=self.client_r,
        )
        ap = Appointment.objects.create(
            client=cl,
            master=self.master,
            service=self.service,
            status=self.statuses["pending"],
            start_datetime=future_start(200),
        )
        msg = "Отмена по личным обстоятельствам"
        r = bearer_client(cl).delete(f"/api/appointments/{ap.id}/", {"comment": msg}, format="json")
        self.assertEqual(r.status_code, status.HTTP_200_OK)
        ap.refresh_from_db()
        self.assertEqual(ap.status.status_code.lower(), "cancelled")
        self.assertIn(msg, ap.comment or "")

    def test_bp_04_client_b_cannot_access_client_a_appointment(self):
        c_a = User.objects.create_user(
            username=unique_email("ra"),
            email=unique_email("ra"),
            password="passwordpass1",
            full_name="А РБАК АА",
            role=self.client_r,
        )
        c_b = User.objects.create_user(
            username=unique_email("rb"),
            email=unique_email("rb"),
            password="passwordpass1",
            full_name="Б РБАК ББ",
            role=self.client_r,
        )
        ap = Appointment.objects.create(
            client=c_a,
            master=self.master,
            service=self.service,
            status=self.statuses["pending"],
            start_datetime=future_start(220),
        )
        cb = bearer_client(c_b)
        lst = cb.get("/api/appointments/")
        self.assertEqual(lst.status_code, status.HTTP_200_OK)
        self.assertNotIn(ap.id, {x["id"] for x in lst.data})
        det = cb.get(f"/api/appointments/{ap.id}/")
        self.assertEqual(det.status_code, status.HTTP_404_NOT_FOUND)

    def test_bp_05_audit_log_reflects_scenario_steps(self):
        cl = User.objects.create_user(
            username=unique_email("aud"),
            email=unique_email("aud"),
            password="passwordpass1",
            full_name="Аудит Клиент Клиентович",
            role=self.client_r,
        )
        cl_api = bearer_client(cl)
        cr = cl_api.post(
            "/api/appointments/",
            {
                "master_id": self.master.id,
                "service_id": self.service.id,
                "status_id": self.statuses["pending"].id,
                "start_datetime": future_start(240).isoformat(),
            },
            format="json",
        )
        self.assertEqual(cr.status_code, status.HTTP_201_CREATED)
        ap_id = cr.data["id"]
        m = bearer_client(self.master)
        m.post(f"/api/appointments/{ap_id}/confirm/", {}, format="json")
        bearer_client(self.admin).post(f"/api/appointments/{ap_id}/pay/", {"amount": "50.00"}, format="json")
        cl_api.delete(f"/api/appointments/{ap_id}/", {"comment": "отмена после оплаты — тест"}, format="json")
        types = set(
            AuditLog.objects.filter(action_object=f"appointment:{ap_id}").values_list("action_type", flat=True)
        )
        self.assertTrue({"created", "confirmed", "payment_created", "cancelled"}.issubset(types))
