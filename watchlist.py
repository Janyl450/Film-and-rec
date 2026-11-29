"""ФТ-1.5. Управление списком «Буду смотреть» и историей просмотров (п. 4.3.4 ТЗ)."""
from flask import Blueprint, flash, redirect, request, session, url_for

from dbutil import db_cursor
from helpers import decorate_film, login_required

watchlist_bp = Blueprint("watchlist", __name__)

VALID_TYPES = {"want", "watched"}
LABELS = {
    "want": "список «Буду смотреть»",
    "watched": "историю просмотров",
}


def ensure_watchlist_table():
    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS user_lists (
                id SERIAL PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                film_id INTEGER NOT NULL REFERENCES films(id) ON DELETE CASCADE,
                list_type VARCHAR(20) NOT NULL CHECK (list_type IN ('want', 'watched')),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (user_id, film_id)
            );
            """
        )
        cur.execute(
            """
            ALTER TABLE user_lists
            ADD COLUMN IF NOT EXISTS created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP;
            """
        )
        cur.execute(
            """
            ALTER TABLE user_lists
            DROP CONSTRAINT IF EXISTS user_lists_list_type_check;
            """
        )
        cur.execute(
            """
            ALTER TABLE user_lists
            ADD CONSTRAINT user_lists_list_type_check
            CHECK (list_type IN ('want', 'watched', 'watchlist', 'to_watch', 'want_to_watch', 'planned'));
            """
        )


def get_film_list_status(user_id, film_id):
    """Возвращает 'want', 'watched' или None для пары пользователь + фильм."""
    ensure_watchlist_table()
    with db_cursor() as cur:
        cur.execute(
            "SELECT list_type FROM user_lists WHERE user_id = %s AND film_id = %s;",
            (user_id, film_id),
        )
        row = cur.fetchone()
    return row["list_type"] if row else None


def get_user_lists(user_id):
    """Возвращает словарь {'want': [...], 'watched': [...]} с фильмами пользователя."""
    ensure_watchlist_table()
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT f.id, f.title, f.genres, f.year, f.country, f.duration, f.poster_url,
                   ul.list_type, ul.created_at AS added_at
            FROM user_lists ul
            JOIN films f ON f.id = ul.film_id
            WHERE ul.user_id = %s
            ORDER BY ul.created_at DESC;
            """,
            (user_id,),
        )
        rows = cur.fetchall()

    result = {"want": [], "watched": []}
    for row in rows:
        item = decorate_film(row)
        item["added_at"] = row["added_at"]
        if row["list_type"] in result:
            result[row["list_type"]].append(item)
    return result


@watchlist_bp.route("/watchlist/<int:film_id>", methods=["POST"])
@login_required
def toggle(film_id):
    ensure_watchlist_table()
    list_type = request.form.get("list_type", "").strip()
    if list_type not in VALID_TYPES:
        flash("Неизвестный тип списка.", "error")
        return redirect(url_for("reviews.film_page", film_id=film_id))

    user_id = session["user"]["id"]
    with db_cursor(commit=True) as cur:
        cur.execute("SELECT 1 FROM films WHERE id = %s;", (film_id,))
        if not cur.fetchone():
            flash("Фильм не найден.", "error")
            return redirect(url_for("reviews.index"))

        cur.execute(
            "SELECT list_type FROM user_lists WHERE user_id = %s AND film_id = %s;",
            (user_id, film_id),
        )
        existing = cur.fetchone()

        if existing and existing["list_type"] == list_type:
            cur.execute(
                "DELETE FROM user_lists WHERE user_id = %s AND film_id = %s;",
                (user_id, film_id),
            )
            flash(f"Фильм убран из {LABELS[list_type]}.", "success")
        elif existing:
            cur.execute(
                """
                UPDATE user_lists
                SET list_type = %s, created_at = CURRENT_TIMESTAMP
                WHERE user_id = %s AND film_id = %s;
                """,
                (list_type, user_id, film_id),
            )
            flash(f"Фильм добавлен в {LABELS[list_type]}.", "success")
        else:
            cur.execute(
                """
                INSERT INTO user_lists (user_id, film_id, list_type)
                VALUES (%s, %s, %s);
                """,
                (user_id, film_id, list_type),
            )
            flash(f"Фильм добавлен в {LABELS[list_type]}.", "success")

    next_url = request.form.get("next") or url_for("reviews.film_page", film_id=film_id)
    return redirect(next_url)