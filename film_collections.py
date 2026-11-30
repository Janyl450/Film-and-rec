"""ФТ-2.4. Похожие фильмы и авторские подборки (п. 4.3.5 и 4.4.3 ТЗ).

* similar_films(film_id, user_id) — 4 фильма с общими жанрами или тем же режиссёром;
  показывается внизу страницы фильма (templates/_similar.html).
* Подборки: смотреть их могут все, создавать и менять — только подтверждённые авторы
  (is_confirmed_author), удалять — владелец или администратор.
"""
from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from dbutil import db_cursor
from films import author_required
from helpers import decorate_film, forbidden, login_required
from matching import split_genres
from rating import ratings_for

collections_bp = Blueprint("film_collections", __name__)

TITLE_MIN, TITLE_MAX, DESC_MAX, MAX_FILMS = 3, 150, 1000, 30

_DDL = """
CREATE TABLE IF NOT EXISTS collections (
    id SERIAL PRIMARY KEY,
    author_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title VARCHAR(150) NOT NULL,
    description TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS collection_films (
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    film_id INTEGER NOT NULL REFERENCES films(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (collection_id, film_id)
);
"""
_ready = False


def ensure_tables():
    """Те же таблицы, что в sync_db.py; повторный запуск безопасен."""
    global _ready
    if _ready:
        return
    with db_cursor(commit=True) as cur:
        cur.execute(_DDL)
    _ready = True


# ---------- похожие фильмы ----------
def similar_films(film_id, user_id=None, limit=4):
    """Фильмы с общими жанрами (по 1 баллу за жанр) или тем же режиссёром (+2 балла).
    Скрытые пользователем фильмы не показываются. Фильмов без совпадений в списке нет."""
    with db_cursor() as cur:
        cur.execute("SELECT genres, director FROM films WHERE id = %s;", (film_id,))
        base = cur.fetchone()
        if base is None:
            return []
        genres = split_genres(base["genres"])
        director = (base["director"] or "").strip()
        cur.execute(
            "SELECT * FROM ("
            " SELECT f.id, f.title, f.genres, f.year, f.country, f.director, f.duration, f.poster_url,"
            "  (CASE WHEN %s <> '' AND btrim(f.director) = %s THEN 2 ELSE 0 END"
            "   + (SELECT COUNT(*) FROM unnest(regexp_split_to_array(COALESCE(f.genres, ''), '\\s*,\\s*')) g"
            "      WHERE btrim(g) = ANY(%s::text[]))) AS score"
            " FROM films f WHERE f.id <> %s"
            "  AND NOT EXISTS (SELECT 1 FROM hidden_films h WHERE h.user_id = %s AND h.film_id = f.id)"
            ") t WHERE score > 0 ORDER BY score DESC, year DESC NULLS LAST, id DESC LIMIT %s;",
            (director, director, genres, film_id, user_id or 0, limit))
        films = [decorate_film(f) for f in cur.fetchall()]
    ratings = ratings_for([f["id"] for f in films])
    for f in films:
        f["rating_info"] = ratings[f["id"]]
    return films


# ---------- подборки ----------
def _parse_form():
    """Возвращает (значения, ошибки). Фильмы — только существующие, без повторов."""
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    errors = []
    if not (TITLE_MIN <= len(title) <= TITLE_MAX):
        errors.append(f"Название подборки: от {TITLE_MIN} до {TITLE_MAX} символов.")
    if len(description) > DESC_MAX:
        errors.append(f"Описание слишком длинное: не больше {DESC_MAX} символов.")
    ids = []
    for raw in request.form.getlist("film"):
        if raw.isascii() and raw.isdigit() and int(raw) not in ids:
            ids.append(int(raw))
    if not ids:
        errors.append("Выберите хотя бы один фильм.")
    elif len(ids) > MAX_FILMS:
        errors.append(f"В подборке не больше {MAX_FILMS} фильмов.")
    return {"title": title, "description": description, "film_ids": ids}, errors


def _all_films(cur):
    cur.execute("SELECT id, title, year FROM films ORDER BY title LIMIT 500;")
    return cur.fetchall()


def _load(cur, collection_id):
    cur.execute("SELECT c.*, u.name, u.email FROM collections c JOIN users u ON u.id = c.author_id "
                "WHERE c.id = %s;", (collection_id,))
    row = cur.fetchone()
    if row:
        row["author_name"] = row["name"] or row["email"].split("@")[0]
    return row


def _save_films(cur, collection_id, film_ids):
    cur.execute("DELETE FROM collection_films WHERE collection_id = %s;", (collection_id,))
    cur.execute("SELECT id FROM films WHERE id = ANY(%s);", (film_ids,))
    existing = {r["id"] for r in cur.fetchall()}
    for position, fid in enumerate(i for i in film_ids if i in existing):
        cur.execute("INSERT INTO collection_films (collection_id, film_id, position) VALUES (%s, %s, %s);",
                    (collection_id, fid, position))


