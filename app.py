"""
app.py — веб-интерфейс на Flask. Логику берём из logic.py.
Запуск:  python app.py  →  http://127.0.0.1:5000
"""

import io
import os
import time
import uuid
from datetime import date
from flask import (Flask, render_template, request, redirect, url_for, flash,
                   send_file, session, send_from_directory, abort)
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment

from database import init_db, STATUSES
import logic

app = Flask(__name__)

# Папка для фото заказов (создаётся сама). Размер файлов не ограничиваем.
UPLOAD_FOLDER = os.path.join(os.path.dirname(__file__), "uploads")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER

# ── Безопасность сессий ──
# HTTPS=1 в окружении (на хостинге) → куки только по https.
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,                 # куку не достать из JS
    SESSION_COOKIE_SAMESITE="Lax",                # защита от CSRF со сторонних сайтов
    SESSION_COOKIE_SECURE=os.environ.get("HTTPS", "0") == "1",
)

# Розыгрыш временно отключён (можно вернуть, поставив True)
RAFFLE_ENABLED = False

# Секретный ключ для подписи сессий. Берём из файла, чтобы он был стабильным
# между перезапусками и не лежал в коде. Создаётся сам при первом запуске.
_secret_path = os.path.join(os.path.dirname(__file__), ".flask_secret")
if os.path.exists(_secret_path):
    with open(_secret_path, "rb") as f:
        app.secret_key = f.read()
else:
    app.secret_key = os.urandom(32)
    with open(_secret_path, "wb") as f:
        f.write(app.secret_key)

init_db()

# Страницы, доступные без входа
PUBLIC_ENDPOINTS = {"login", "register", "static", "manifest", "service_worker"}


@app.before_request
def require_login():
    """Пускаем на закрытые страницы только вошедших."""
    if request.endpoint in PUBLIC_ENDPOINTS:
        return
    if not session.get("user_id"):
        return redirect(url_for("login"))


@app.context_processor
def inject_user():
    """Чтобы в шаблонах был доступен текущий пользователь и его роль."""
    return {
        "current_user": session.get("username"),
        "current_role": session.get("role"),
        "is_admin": session.get("role") == "admin",
        "raffle_enabled": RAFFLE_ENABLED,
    }


def admin_required(view):
    """Декоратор: пускает только админа."""
    from functools import wraps

    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("role") != "admin":
            flash("Доступно только администратору.", "error")
            return redirect(url_for("index"))
        return view(*args, **kwargs)

    return wrapped


# ── Защита входа от перебора пароля (просто, в памяти) ──
_login_fails = {}              # ip -> [метки времени неудачных попыток]
LOGIN_MAX_FAILS = 5
LOGIN_WINDOW = 300             # 5 минут


def _too_many_attempts(ip):
    now = time.time()
    fails = [t for t in _login_fails.get(ip, []) if now - t < LOGIN_WINDOW]
    _login_fails[ip] = fails
    return len(fails) >= LOGIN_MAX_FAILS


def _record_fail(ip):
    _login_fails.setdefault(ip, []).append(time.time())


def _form_money(field):
    raw = request.form.get(field, "").strip().replace(" ", "").replace(",", ".")
    try:
        return float(raw) if raw else None
    except ValueError:
        return None


def _order_from_form():
    """Собрать поля заказа и техкарты из формы."""
    order = dict(
        client=request.form.get("client", "").strip(),
        phone=request.form.get("phone", "").strip() or None,
        wedding_date=request.form.get("wedding_date", "").strip() or None,
        venue=request.form.get("venue", "").strip() or None,
        budget=_form_money("budget"),
        prepayment=_form_money("prepayment"),
        status=request.form.get("status", "В работе"),
        source=request.form.get("source", "").strip() or None,
        comment=request.form.get("comment", "").strip() or None,
    )
    spec = dict(
        design=request.form.get("design", "").strip() or None,
        filling=request.form.get("filling", "").strip() or None,
        weight=request.form.get("weight", "").strip() or None,
        tiers=request.form.get("tiers", "").strip() or None,
        color=request.form.get("color", "").strip() or None,
        dummy=request.form.get("dummy", "").strip() or None,
        comment=request.form.get("spec_comment", "").strip() or None,
    )
    return order, spec


# ─────────────────────────── ГЛАВНАЯ ───────────────────────────

