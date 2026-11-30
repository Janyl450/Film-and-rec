"""Проверка ФТ-2.4 (похожие фильмы, подборки) и ФТ-2.5 (просмотры, аналитика, CSV).
Запуск:  python test_ft24_25.py     Нужен PostgreSQL; тестовые данные в конце удаляются."""
import csv
import io
import uuid

from app import app
from dbutil import db_cursor
from models import hash_password, init_user_storage
from schema import init_extra_tables

TAG = uuid.uuid4().hex[:6]
P = f"[тест{TAG}]"


def ok(text):
    print("OK:", text)


def user(role, approved=False):
    email = f"t{TAG}_{role}_{uuid.uuid4().hex[:4]}@example.com"
    with db_cursor(commit=True) as cur:
        cur.execute("INSERT INTO users (email, password_hash, role, name) VALUES (%s, %s, %s, %s) RETURNING id;",
                    (email, hash_password("Test12345"), role, f"Тест {role}"))
        uid = cur.fetchone()["id"]
        if approved:
            cur.execute("INSERT INTO author_applications (user_id, portfolio_url, about, status) "
                        "VALUES (%s, 'https://example.com', 'Тестовый автор', 'approved');", (uid,))
    return uid, email


def film(title, genres, director, author_id=None, year=2000):
    with db_cursor(commit=True) as cur:
        cur.execute("INSERT INTO films (title, genres, director, year, country, duration, author_id) "
                    "VALUES (%s, %s, %s, %s, 'США', 100, %s) RETURNING id;",
                    (f"{P} {title}", genres, director, year, author_id))
        return cur.fetchone()["id"]


def login(client, email):
    client.get("/login")
    with client.session_transaction() as s:
        token = s.get("_csrf") or "x"
        s["_csrf"] = token
    r = client.post("/login", data={"email": email, "password": "Test12345", "_csrf": token})
    assert r.status_code == 302, r.status_code
    client.get("/")  # после входа сессия очищается; новая страница выдаёт свежий CSRF-токен
    with client.session_transaction() as s:
        return s["_csrf"]


def count_views(film_id):
    with db_cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM film_views WHERE film_id = %s;", (film_id,))
        return cur.fetchone()["n"]


def cleanup():
    with db_cursor(commit=True) as cur:
        cur.execute("DELETE FROM collections WHERE title LIKE %s;", (f"{P}%",))
        cur.execute("DELETE FROM films WHERE title LIKE %s;", (f"{P}%",))
        cur.execute("DELETE FROM users WHERE email LIKE %s;", (f"t{TAG}\\_%",))


