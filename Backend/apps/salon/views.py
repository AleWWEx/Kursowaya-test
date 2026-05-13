from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.salon.ml import get_model_info
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from apps.salon.models import Aidata, AiTrainingRun, Appointment, AuditLog, MasterSchedule, Service, Status, Transaction
from apps.salon.permissions import (
    AidataPermission,
    AiTrainingRunPermission,
    AppointmentPermission,
    IsAdminOrReadOnly,
    MasterSchedulePermission,
    TransactionPermission,
)
from apps.salon.serializers import (
    AidataSerializer,
    AiTrainingRunSerializer,
    AppointmentSerializer,
    AuditLogSerializer,
    MasterScheduleSerializer,
    NoShowModelInfoSerializer,
    NoShowPredictionRequestSerializer,
    NoShowPredictionResponseSerializer,
    ServiceSerializer,
    StatusSerializer,
    TransactionSerializer,
)
from apps.salon.services import upsert_ai_data_for_appointment
from apps.users.permissions import get_role_name


def _q(v: float) -> Decimal:
    return Decimal(str(v)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _safe_div(num: int, den: int) -> float | None:
    return None if den == 0 else float(num) / float(den)


class NoShowModelInfoView(GenericAPIView):
    serializer_class = NoShowModelInfoSerializer
    permission_classes = [IsAuthenticated]

    def get(self, request, *args, **kwargs):
        if get_role_name(request.user) != "admin":
            return Response({"detail": "Недостаточно прав."}, status=status.HTTP_403_FORBIDDEN)
        serializer = self.get_serializer(get_model_info())
        return Response(serializer.data, status=status.HTTP_200_OK)


class ServiceViewSet(viewsets.ModelViewSet):
    queryset = Service.objects.all()
    serializer_class = ServiceSerializer
    permission_classes = [IsAdminOrReadOnly]

    def get_queryset(self):
        queryset = super().get_queryset()
        category = self.request.query_params.get("category")
        search = self.request.query_params.get("search")
        if category:
            queryset = queryset.filter(category__icontains=category)
        if search:
            queryset = queryset.filter(service_name__icontains=search)
        return queryset


class StatusViewSet(viewsets.ModelViewSet):
    queryset = Status.objects.all()
    serializer_class = StatusSerializer
    permission_classes = [IsAdminOrReadOnly]


class MasterScheduleViewSet(viewsets.ModelViewSet):
    queryset = MasterSchedule.objects.select_related("master").all()
    serializer_class = MasterScheduleSerializer
    permission_classes = [MasterSchedulePermission]

    def get_queryset(self):
        queryset = super().get_queryset()
        role_name = get_role_name(self.request.user)
        if role_name == "master":
            queryset = queryset.filter(master=self.request.user)
        master_id = self.request.query_params.get("master_id")
        if master_id and role_name == "admin":
            queryset = queryset.filter(master_id=master_id)
        return queryset


class AppointmentViewSet(viewsets.ModelViewSet):
    queryset = Appointment.objects.select_related("client", "master", "service", "status", "ai_data").all()
    serializer_class = AppointmentSerializer
    permission_classes = [AppointmentPermission]

    def get_queryset(self):
        queryset = super().get_queryset()
        role_name = get_role_name(self.request.user)
        if role_name == "client":
            queryset = queryset.filter(client=self.request.user)
        elif role_name == "master":
            queryset = queryset.filter(master=self.request.user)
        master_id = self.request.query_params.get("master_id")
        client_id = self.request.query_params.get("client_id")
        status_value = self.request.query_params.get("status")
        date_from = self.request.query_params.get("date_from")
        date_to = self.request.query_params.get("date_to")
        if master_id:
            queryset = queryset.filter(master_id=master_id)
        if client_id:
            queryset = queryset.filter(client_id=client_id)
        if status_value:
            queryset = queryset.filter(status__status_code__iexact=status_value)
        if date_from:
            queryset = queryset.filter(start_datetime__date__gte=date_from)
        if date_to:
            queryset = queryset.filter(start_datetime__date__lte=date_to)
        return queryset

    def perform_create(self, serializer):
        actor = self.request.user if self.request.user.is_authenticated else None
        payload = {}
        if get_role_name(actor) == "client":
            payload["client"] = actor
        if get_role_name(actor) == "master":
            payload["master"] = actor
        try:
            appointment = serializer.save(**payload)
        except DjangoValidationError as exc:
            err = getattr(exc, "error_dict", None) or getattr(exc, "message_dict", None)
            if err:
                raise DRFValidationError(err) from exc
            msgs = getattr(exc, "messages", None)
            if msgs is not None:
                raise DRFValidationError({"detail": list(msgs)}) from exc
            raise DRFValidationError({"detail": [str(exc)]}) from exc
        AuditLog.objects.create(
            user=actor,
            action_type="created",
            action_object=f"appointment:{appointment.id}",
            result="success",
            additional_data={"status": appointment.status.status_code},
        )

    def perform_update(self, serializer):
        previous_status = self.get_object().status.status_code
        actor = self.request.user if self.request.user.is_authenticated else None
        role_name = get_role_name(actor)
        # Only admin can re-bind core relations/details.
        if role_name != "admin":
            serializer.validated_data.pop("client", None)
        if role_name == "master":
            serializer.validated_data.pop("master", None)
            serializer.validated_data.pop("service", None)
            serializer.validated_data.pop("comment", None)
            serializer.validated_data.pop("start_datetime", None)
        appointment = serializer.save()
        action = "status_changed" if previous_status != appointment.status.status_code else "updated"
        AuditLog.objects.create(
            user=actor,
            action_type=action,
            action_object=f"appointment:{appointment.id}",
            result="success",
            additional_data={"status": appointment.status.status_code},
        )

    def destroy(self, request, *args, **kwargs):
        appointment = self.get_object()
        cancelled_status = Status.objects.filter(status_code__iexact="cancelled").first()
        if cancelled_status is None:
            return Response(
                {"detail": "Create a Status with code 'cancelled' before cancelling appointments."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        appointment.status = cancelled_status
        appointment.comment = request.data.get("comment", appointment.comment)
        appointment.save(update_fields=["status", "comment", "end_datetime"])

        actor = request.user if request.user.is_authenticated else None
        AuditLog.objects.create(
            user=actor,
            action_type="cancelled",
            action_object=f"appointment:{appointment.id}",
            result="success",
            additional_data={"status": appointment.status.status_code, "comment": appointment.comment},
        )
        serializer = self.get_serializer(appointment)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"], url_path="predict-no-show")
    def predict_no_show(self, request, pk=None):
        appointment = self.get_object()
        serializer = NoShowPredictionRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        input_features = serializer.validated_data.get("input_features")
        target_value = serializer.validated_data.get("target_value")
        requested_model_version = serializer.validated_data.get("model_version")

        ai_data = upsert_ai_data_for_appointment(
            appointment,
            feature_overrides=input_features,
            target_value=target_value,
            requested_model_version=requested_model_version,
        )
        if ai_data is None:
            return Response(
                {"detail": "Для расчета аналитики у записи должны быть указаны клиент, мастер, услуга и время начала."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        actor = request.user if request.user.is_authenticated else None
        AuditLog.objects.create(
            user=actor,
            action_type="ai_prediction",
            action_object=f"appointment:{appointment.id}",
            result="success",
            additional_data={
                "prediction_probability": str(ai_data.prediction_probability),
                "model_version": ai_data.model_version,
            },
        )

        response = NoShowPredictionResponseSerializer(
            {
                "appointment_id": appointment.id,
                "prediction_probability": f"{ai_data.prediction_probability}%",
                "admin_recommendation": ai_data.admin_recommendation,
                "master_risk_color": ai_data.master_risk_color,
                "inference_time_ms": ai_data.inference_time_ms,
                "model_version": ai_data.model_version,
                "input_features": ai_data.input_features,
                "target_value": ai_data.target_value,
            }
        )
        return Response(response.data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"], url_path="confirm")
    def confirm(self, request, pk=None):
        appointment = self.get_object()
        confirmed_status = Status.objects.filter(status_code__iexact="confirmed").first()
        if confirmed_status is None:
            return Response({"detail": "Create a Status with code 'confirmed' first."}, status=status.HTTP_400_BAD_REQUEST)
        appointment.status = confirmed_status
        appointment.save(update_fields=["status"])
        AuditLog.objects.create(
            user=request.user,
            action_type="confirmed",
            action_object=f"appointment:{appointment.id}",
            result="success",
            additional_data={"status": appointment.status.status_code},
        )
        return Response(self.get_serializer(appointment).data)

    @action(detail=True, methods=["post"], url_path="complete")
    def complete(self, request, pk=None):
        appointment = self.get_object()
        completed_status = Status.objects.filter(status_code__iexact="completed").first()
        if completed_status is None:
            return Response({"detail": "Create a Status with code 'completed' first."}, status=status.HTTP_400_BAD_REQUEST)
        appointment.status = completed_status
        appointment.save(update_fields=["status"])
        AuditLog.objects.create(
            user=request.user,
            action_type="completed",
            action_object=f"appointment:{appointment.id}",
            result="success",
            additional_data={"status": appointment.status.status_code},
        )
        return Response(self.get_serializer(appointment).data)

    @action(detail=True, methods=["post"], url_path="cancel")
    def cancel(self, request, pk=None):
        return self.destroy(request, pk=pk)

    @action(detail=True, methods=["post"], url_path="pay")
    def pay(self, request, pk=None):
        appointment = self.get_object()
        amount_raw = request.data.get("amount")
        if amount_raw in (None, ""):
            amount_dec = appointment.service.price
        else:
            try:
                amount_dec = Decimal(str(amount_raw))
            except (InvalidOperation, TypeError, ValueError):
                return Response({"detail": "Некорректная сумма оплаты."}, status=status.HTTP_400_BAD_REQUEST)
        if amount_dec <= 0:
            return Response({"detail": "Сумма оплаты должна быть больше нуля."}, status=status.HTTP_400_BAD_REQUEST)
        payment_method = (request.data.get("payment_method") or "cash").strip() or "cash"
        if len(payment_method) > 50:
            return Response({"detail": "Способ оплаты не длиннее 50 символов."}, status=status.HTTP_400_BAD_REQUEST)
        external_id = str(request.data.get("external_id", "") or "")[:120]
        transaction = Transaction.objects.create(
            appointment=appointment,
            amount=amount_dec,
            payment_method=payment_method,
            status="paid",
            external_id=external_id,
        )
        appointment.payment_status = Appointment.PaymentStatus.PAID
        appointment.save(update_fields=["payment_status"])
        AuditLog.objects.create(
            user=request.user,
            action_type="payment_created",
            action_object=f"appointment:{appointment.id}",
            result="success",
            additional_data={"transaction_id": transaction.id, "amount": str(transaction.amount)},
        )
        return Response(TransactionSerializer(transaction, context={"request": request}).data, status=status.HTTP_201_CREATED)


class TransactionViewSet(viewsets.ModelViewSet):
    queryset = Transaction.objects.select_related("appointment").all()
    serializer_class = TransactionSerializer
    permission_classes = [TransactionPermission]

    def get_queryset(self):
        queryset = super().get_queryset()
        role_name = get_role_name(self.request.user)
        if role_name == "client":
            queryset = queryset.filter(appointment__client=self.request.user)
        elif role_name == "master":
            queryset = queryset.filter(appointment__master=self.request.user)
        appointment_id = self.request.query_params.get("appointment_id")
        if appointment_id:
            queryset = queryset.filter(appointment_id=appointment_id)
        return queryset


class AidataViewSet(viewsets.ModelViewSet):
    queryset = Aidata.objects.select_related("appointment").all()
    serializer_class = AidataSerializer
    permission_classes = [AidataPermission]

    def get_queryset(self):
        queryset = super().get_queryset()
        role_name = get_role_name(self.request.user)
        if role_name == "master":
            queryset = queryset.filter(appointment__master=self.request.user)
        appointment_id = self.request.query_params.get("appointment_id")
        if appointment_id:
            queryset = queryset.filter(appointment_id=appointment_id)
        return queryset


class AuditLogViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = AuditLog.objects.select_related("user").all()
    serializer_class = AuditLogSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        queryset = super().get_queryset()
        if get_role_name(self.request.user) != "admin":
            queryset = queryset.filter(user=self.request.user)
        return queryset


class AiTrainingRunViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = AiTrainingRun.objects.select_related("created_by").all()
    serializer_class = AiTrainingRunSerializer
    permission_classes = [AiTrainingRunPermission]

    @action(detail=False, methods=["post"], url_path="run")
    def run_training(self, request):
        """
        Запуск "обучения/оценки" на накопленных AI-данных.

        Реальное обучение CatBoost может быть недоступно (зависит от окружения),
        поэтому здесь фиксируем метрики качества по размеченным данным (target_value).
        """

        role_name = get_role_name(request.user)
        if role_name != "admin":
            return Response({"detail": "Недостаточно прав."}, status=status.HTTP_403_FORBIDDEN)

        threshold = request.data.get("threshold", 0.50)
        try:
            threshold_f = float(threshold)
        except (TypeError, ValueError):
            threshold_f = 0.50
        threshold_f = min(max(threshold_f, 0.0), 1.0)

        labeled = Aidata.objects.exclude(target_value__isnull=True).only(
            "target_value",
            "prediction_probability",
            "model_version",
        )

        tp = fp = tn = fn = 0
        model_version = ""
        for row in labeled:
            model_version = model_version or (row.model_version or "")
            y_true = int(row.target_value or 0)
            try:
                p = float(row.prediction_probability) / 100.0
            except (TypeError, ValueError):
                p = 0.0
            y_pred = 1 if p >= threshold_f else 0
            if y_true == 1 and y_pred == 1:
                tp += 1
            elif y_true == 0 and y_pred == 1:
                fp += 1
            elif y_true == 0 and y_pred == 0:
                tn += 1
            elif y_true == 1 and y_pred == 0:
                fn += 1

        n = tp + fp + tn + fn
        n_pos = tp + fn

        accuracy = _safe_div(tp + tn, n)
        precision = _safe_div(tp, tp + fp)
        recall = _safe_div(tp, tp + fn)
        f1 = None
        if precision is not None and recall is not None and (precision + recall) > 0:
            f1 = 2.0 * precision * recall / (precision + recall)

        run = AiTrainingRun.objects.create(
            created_by=request.user,
            model_version=model_version,
            threshold=Decimal(str(threshold_f)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            n_samples=n,
            n_positive=n_pos,
            accuracy=_q(accuracy) if accuracy is not None else None,
            precision=_q(precision) if precision is not None else None,
            recall=_q(recall) if recall is not None else None,
            f1=_q(f1) if f1 is not None else None,
            tp=tp,
            fp=fp,
            tn=tn,
            fn=fn,
            notes=request.data.get("notes", "") or "",
        )
        return Response(self.get_serializer(run).data, status=status.HTTP_201_CREATED)