@app.route("/")
def index():
    return render_template(
        "dashboard.html",
        stats=logic.dashboard_stats(),
        statuses=logic.status_breakdown(),
        sources=logic.source_breakdown(),
        top=logic.top_clients(5),
        weddings=logic.upcoming_weddings(30),
        revenue=logic.revenue_by_month(),
    )


# ─────────────────────────── ЗАКАЗЫ ───────────────────────────

@app.route("/orders")
def orders():
    status = request.args.get("status") or None
    q = request.args.get("q", "").strip() or None
    due_only = request.args.get("due") == "1"
    source = request.args.get("source") or None
    return render_template(
        "orders.html",
        orders=logic.get_orders(status, q, due_only, source),
        statuses=STATUSES,
        active_status=status,
        q=q or "",
        due_only=due_only,
        source=source,
        photo_counts=logic.photo_counts(),
    )


@app.route("/orders/new", methods=["GET", "POST"])
def new_order():
    if request.method == "POST":
        order, spec = _order_from_form()
        if not order["client"]:
            flash("Имя клиента обязательно.", "error")
            return render_template("order_form.html", order=order, spec=spec,
                                   statuses=STATUSES, mode="new")
        oid = logic.add_order(**order)
        if any(spec.values()):
            logic.set_spec(oid, **spec)
        flash(f"Заказ «{order['client']}» создан.", "ok")
        return redirect(url_for("order_detail", order_id=oid))
    # GET
    return render_template("order_form.html", order={}, spec={},
                           statuses=STATUSES, mode="new")


@app.route("/orders/<int:order_id>")
def order_detail(order_id):
    order = logic.get_order(order_id)
    if order is None:
        flash("Заказ не найден.", "error")
        return redirect(url_for("orders"))
    return render_template("order_detail.html", order=order,
                           spec=order.get("spec"), statuses=STATUSES,
                           photos=logic.get_photos(order_id),
                           payments=logic.get_payments(order_id))


@app.route("/orders/<int:order_id>/payments/add", methods=["POST"])
def add_payment(order_id):
    ok, msg = logic.add_payment(
        order_id,
        request.form.get("amount", ""),
        request.form.get("comment", "").strip() or None,
        request.form.get("pay_date", "").strip() or None,
    )
    flash(msg, "ok" if ok else "error")
    return redirect(url_for("order_detail", order_id=order_id))


@app.route("/payments/<int:payment_id>/delete", methods=["POST"])
def delete_payment(payment_id):
    order_id = logic.delete_payment(payment_id)
    flash("Платёж удалён.", "ok")
    return redirect(url_for("order_detail", order_id=order_id) if order_id else url_for("orders"))


@app.route("/orders/<int:order_id>/edit", methods=["GET", "POST"])
def edit_order(order_id):
    if request.method == "POST":
        order, spec = _order_from_form()
        if not order["client"]:
            flash("Имя клиента обязательно.", "error")
            return render_template("order_form.html", order=dict(order, id=order_id),
                                   spec=spec, statuses=STATUSES, mode="edit")
        logic.update_order(order_id, **order)
        logic.set_spec(order_id, **spec)
        flash("Сохранено.", "ok")
        return redirect(url_for("order_detail", order_id=order_id))

    order = logic.get_order(order_id)
    if order is None:
        flash("Заказ не найден.", "error")
        return redirect(url_for("orders"))
    return render_template("order_form.html", order=order, spec=order.get("spec") or {},
                           statuses=STATUSES, mode="edit")


@app.route("/orders/<int:order_id>/delete", methods=["POST"])
def delete_order(order_id):
    if session.get("role") == "admin":
        logic.delete_order(order_id)
        flash("Заказ удалён.", "ok")
        return redirect(url_for("orders"))
    # сотрудник — не удаляет сам, а отправляет запрос админу
    logic.request_order_delete(order_id, session.get("username"))
    flash("Запрос на удаление отправлен администратору.", "ok")
    return redirect(url_for("order_detail", order_id=order_id))


@app.route("/orders/<int:order_id>/confirm-delete", methods=["POST"])
@admin_required
def confirm_delete(order_id):
    """Админ подтверждает запрос сотрудника — заказ удаляется."""
    logic.delete_order(order_id)
    flash("Заказ удалён.", "ok")
    return redirect(url_for("orders"))


