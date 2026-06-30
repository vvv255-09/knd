"""
import_orders.py — разовый импорт заказов из Saltanat-orders.xlsx.
Чистит кривые данные: телефоны, суммы, даты, статусы. Связывает техкарту по имени.
Запускать на пустой базе (если заказы уже есть — не дублирует).
"""

import re
import difflib
from datetime import datetime
from openpyxl import load_workbook

import database
import logic

SRC = "/mnt/user-data/uploads/Saltanat-orders.xlsx"

STATUS_MAP = {
    "завершен": "Завершён", "завершён": "Завершён", "зевершен": "Завершён",
    "процесс": "Процесс", "в работе": "В работе", "думает": "Думает",
}


def clean_text(v):
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def clean_phone(v):
    if v is None:
        return None
    if isinstance(v, float):
        v = int(v)
    digits = re.sub(r"\D", "", str(v))
    if not digits:
        return None
    if len(digits) == 9:           # кыргызский мобильный без ведущего 0
        digits = "0" + digits
    return digits


def clean_money(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    digits = re.sub(r"[^\d]", "", str(v))
    return float(digits) if digits else None


def clean_date(v):
    """Возвращает (iso_or_None, raw_if_unparsed)."""
    if v is None:
        return None, None
    if isinstance(v, datetime):
        return v.date().isoformat(), None
    s = str(v).strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, fmt).date().isoformat(), None
        except ValueError:
            continue
    return None, s   # не разобрали — вернём сырой текст, чтоб не потерять


def norm_status(v):
    s = clean_text(v)
    if not s:
        return "В работе"
    return STATUS_MAP.get(s.lower(), s)


def run():
    database.init_db()
    if logic.get_orders():
        print("В базе уже есть заказы — импорт пропущен.")
        return

    wb = load_workbook(SRC, data_only=True)

    # ── Лист «Заказы» ──
    orders_ws = wb["Заказы"]
    name_to_id = {}          # нормализованное имя -> order_id (для связи с техкартой)
    imported = 0

    for row in list(orders_ws.iter_rows(values_only=True))[1:]:   # пропускаем заголовок
        client = clean_text(row[0])
        if not client:
            continue                                   # строки без клиента — мусор, пропускаем

        phone = clean_phone(row[1])
        wd_iso, wd_raw = clean_date(row[2])
        venue = clean_text(row[3])
        budget = clean_money(row[4])
        status = norm_status(row[5])
        prepay = clean_money(row[6])
        comment = clean_text(row[7])
        source = clean_text(row[8])

        # битую дату не теряем — кладём в комментарий
        if wd_raw:
            note = f"дата свадьбы в файле: {wd_raw} (не распозналась)"
            comment = f"{comment} | {note}" if comment else note

        oid = logic.add_order(client, phone, wd_iso, venue, budget,
                              prepay, status, source, comment)
        name_to_id[client.strip().lower()] = oid
        imported += 1

    # ── Лист «Техническая карта» ──
    specs = 0
    card_ws = wb["Техническая карта "]
    keys = list(name_to_id.keys())
    for row in list(card_ws.iter_rows(values_only=True))[1:]:
        cname = clean_text(row[0])
        if not cname:
            continue
        key = cname.strip().lower()
        oid = name_to_id.get(key)
        if oid is None:                                # имя не совпало точно — ищем похожее
            match = difflib.get_close_matches(key, keys, n=1, cutoff=0.6)
            oid = name_to_id.get(match[0]) if match else None
        if oid is None:
            print(f"  техкарту для «{cname}» не к чему привязать — пропуск")
            continue
        logic.set_spec(
            oid,
            design=clean_text(row[1]), filling=clean_text(row[2]),
            weight=clean_text(row[3]), tiers=clean_text(row[4]),
            color=clean_text(row[5]), delivery=clean_text(row[6]),
            comment=clean_text(row[7]),
        )
        specs += 1

    print(f"Импортировано заказов: {imported}, техкарт: {specs}")


if __name__ == "__main__":
    run()
