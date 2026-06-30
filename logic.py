"""
logic.py — вся бизнес-логика. Интерфейс не знает деталей БД, БД не знает про интерфейс.
Модель: заказы свадебных тортов + техническая карта + розыгрыши.
"""

import random
from datetime import date, datetime
from database import get_connection, STATUSES


# ─────────────────────────── ЗАКАЗЫ ───────────────────────────

def add_order(client, phone=None, wedding_date=None, venue=None, budget=None,
              prepayment=None, status="В работе", source=None, comment=None):
    """Добавить заказ. Возвращает id."""
    conn = get_connection()
    cur = conn.execute("""
        INSERT INTO orders (client, phone, wedding_date, venue, budget,
                            prepayment, status, source, comment)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (client, phone, wedding_date, venue, budget, prepayment, status, source, comment))
    conn.commit()
    new_id = cur.lastrowid
    conn.close()
    return new_id


def update_order(order_id, client, phone, wedding_date, venue, budget,
                 prepayment, status, source, comment):
    """Полностью обновить заказ."""
    conn = get_connection()
    conn.execute("""
        UPDATE orders SET client=?, phone=?, wedding_date=?, venue=?, budget=?,
                          prepayment=?, status=?, source=?, comment=?
        WHERE id=?
    """, (client, phone, wedding_date, venue, budget, prepayment,
          status, source, comment, order_id))
    conn.commit()
    conn.close()


def update_status(order_id, status):
    """Быстро сменить статус заказа."""
    conn = get_connection()
    conn.execute("UPDATE orders SET status=? WHERE id=?", (status, order_id))
    conn.commit()
    conn.close()


def delete_order(order_id):
    conn = get_connection()
    conn.execute("DELETE FROM orders WHERE id=?", (order_id,))
    conn.commit()
    conn.close()


def _with_balance(row, paid=0):
    """Превратить строку заказа в dict и добавить уплачено/остаток."""
    d = dict(row)
    budget = d.get("budget") or 0
    d["paid"] = paid
    d["balance"] = budget - paid
    return d


def _paid_map():
    """{order_id: сумма платежей} — одним запросом для всего списка."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT order_id, COALESCE(SUM(amount), 0) AS paid FROM payments GROUP BY order_id"
    ).fetchall()
    conn.close()
    return {r["order_id"]: r["paid"] for r in rows}


def get_orders(status=None, q=None, due_only=False, source=None):
    """Список заказов. Фильтр по статусу, поиск, остаток и источник."""
    conn = get_connection()
    if status:
        rows = conn.execute(
            "SELECT * FROM orders WHERE status=? ORDER BY wedding_date IS NULL, wedding_date",
            (status,)).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM orders ORDER BY wedding_date IS NULL, wedding_date").fetchall()
    conn.close()

    paid = _paid_map()
    result = [_with_balance(r, paid.get(r["id"], 0)) for r in rows]

    if q:
        # поиск в Python — корректно работает с кириллицей (без учёта регистра)
        ql = q.strip().lower()
        result = [
            o for o in result
            if ql in " ".join([
                str(o.get("client") or ""),
                str(o.get("phone") or ""),
                str(o.get("venue") or ""),
            ]).lower()
        ]

    if source:
        if source == "Не указан":
            result = [o for o in result if not (o.get("source") or "").strip()]
        else:
            result = [o for o in result if (o.get("source") or "").strip() == source.strip()]

    if due_only:
        result = [o for o in result if o["balance"] > 0]

    return result


def get_order(order_id):
    """Заказ + техкарта + платежи одним словарём (или None)."""
    conn = get_connection()
    row = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    if row is None:
        conn.close()
        return None
    paid = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM payments WHERE order_id=?", (order_id,)
    ).fetchone()[0]
    order = _with_balance(row, paid)
    spec = conn.execute("SELECT * FROM cake_specs WHERE order_id=?", (order_id,)).fetchone()
    conn.close()
    order["spec"] = dict(spec) if spec else None
    return order


# ─────────────────────────── ТЕХНИЧЕСКАЯ КАРТА ───────────────────────────