@app.route("/orders/<int:order_id>/cancel-delete", methods=["POST"])
def cancel_delete(order_id):
    """Отменить запрос на удаление (админ — отклоняет, сотрудник — отзывает свой)."""
    logic.cancel_order_delete(order_id)
    flash("Запрос на удаление отменён.", "ok")
    return redirect(url_for("order_detail", order_id=order_id))


@app.route("/orders/<int:order_id>/status", methods=["POST"])
def change_status(order_id):
    status = request.form.get("status")
    if status in STATUSES:
        logic.update_status(order_id, status)
        flash("Статус обновлён.", "ok")
    return redirect(request.referrer or url_for("order_detail", order_id=order_id))


# ─────────────────────────── ФОТО ЗАКАЗОВ ───────────────────────────

@app.route("/orders/<int:order_id>/photos", methods=["POST"])
def upload_photos(order_id):
    files = request.files.getlist("photos")
    saved = 0
    for f in files:
        if not f or not f.filename:
            continue
        ext = os.path.splitext(f.filename)[1].lower()      # сохраняем любое расширение
        stored = f"{order_id}_{uuid.uuid4().hex}{ext}"
        f.save(os.path.join(app.config["UPLOAD_FOLDER"], stored))
        logic.add_photo(order_id, stored, f.filename)
        saved += 1
    flash(f"Загружено фото: {saved}." if saved else "Файлы не выбраны.",
          "ok" if saved else "error")
    return redirect(url_for("order_detail", order_id=order_id))


@app.route("/uploads/<path:filename>")
def uploaded_file(filename):
    return send_from_directory(app.config["UPLOAD_FOLDER"], filename)


@app.route("/photos/<int:photo_id>/delete", methods=["POST"])
def delete_photo(photo_id):
    photo = logic.get_photo(photo_id)
    if not photo:
        abort(404)
    order_id = photo["order_id"]
    filename = logic.delete_photo(photo_id)
    if filename:
        try:
            os.remove(os.path.join(app.config["UPLOAD_FOLDER"], filename))
        except OSError:
            pass
    flash("Фото удалено.", "ok")
    return redirect(url_for("order_detail", order_id=order_id))


