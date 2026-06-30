"""
database.py — работа с SQLite.
Только подключение и схема. Бизнес-логика — в logic.py.
Модель под свадебные торты: заказы + техническая карта на каждый торт.
"""

import os
import sqlite3

# Путь к базе — всегда рядом с этим файлом (надёжно и локально, и на сервере,
# где рабочая папка может отличаться).
DB_NAME = os.path.join(os.path.dirname(os.path.abspath(__file__)), "confectionery.db")

# Канонические статусы заказа (порядок = воронка)
STATUSES = ["Думает", "В работе", "Процесс", "Завершён", "Отказ"]


def get_connection():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    conn = get_connection()
    cur = conn.cursor()

    # Заказы (лист «Заказы»)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            client       TEXT NOT NULL,
            phone        TEXT,
            wedding_date TEXT,                 -- YYYY-MM-DD
            venue        TEXT,                 -- ресторан
            budget       REAL,                 -- бюджет
            prepayment   REAL,                 -- предоплата
            status       TEXT NOT NULL DEFAULT 'В работе',
            source       TEXT,                 -- источник (откуда клиент)
            comment      TEXT,
            created_at   TEXT NOT NULL DEFAULT (date('now'))
        )
    """)

    # Техническая карта торта (лист «Техническая карта»), 1 к 1 с заказом
    cur.execute("""
        CREATE TABLE IF NOT EXISTS cake_specs (
            order_id   INTEGER PRIMARY KEY,
            design     TEXT,
            filling    TEXT,                   -- начинка
            weight     TEXT,                   -- вес (текст: «8 кг», «13+2 бонус»)
            tiers      TEXT,                   -- ярусы
            color      TEXT,
            delivery   TEXT,
            comment    TEXT,
            FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE
        )
    """)

    # Розыгрыши (оставили по просьбе)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS raffles (
            id       INTEGER PRIMARY KEY AUTOINCREMENT,
            title    TEXT NOT NULL,
            prize    TEXT,
            held_at  TEXT NOT NULL DEFAULT (date('now'))
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS raffle_winners (
            raffle_id  INTEGER NOT NULL,
            order_id   INTEGER NOT NULL,
            FOREIGN KEY (raffle_id) REFERENCES raffles(id) ON DELETE CASCADE,
            FOREIGN KEY (order_id)  REFERENCES orders(id)  ON DELETE CASCADE,
            PRIMARY KEY (raffle_id, order_id)
        )
    """)

    # Пользователи (вход в приложение)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            username      TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            created_at    TEXT NOT NULL DEFAULT (date('now'))
        )
    """)

    # ── Миграции для уже существующих баз ──
    _ensure_column(cur, "users", "role", "TEXT NOT NULL DEFAULT 'employee'")
    _ensure_column(cur, "orders", "pending_delete", "TEXT")  # кто запросил удаление (логин) или NULL

    # Переименование в техкарте: «доставка» → «муляж»
    spec_cols = [r[1] for r in cur.execute("PRAGMA table_info(cake_specs)").fetchall()]
    if "delivery" in spec_cols and "dummy" not in spec_cols:
        cur.execute("ALTER TABLE cake_specs RENAME COLUMN delivery TO dummy")
    elif "dummy" not in spec_cols:
        cur.execute("ALTER TABLE cake_specs ADD COLUMN dummy TEXT")

    # Фото к заказам
    cur.execute("""
        CREATE TABLE IF NOT EXISTS order_photos (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id      INTEGER NOT NULL,
            filename      TEXT NOT NULL,          -- имя файла на диске
            original_name TEXT,                   -- как назывался у пользователя
            uploaded_at   TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE
        )
    """)

    # Зарплата (учёт выплат — только для админа)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS payroll (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            person     TEXT NOT NULL,             -- кому (сотрудник)
            kind       TEXT NOT NULL,             -- аванс / премия / зарплата / штраф ...
            amount     REAL NOT NULL,
            comment    TEXT,
            pay_date   TEXT NOT NULL DEFAULT (date('now')),
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
    """)

    # История платежей по заказу
    cur.execute("""
        CREATE TABLE IF NOT EXISTS payments (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id   INTEGER NOT NULL,
            amount     REAL NOT NULL,
            comment    TEXT,
            pay_date   TEXT NOT NULL DEFAULT (date('now')),
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE
        )
    """)

    # Разовый перенос старых предоплат в историю платежей.
    # Берём заказы, где есть предоплата, заводим по ней платёж и обнуляем поле —
    # после этого повторно не сработает.
    for row in cur.execute(
            "SELECT id, prepayment FROM orders WHERE prepayment IS NOT NULL AND prepayment > 0"
    ).fetchall():
        cur.execute(
            "INSERT INTO payments (order_id, amount, comment) VALUES (?, ?, ?)",
            (row[0], row[1], "Предоплата (перенос из старых данных)"))
        cur.execute("UPDATE orders SET prepayment = NULL WHERE id = ?", (row[0],))

    # Если админа ещё нет, а пользователи есть — делаем первого админом
    cur.execute("SELECT COUNT(*) FROM users")
    if cur.fetchone()[0] > 0:
        cur.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'")
        if cur.fetchone()[0] == 0:
            cur.execute(
                "UPDATE users SET role = 'admin' WHERE id = (SELECT MIN(id) FROM users)")

    conn.commit()
    conn.close()


def _ensure_column(cur, table, column, ddl):
    """Добавить колонку, если её ещё нет (мягкая миграция старых баз)."""
    cols = [r[1] for r in cur.execute(f"PRAGMA table_info({table})").fetchall()]
    if column not in cols:
        cur.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


if __name__ == "__main__":
    init_db()
    print(f"База {DB_NAME} готова — таблицы созданы.")