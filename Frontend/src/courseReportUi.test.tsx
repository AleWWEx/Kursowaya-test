import type { ReactNode } from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, within, fireEvent } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import {
  validateEmail,
  validatePassword,
  validateAppointmentStartInFuture,
} from "@/lib/formValidation";
import { cn } from "@/lib/utils";
import { appointmentToRow, type AppointmentApi } from "@/lib/appointmentsApi";
import Login from "@/pages/Login";

vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({
    login: vi.fn().mockResolvedValue(undefined),
    register: vi.fn().mockResolvedValue(undefined),
    user: null,
    bootstrapping: false,
  }),
}));

vi.mock("@/hooks/use-toast", () => ({
  useToast: () => ({ toast: vi.fn() }),
}));

vi.mock("framer-motion", () => ({
  motion: {
    div: ({ children }: { children?: ReactNode }) => <div>{children}</div>,
  },
}));

describe("UI: отчёт (10 проверок)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("валидация email: корректный адрес", () => {
    expect(validateEmail("user@example.com")).toBeNull();
  });

  it("валидация email: строка без @", () => {
    const err = validateEmail("notanemail");
    expect(err).toBeTruthy();
    expect(err).toMatch(/email/i);
  });

  it("валидация пароля: короче 8 символов", () => {
    const err = validatePassword("short1");
    expect(err).toMatch(/8/);
  });

  it("validateAppointmentStartInFuture: прошедшая дата", () => {
    const err = validateAppointmentStartInFuture("2000-01-01", "10:00", { isEdit: false });
    expect(err).toMatch(/будущем/);
  });

  it("cn: tailwind-merge для p-2 и p-4", () => {
    expect(cn("p-2", "p-4")).toBe("p-4");
  });

  it("appointmentToRow: поля из ответа API", () => {
    const api: AppointmentApi = {
      id: 42,
      client: { id: 1, full_name: "Иванов Иван Иванович", email: "i@example.com" },
      master: { id: 2, full_name: "Мастеров Мастер", email: "m@example.com" },
      service: { id: 3, service_name: "Стрижка", price: "1500.00" },
      status: { id: 4, status_code: "pending", status_name: "Ожидает" },
      ai_data: null,
      start_datetime: "2026-06-15T12:00:00.000Z",
      end_datetime: "2026-06-15T13:00:00.000Z",
      comment: "Тел: +7 900 000-00-00\n\nЗаметка",
      payment_status: "unpaid",
    };
    const row = appointmentToRow(api);
    expect(row.id).toBe("42");
    expect(row.clientName).toBe("Иванов Иван Иванович");
    expect(row.masterName).toBe("Мастеров Мастер");
    expect(row.service).toBe("Стрижка");
    expect(row.price).toBe(1500);
    expect(row.status).toBe("pending");
    expect(row.notes).toBe("Заметка");
  });

  it("appointmentToRow: телефон из comment (Тел: …)", () => {
    const api: AppointmentApi = {
      id: 1,
      client: { id: 1, full_name: "Клиент", email: "c@test.ru" },
      master: null,
      service: null,
      status: null,
      ai_data: null,
      start_datetime: null,
      end_datetime: null,
      comment: "Тел: +7 (999) 111-22-33",
      payment_status: "unpaid",
    };
    expect(appointmentToRow(api).clientPhone).toBe("+7 (999) 111-22-33");
  });

  it("Login: поля Email, Пароль и кнопка «Войти»", () => {
    render(
      <MemoryRouter>
        <Login />
      </MemoryRouter>,
    );
    expect(screen.getByLabelText("Email")).toBeInTheDocument();
    expect(screen.getByLabelText("Пароль")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Войти" })).toBeInTheDocument();
  });

  it("Login: режим регистрации — Фамилия, Имя, Отчество", () => {
    render(
      <MemoryRouter>
        <Login />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Зарегистрироваться" }));
    const form = screen.getByRole("button", { name: "Зарегистрироваться" }).closest("form");
    expect(form).toBeTruthy();
    const scope = form as HTMLElement;
    expect(within(scope).getByLabelText("Фамилия")).toBeInTheDocument();
    expect(within(scope).getByLabelText("Имя")).toBeInTheDocument();
    expect(within(scope).getByLabelText("Отчество")).toBeInTheDocument();
  });

  it("Login: бренд STEEL и BLADE", () => {
    render(
      <MemoryRouter>
        <Login />
      </MemoryRouter>,
    );
    const heading = screen.getByRole("heading", { level: 1 });
    expect(heading.textContent).toMatch(/STEEL/);
    expect(heading.textContent).toMatch(/BLADE/);
  });
});