def set_spec(order_id, design=None, filling=None, weight=None, tiers=None,
             color=None, dummy=None, comment=None):
    """Создать или обновить техкарту торта для заказа (upsert)."""
    conn = get_connection()
    conn.execute("""
        INSERT INTO cake_specs (order_id, design, filling, weight, tiers, color, dummy, comment)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(order_id) DO UPDATE SET
            design=excluded.design, filling=excluded.filling, weight=excluded.weight,
            tiers=excluded.tiers, color=excluded.color, dummy=excluded.dummy,
            comment=excluded.comment
    """, (order_id, design, filling, weight, tiers, color, dummy, comment))
    conn.commit()
    conn.close()


# ─────────────────────────── СТАТИСТИКА ───────────────────────────

def dashboard_stats():
    """Сводка для главной."""
    conn = get_connection()
    total = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    budget = conn.execute("SELECT COALESCE(SUM(budget), 0) FROM orders").fetchone()[0]
    paid = conn.execute("SELECT COALESCE(SUM(amount), 0) FROM payments").fetchone()[0]
    done = conn.execute("SELECT COUNT(*) FROM orders WHERE status='Завершён'").fetchone()[0]
    active = conn.execute(
        "SELECT COUNT(*) FROM orders WHERE status IN ('Думает','В работе','Процесс')").fetchone()[0]
    conn.close()
    return {
        "orders": total,
        "budget": budget,
        "prepayment": paid,
        "outstanding": budget - paid,   # сколько ещё ждём денег
        "done": done,
        "active": active,
    }


def status_breakdown():
    """Сколько заказов в каждом статусе (в порядке воронки)."""
    conn = get_connection()
    counts = {s: 0 for s in STATUSES}
    for row in conn.execute("SELECT status, COUNT(*) AS n FROM orders GROUP BY status"):
        counts[row["status"]] = counts.get(row["status"], 0) + row["n"]
    conn.close()
    return counts