@collections_bp.route("/collections")
def index():
    ensure_tables()
    with db_cursor() as cur:
        cur.execute("SELECT c.id, c.title, c.description, c.created_at, u.name, u.email,"
                    " (SELECT COUNT(*) FROM collection_films cf WHERE cf.collection_id = c.id) AS films_count"
                    " FROM collections c JOIN users u ON u.id = c.author_id"
                    " ORDER BY c.created_at DESC, c.id DESC LIMIT 100;")
        items = cur.fetchall()
    for c in items:
        c["author_name"] = c["name"] or c["email"].split("@")[0]
    can_create = False
    user = session.get("user")
    if user and user.get("role") == "author":
        from author_applications import is_confirmed_author
        can_create = is_confirmed_author(user["id"])
    return render_template("collections/index.html", items=items, can_create=can_create)


@collections_bp.route("/collections/<int:collection_id>")
def view(collection_id):
    ensure_tables()
    with db_cursor() as cur:
        collection = _load(cur, collection_id)
        if collection is None:
            abort(404)
        cur.execute("SELECT f.id, f.title, f.genres, f.year, f.country, f.director, f.duration, f.poster_url"
                    " FROM collection_films cf JOIN films f ON f.id = cf.film_id"
                    " WHERE cf.collection_id = %s ORDER BY cf.position, f.title;", (collection_id,))
        films = [decorate_film(f) for f in cur.fetchall()]
    ratings = ratings_for([f["id"] for f in films])
    for f in films:
        f["rating_info"] = ratings[f["id"]]
    user = session.get("user") or {}
    can_edit = user.get("id") == collection["author_id"] and user.get("role") == "author"
    can_delete = can_edit or user.get("role") == "admin"
    return render_template("collections/view.html", c=collection, films=films,
                           can_edit=can_edit, can_delete=can_delete)


@collections_bp.route("/collections/new", methods=["GET", "POST"])
@author_required
def create():
    ensure_tables()
    values = {"title": "", "description": "", "film_ids": []}
    if request.method == "POST":
        values, errors = _parse_form()
        if errors:
            for message in errors:
                flash(message, "error")
        else:
            with db_cursor(commit=True) as cur:
                cur.execute("INSERT INTO collections (author_id, title, description) "
                            "VALUES (%s, %s, %s) RETURNING id;",
                            (session["user"]["id"], values["title"], values["description"] or None))
                new_id = cur.fetchone()["id"]
                _save_films(cur, new_id, values["film_ids"])
            flash("Подборка опубликована.", "success")
            return redirect(url_for("film_collections.view", collection_id=new_id))
    with db_cursor() as cur:
        films = _all_films(cur)
    return render_template("collections/form.html", values=values, films=films, editing=False)


@collections_bp.route("/collections/<int:collection_id>/edit", methods=["GET", "POST"])
@author_required
def edit(collection_id):
    ensure_tables()
    with db_cursor() as cur:
        collection = _load(cur, collection_id)
        films = _all_films(cur)
        if collection is None:
            abort(404)
        if collection["author_id"] != session["user"]["id"]:
            return forbidden("Менять можно только свои подборки.")
        cur.execute("SELECT film_id FROM collection_films WHERE collection_id = %s;", (collection_id,))
        current_ids = [r["film_id"] for r in cur.fetchall()]
    values = {"title": collection["title"], "description": collection["description"] or "",
              "film_ids": current_ids}
    if request.method == "POST":
        values, errors = _parse_form()
        if errors:
            for message in errors:
                flash(message, "error")
        else:
            with db_cursor(commit=True) as cur:
                cur.execute("UPDATE collections SET title = %s, description = %s WHERE id = %s;",
                            (values["title"], values["description"] or None, collection_id))
                _save_films(cur, collection_id, values["film_ids"])
            flash("Подборка сохранена.", "success")
            return redirect(url_for("film_collections.view", collection_id=collection_id))
    return render_template("collections/form.html", values=values, films=films, editing=True,
                           collection=collection)


@collections_bp.route("/collections/<int:collection_id>/delete", methods=["POST"])
@login_required
def delete(collection_id):
    ensure_tables()
    user = session["user"]
    with db_cursor(commit=True) as cur:
        collection = _load(cur, collection_id)
        if collection is None:
            abort(404)
        if user["role"] != "admin" and collection["author_id"] != user["id"]:
            return forbidden("Удалять можно только свои подборки.")
        cur.execute("DELETE FROM collections WHERE id = %s;", (collection_id,))
    flash("Подборка удалена.", "success")
    return redirect(url_for("film_collections.index"))