def run():
    app.config["TESTING"] = True
    assert init_user_storage()
    init_extra_tables()
    author_id, author_email = user("author", approved=True)
    raw_id, raw_email = user("author")           # автор без подтверждения
    viewer_id, viewer_email = user("viewer")
    viewer2_id, viewer2_email = user("viewer")

    base = film("Основа", "Драма, Триллер", "Нолан-" + TAG, author_id)
    same_dir = film("Тот же режиссёр", "Комедия", "Нолан-" + TAG, author_id)
    two_genres = film("Два жанра", "Драма, Триллер, Боевик", "Другой", author_id)
    one_genre = film("Один жанр", "Драма", "Третий", author_id)
    mel = film("Мелодрама", "Мелодрама", "Четвёртый", author_id)   # не «Драма»
    nothing = film("Без общего", "Ужасы", "Пятый", author_id)
    extra = [film(f"Ещё {i}", "Драма", "Шестой") for i in range(3)]

    # ---------- похожие фильмы ----------
    c = app.test_client()
    csrf = login(c, viewer_email)
    html = c.get(f"/reviews/{base}").get_data(as_text=True)
    assert "Похожие фильмы" in html
    assert html.count('class="similar-card"') == 4, html.count('class="similar-card"')
    block = html.split("Похожие фильмы")[1].split("</section>")[0]
    assert f"{P} Основа" not in block, "сам фильм попал в похожие"
    assert f"{P} Мелодрама" not in block, "«Мелодрама» не должна совпадать с «Драма»"
    assert f"{P} Без общего" not in block
    ok("4 похожих фильма на странице; без самого фильма и без чужих жанров")

    top = [f"{P} Два жанра", f"{P} Тот же режиссёр"]
    assert all(t in block for t in top), "самые близкие должны быть в списке"
    ok("на первых местах фильмы с большим числом совпадений и тот же режиссёр")

    with db_cursor(commit=True) as cur:
        cur.execute("INSERT INTO hidden_films (user_id, film_id) VALUES (%s, %s);", (viewer_id, two_genres))
    block = c.get(f"/reviews/{base}").get_data(as_text=True).split("Похожие фильмы")[1].split("</section>")[0]
    assert f"{P} Два жанра" not in block
    ok("скрытые пользователем фильмы не рекомендуются")

    lonely = film("Одинокий", "Документальный", "Никто")
    html = c.get(f"/reviews/{lonely}").get_data(as_text=True)
    assert "Похожие фильмы" not in html
    ok("нет совпадений — блок «Похожие фильмы» не показывается")

    # ---------- просмотры ----------
    assert count_views(base) == 1, count_views(base)  # первый вход viewer
    c.get(f"/reviews/{base}")
    assert count_views(base) == 1, "повтор за 30 минут не должен считаться"
    ok("просмотр засчитывается +1, повтор за 30 минут — нет")
    c2 = app.test_client(); login(c2, viewer2_email); c2.get(f"/reviews/{base}")
    assert count_views(base) == 2
    ok("другой зритель даёт ещё +1")
    ca = app.test_client(); login(ca, author_email); ca.get(f"/reviews/{base}")
    assert count_views(base) == 2
    ok("просмотры самого автора не считаются")
    anon = app.test_client(); r = anon.get(f"/reviews/{base}")
    assert r.status_code == 302 and count_views(base) == 2
    ok("гость на страницу фильма не попадает, просмотр не пишется")
    c.get("/reviews/999999999")
    ok("несуществующий фильм: без ошибок")

    # закладки и оценки для аналитики
    with db_cursor(commit=True) as cur:
        cur.execute("DELETE FROM user_lists WHERE film_id = %s;", (base,))
    for uid, lt in ((viewer_id, "want"), (viewer2_id, "watched")):
        c_ = c if uid == viewer_id else c2
        with c_.session_transaction() as s:
            tok = s["_csrf"]
        c_.post(f"/watchlist/{base}", data={"list_type": lt, "_csrf": tok})
    with db_cursor(commit=True) as cur:
        cur.execute("INSERT INTO reviews (film_id, user_id, plot_score, acting_score, visual_score, overall_score, text, status) "
                    "VALUES (%s, %s, 8, 8, 8, 8.0, 'Хороший фильм, рекомендую', 'approved'), "
                    "(%s, %s, 6, 6, 6, 6.0, 'Ничего особенного, но смотрибельно', 'pending');",
                    (base, viewer_id, base, viewer2_id))

    # ---------- аналитика автора ----------
    html = ca.get("/analytics").get_data(as_text=True)
    assert ca.get("/analytics").status_code == 200
    row = html.split(f"{P} Основа")[1].split("</section>")[0]
    assert "Просмотров: <b>2</b>" in row, row[:300]
    assert "«Буду смотреть»: <b>1</b>" in row and "просмотрено: <b>1</b>" in row
    assert "отзывов: <b>1</b>" in row, "pending-отзыв не должен учитываться"
    ok("аналитика: просмотры, закладки, одобренные отзывы, распределение оценок")
    assert 'dist-col' in row
    for who, cl in (("зритель", c), ("гость", anon), ("неподтверждённый автор", None)):
        if cl is None:
            cl = app.test_client(); login(cl, raw_email)
        r = cl.get("/analytics")
        assert r.status_code == 302, (who, r.status_code)
    ok("аналитика закрыта для зрителей, гостей и неподтверждённых авторов")

    # ---------- CSV ----------
    with db_cursor(commit=True) as cur:
        cur.execute("UPDATE films SET title = %s WHERE id = %s;", ("=cmd|' /C calc'!A0 " + P, nothing))
    r = ca.get("/analytics/export.csv")
    assert r.status_code == 200 and "text/csv" in r.headers["Content-Type"]
    assert "attachment" in r.headers["Content-Disposition"]
    text = r.get_data(as_text=True)
    assert text.startswith("﻿")
    rows = list(csv.reader(io.StringIO(text.lstrip("﻿")), delimiter=";"))
    assert rows[0][:4] == ["ID", "Название", "Год", "Просмотры"], rows[0]
    mine = next(x for x in rows[1:] if x[0] == str(base))
    assert mine[3] == "2" and mine[5] == "1" and mine[6] == "1" and mine[7] == "1", mine
    assert mine[8] != "" and mine[9] == "8,0", mine
    assert mine[10 + 7] == "1", mine   # оценка 8
    evil = next(x for x in rows[1:] if x[0] == str(nothing))
    assert evil[1].startswith("'="), evil[1]
    assert app.test_client().get("/analytics/export.csv").status_code == 302
    ok("CSV: заголовки, числа, русский Excel (BOM и «;»), защита от формул, доступ только автору")

    # ---------- подборки ----------
    assert app.test_client().get("/collections").status_code == 200
    ok("список подборок открыт гостям")
    assert c.get("/collections/new").status_code == 302
    r = c.post("/collections/new", data={"title": "Хак", "film": [base], "_csrf": csrf})
    assert r.status_code == 302
    rc = app.test_client(); login(rc, raw_email)
    assert rc.get("/collections/new").status_code == 302
    ok("создавать подборки нельзя зрителю и неподтверждённому автору")

    with ca.session_transaction() as s:
        tok = s["_csrf"]
    html = ca.get("/collections/new").get_data(as_text=True)
    assert ca.get("/collections/new").status_code == 200 and "pick-list" in html
    r = ca.post("/collections/new", data={"title": "ab", "film": [], "_csrf": tok})
    assert r.status_code == 200 and "Выберите хотя бы один фильм" in r.get_data(as_text=True)
    ok("форма подборки проверяет название и пустой список фильмов")
    r = ca.post("/collections/new", data={"title": f"{P} Триллеры", "description": "Для вечера",
                                           "film": [base, two_genres, base, 99999999], "_csrf": tok})
    assert r.status_code == 302, r.status_code
    cid = int(r.headers["Location"].rstrip("/").split("/")[-1])
    page = app.test_client().get(f"/collections/{cid}")
    html = page.get_data(as_text=True)
    assert page.status_code == 200 and f"{P} Основа" in html and f"{P} Два жанра" in html
    with db_cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM collection_films WHERE collection_id = %s;", (cid,))
        assert cur.fetchone()["n"] == 2
    ok("подборка опубликована; повторы и несуществующие фильмы отброшены; видна гостям")
    assert f"{P} Триллеры" in app.test_client().get("/collections").get_data(as_text=True)

    r = ca.post(f"/collections/{cid}/edit", data={"title": f"{P} Триллеры 2", "film": [base], "_csrf": tok})
    assert r.status_code == 302
    html = ca.get(f"/collections/{cid}").get_data(as_text=True)
    assert f"{P} Триллеры 2" in html and f"{P} Два жанра" not in html
    ok("автор меняет свою подборку")

    other_id, other_email = user("author", approved=True)
    co = app.test_client(); login(co, other_email)
    assert co.get(f"/collections/{cid}/edit").status_code == 403
    with co.session_transaction() as s:
        t2 = s["_csrf"]
    assert co.post(f"/collections/{cid}/delete", data={"_csrf": t2}).status_code == 403
    ok("чужую подборку нельзя ни менять, ни удалять")
    assert app.test_client().get("/collections/99999999").status_code == 404
    r = ca.post(f"/collections/{cid}/delete", data={"_csrf": tok})
    assert r.status_code == 302 and app.test_client().get(f"/collections/{cid}").status_code == 404
    ok("владелец удаляет подборку")

    html = ca.get("/").get_data(as_text=True)
    assert "Подборки" in html and "Аналитика" in html
    ok("в меню есть «Подборки» и (для автора) «Аналитика»")
    print("\nВсе проверки ФТ-2.4 и ФТ-2.5 пройдены ✔")


if __name__ == "__main__":
    try:
        run()
    finally:
        cleanup()