def source_breakdown():
    """Откуда приходят клиенты — по убыванию."""
    conn = get_connection()
    rows = conn.execute("""
        SELECT COALESCE(NULLIF(TRIM(source), ''), 'Не указан') AS source, COUNT(*) AS n
        FROM orders GROUP BY source ORDER BY n DESC
    """).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def top_clients(limit=5):
    """Топ клиентов по сумме бюджетов заказов."""
    conn = get_connection()
    rows = conn.execute("""
        SELECT client, COUNT(*) AS orders, COALESCE(SUM(budget), 0) AS total
        FROM orders GROUP BY client HAVING total > 0
        ORDER BY total DESC LIMIT ?
    """, (limit,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def upcoming_weddings(days=30):
    """Ближайшие свадьбы (незавершённые заказы) в пределах N дней."""
    today = date.today()
    result = []
    for o in get_orders():
        if o["status"] == "Завершён" or not o["wedding_date"]:
            continue
        try:
            wd = datetime.strptime(o["wedding_date"], "%Y-%m-%d").date()
        except ValueError:
            continue
        delta = (wd - today).days
        if 0 <= delta <= days:
            result.append({
                "id": o["id"], "client": o["client"], "venue": o["venue"],
                "wedding_date": o["wedding_date"], "in_days": delta,
                "status": o["status"],
            })
    result.sort(key=lambda x: x["in_days"])
    return result


# ─────────────────────────── РОЗЫГРЫШИ ───────────────────────────

def eligible_orders(min_budget=0, exclude_past_winners=False):
    """Участники розыгрыша — заказы с бюджетом не ниже порога."""
    conn = get_connection()
    rows = conn.execute("""
        SELECT id, client, COALESCE(budget, 0) AS total
        FROM orders WHERE COALESCE(budget, 0) >= ?
    """, (min_budget,)).fetchall()

    if exclude_past_winners:
        winners = {r["order_id"] for r in
                   conn.execute("SELECT DISTINCT order_id FROM raffle_winners").fetchall()}
        rows = [r for r in rows if r["id"] not in winners]
    conn.close()
    return rows


def draw_winner(participants, weighted=False):
    if not participants:
        return None
    if weighted:
        weights = [max(p["total"], 1) for p in participants]
        return random.choices(participants, weights=weights, k=1)[0]
    return random.choice(participants)


def hold_raffle(title, prize, min_budget=0, weighted=False, exclude_past_winners=False):
    participants = eligible_orders(min_budget, exclude_past_winners)
    winner = draw_winner(participants, weighted)
    if winner is None:
        return None, []
    conn = get_connection()
    cur = conn.execute("INSERT INTO raffles (title, prize) VALUES (?, ?)", (title, prize))
    raffle_id = cur.lastrowid
    conn.execute("INSERT INTO raffle_winners (raffle_id, order_id) VALUES (?, ?)",
                 (raffle_id, winner["id"]))
    conn.commit()
    conn.close()
    return winner, participants


def raffle_history():
    conn = get_connection()
    rows = conn.execute("""
        SELECT r.title, r.prize, r.held_at, o.client AS winner
        FROM raffles r
        LEFT JOIN raffle_winners rw ON rw.raffle_id = r.id
        LEFT JOIN orders o ON o.id = rw.order_id
        ORDER BY r.held_at DESC, r.id DESC
    """).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ─────────────────────────── ПОЛЬЗОВАТЕЛИ (вход) ───────────────────────────

from werkzeug.security import generate_password_hash, check_password_hash


def users_count():
    """Сколько всего пользователей (для подсказки на первом запуске)."""
    conn = get_connection()
    n = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    conn.close()
    return n


def get_user_by_username(username):
    conn = get_connection()
    row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    conn.close()
    return dict(row) if row else None


def create_user(username, password, role="employee"):
    """
    Создать пользователя. Пароль не храним в открытом виде — только хеш.
    role: 'admin' или 'employee'. Возвращает (ok, message).
    """
    username = (username or "").strip()
    if len(username) < 3:
        return False, "Логин минимум 3 символа."
    if len(password or "") < 6:
        return False, "Пароль минимум 6 символов."
    if role not in ("admin", "employee"):
        role = "employee"
    if get_user_by_username(username):
        return False, "Такой логин уже занят."

    conn = get_connection()
    conn.execute(
        "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
        (username, generate_password_hash(password), role),
    )
    conn.commit()
    conn.close()
    return True, "Аккаунт создан."


def get_all_users():
    conn = get_connection()
    rows = conn.execute(
        "SELECT id, username, role, created_at FROM users ORDER BY id").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def delete_user(user_id):
    conn = get_connection()
    conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    conn.commit()
    conn.close()


def count_admins():
    conn = get_connection()
    n = conn.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()[0]
    conn.close()
    return n


# ── Запрос на удаление заказа (сотрудник просит — админ подтверждает) ──

def request_order_delete(order_id, username):
    """Сотрудник помечает заказ к удалению — ждёт подтверждения админа."""
    conn = get_connection()
    conn.execute("UPDATE orders SET pending_delete = ? WHERE id = ?", (username, order_id))
    conn.commit()
    conn.close()


def cancel_order_delete(order_id):
    """Снять метку «на удаление»."""
    conn = get_connection()
    conn.execute("UPDATE orders SET pending_delete = NULL WHERE id = ?", (order_id,))
    conn.commit()
    conn.close()


def pending_deletions():
    """Заказы, ждущие подтверждения удаления (для админа)."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT id, client, pending_delete FROM orders WHERE pending_delete IS NOT NULL"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def verify_user(username, password):
    """Проверить логин/пароль. Возвращает запись пользователя или None."""
    user = get_user_by_username((username or "").strip())
    if user and check_password_hash(user["password_hash"], password or ""):
        return user
    return None


# ─────────────────────────── ФОТО ЗАКАЗОВ ───────────────────────────

def add_photo(order_id, filename, original_name=None):
    conn = get_connection()
    conn.execute(
        "INSERT INTO order_photos (order_id, filename, original_name) VALUES (?, ?, ?)",
        (order_id, filename, original_name),
    )
    conn.commit()
    conn.close()


def get_photos(order_id):
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM order_photos WHERE order_id = ? ORDER BY id", (order_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_photo(photo_id):
    conn = get_connection()
    row = conn.execute("SELECT * FROM order_photos WHERE id = ?", (photo_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def delete_photo(photo_id):
    """Удаляет запись о фото и возвращает имя файла, чтобы стереть его с диска."""
    photo = get_photo(photo_id)
    if not photo:
        return None
    conn = get_connection()
    conn.execute("DELETE FROM order_photos WHERE id = ?", (photo_id,))
    conn.commit()
    conn.close()
    return photo["filename"]


def photo_counts():
    """Словарь {order_id: число фото} — чтобы показать значок в списке заказов."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT order_id, COUNT(*) AS n FROM order_photos GROUP BY order_id").fetchall()
    conn.close()
    return {r["order_id"]: r["n"] for r in rows}


# ─────────────────────────── ЗАРПЛАТА (только админ) ───────────────────────────

PAYROLL_KINDS = ["Аванс", "Зарплата", "Премия", "Штраф", "Прочее"]


def add_payroll(person, kind, amount, comment=None, pay_date=None):
    person = (person or "").strip()
    if not person:
        return False, "Укажи сотрудника."
    if kind not in PAYROLL_KINDS:
        kind = "Прочее"
    try:
        amount = float(str(amount).replace(" ", "").replace(",", "."))
    except (ValueError, TypeError):
        return False, "Сумма должна быть числом."
    conn = get_connection()
    if pay_date:
        conn.execute(
            "INSERT INTO payroll (person, kind, amount, comment, pay_date) VALUES (?, ?, ?, ?, ?)",
            (person, kind, amount, comment, pay_date))
    else:
        conn.execute(
            "INSERT INTO payroll (person, kind, amount, comment) VALUES (?, ?, ?, ?)",
            (person, kind, amount, comment))
    conn.commit()
    conn.close()
    return True, "Запись добавлена."


def get_payroll():
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM payroll ORDER BY pay_date DESC, id DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def delete_payroll(entry_id):
    conn = get_connection()
    conn.execute("DELETE FROM payroll WHERE id = ?", (entry_id,))
    conn.commit()
    conn.close()


def payroll_totals():
    """Итого по каждому сотруднику и общий итог."""
    conn = get_connection()
    by_person = [dict(r) for r in conn.execute(
        "SELECT person, COALESCE(SUM(amount), 0) AS total FROM payroll "
        "GROUP BY person ORDER BY total DESC").fetchall()]
    total = conn.execute("SELECT COALESCE(SUM(amount), 0) FROM payroll").fetchone()[0]
    conn.close()
    return by_person, total


# ─────────────────────────── ПЛАТЕЖИ ПО ЗАКАЗУ ───────────────────────────

def add_payment(order_id, amount, comment=None, pay_date=None):
    try:
        amount = float(str(amount).replace(" ", "").replace(",", "."))
    except (ValueError, TypeError):
        return False, "Сумма должна быть числом."
    if amount == 0:
        return False, "Сумма не может быть нулевой."
    conn = get_connection()
    if pay_date:
        conn.execute(
            "INSERT INTO payments (order_id, amount, comment, pay_date) VALUES (?, ?, ?, ?)",
            (order_id, amount, comment, pay_date))
    else:
        conn.execute(
            "INSERT INTO payments (order_id, amount, comment) VALUES (?, ?, ?)",
            (order_id, amount, comment))
    conn.commit()
    conn.close()
    return True, "Платёж добавлен."


def get_payments(order_id):
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM payments WHERE order_id=? ORDER BY pay_date, id", (order_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def delete_payment(payment_id):
    conn = get_connection()
    row = conn.execute("SELECT order_id FROM payments WHERE id=?", (payment_id,)).fetchone()
    order_id = row["order_id"] if row else None
    conn.execute("DELETE FROM payments WHERE id=?", (payment_id,))
    conn.commit()
    conn.close()
    return order_id


# ─────────────────────────── ВЫРУЧКА ПО МЕСЯЦАМ ───────────────────────────

def revenue_by_month(limit=12):
    """
    Сумма ПОСТУПИВШИХ платежей по месяцу платежа.
    Только месяцы, где реально были деньги (пустые не показываем).
    Возвращает список {month, label, total} по возрастанию, последние `limit`.
    """
    RU = ["янв", "фев", "мар", "апр", "май", "июн",
          "июл", "авг", "сен", "окт", "ноя", "дек"]

    conn = get_connection()
    rows = conn.execute("""
        SELECT substr(pay_date, 1, 7) AS ym, COALESCE(SUM(amount), 0) AS total
        FROM payments
        WHERE pay_date IS NOT NULL
        GROUP BY ym
        HAVING total <> 0
        ORDER BY ym
    """).fetchall()
    conn.close()

    rows = rows[-limit:]
    years = {r["ym"][:4] for r in rows}
    multi_year = len(years) > 1

    series = []
    for r in rows:
        y, m = r["ym"].split("-")
        label = RU[int(m) - 1]
        if multi_year:
            label += " " + y[2:]      # добавляем год, если месяцы из разных лет
        series.append({"month": r["ym"], "label": label, "total": r["total"]})
    return series