@app.route("/orders/export")
def export_orders():
    """Выгрузка заказов в Excel в формате исходного файла."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Заказы"
    headers = ["Клиент", "Телефон", "Дата свадьбы", "Ресторан", "Бюджет",
               "Статус", "Предоплата", "Остаток", "Источник", "Комментарий"]
    ws.append(headers)
    fill = PatternFill("solid", fgColor="D6336C")
    font = Font(bold=True, color="FFFFFF")
    for cell in ws[1]:
        cell.fill = fill
        cell.font = font
        cell.alignment = Alignment(horizontal="center")

    for o in logic.get_orders():
        ws.append([
            o["client"], o["phone"] or "", o["wedding_date"] or "", o["venue"] or "",
            o["budget"] or "", o["status"], o["prepayment"] or "", o["balance"],
            o["source"] or "", o["comment"] or "",
        ])
    for i, w in enumerate([18, 14, 14, 16, 12, 12, 12, 10, 16, 28], start=1):
        ws.column_dimensions[chr(64 + i)].width = w

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True,
                     download_name=f"orders_{date.today().isoformat()}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ─────────────────────────── РОЗЫГРЫШ ───────────────────────────

@app.route("/raffle", methods=["GET", "POST"])
def raffle():
    if not RAFFLE_ENABLED:
        return redirect(url_for("index"))
    winner = None
    participants = []
    if request.method == "POST":
        title = request.form.get("title", "").strip() or "Розыгрыш"
        prize = request.form.get("prize", "").strip() or "—"
        min_budget = _form_money("min_budget") or 0
        weighted = request.form.get("weighted") == "on"
        exclude = request.form.get("exclude") == "on"
        winner, participants = logic.hold_raffle(title, prize, min_budget, weighted, exclude)
        if winner is None:
            flash("Нет подходящих участников — розыгрыш не проведён.", "error")
    return render_template("raffle.html", winner=winner, participants=participants)


@app.route("/history")
def history():
    if not RAFFLE_ENABLED:
        return redirect(url_for("index"))
    return render_template("history.html", rows=logic.raffle_history())


# ─────────────────────────── ВХОД / РЕГИСТРАЦИЯ ───────────────────────────

@app.route("/register", methods=["GET", "POST"])
def register():
    if session.get("user_id"):
        return redirect(url_for("index"))
    # Регистрация открыта только на первом запуске — первый аккаунт становится админом.
    # Дальше новых пользователей заводит админ на странице «Пользователи».
    if logic.users_count() > 0:
        flash("Регистрация закрыта. Новых сотрудников добавляет администратор.", "error")
        return redirect(url_for("login"))
    if request.method == "POST":
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        password2 = request.form.get("password2", "")
        if password != password2:
            flash("Пароли не совпадают.", "error")
        else:
            ok, msg = logic.create_user(username, password, role="admin")
            flash(msg + (" Вы — администратор." if ok else ""), "ok" if ok else "error")
            if ok:
                return redirect(url_for("login"))
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("user_id"):
        return redirect(url_for("index"))
    if request.method == "POST":
        ip = request.remote_addr or "?"
        if _too_many_attempts(ip):
            flash("Слишком много попыток входа. Подожди пару минут.", "error")
            return render_template("login.html", first_run=logic.users_count() == 0)
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        user = logic.verify_user(username, password)
        if user:
            _login_fails.pop(ip, None)
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            session["role"] = user["role"]
            return redirect(url_for("index"))
        _record_fail(ip)
        flash("Неверный логин или пароль.", "error")
    return render_template("login.html", first_run=logic.users_count() == 0)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ─────────────── ПОЛЬЗОВАТЕЛИ (только админ) ───────────────

@app.route("/users")
@admin_required
def users():
    return render_template("users.html", users=logic.get_all_users())


@app.route("/users/add", methods=["POST"])
@admin_required
def add_user():
    username = request.form.get("username", "")
    password = request.form.get("password", "")
    role = request.form.get("role", "employee")
    ok, msg = logic.create_user(username, password, role)
    flash(msg, "ok" if ok else "error")
    return redirect(url_for("users"))


@app.route("/users/<int:user_id>/delete", methods=["POST"])
@admin_required
def remove_user(user_id):
    # нельзя удалить самого себя и нельзя удалить последнего админа
    if user_id == session.get("user_id"):
        flash("Нельзя удалить самого себя.", "error")
        return redirect(url_for("users"))
    target = next((u for u in logic.get_all_users() if u["id"] == user_id), None)
    if target and target["role"] == "admin" and logic.count_admins() <= 1:
        flash("Нельзя удалить последнего администратора.", "error")
        return redirect(url_for("users"))
    logic.delete_user(user_id)
    flash("Пользователь удалён.", "ok")
    return redirect(url_for("users"))


# ─────────────── ЗАРПЛАТА (только админ) ───────────────

@app.route("/payroll")
@admin_required
def payroll():
    by_person, total = logic.payroll_totals()
    return render_template("payroll.html",
                           entries=logic.get_payroll(),
                           by_person=by_person, total=total,
                           kinds=logic.PAYROLL_KINDS)


@app.route("/payroll/add", methods=["POST"])
@admin_required
def add_payroll():
    ok, msg = logic.add_payroll(
        request.form.get("person", ""),
        request.form.get("kind", "Прочее"),
        request.form.get("amount", ""),
        request.form.get("comment", "").strip() or None,
        request.form.get("pay_date", "").strip() or None,
    )
    flash(msg, "ok" if ok else "error")
    return redirect(url_for("payroll"))


@app.route("/payroll/<int:entry_id>/delete", methods=["POST"])
@admin_required
def remove_payroll(entry_id):
    logic.delete_payroll(entry_id)
    flash("Запись удалена.", "ok")
    return redirect(url_for("payroll"))


# ─────────────────────────── PWA ───────────────────────────

@app.route("/manifest.webmanifest")
def manifest():
    return send_from_directory("static", "manifest.webmanifest",
                               mimetype="application/manifest+json")


@app.route("/sw.js")
def service_worker():
    # отдаём из корня, чтобы зона действия SW охватывала весь сайт
    resp = send_from_directory("static", "sw.js", mimetype="application/javascript")
    resp.headers["Service-Worker-Allowed"] = "/"
    return resp


if __name__ == "__main__":
    # debug по умолчанию ВЫКЛЮЧЕН (безопасно для внешнего доступа).
    # Для локальной разработки: DEBUG=1 python app.py
    debug = os.environ.get("DEBUG", "0") == "1"
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=debug)