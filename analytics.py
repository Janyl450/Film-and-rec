"""ФТ-2.5. Счётчик просмотров, аналитика автора и выгрузка отчёта в CSV (п. 4.9.2 ТЗ).

Просмотры хранятся в отдельной таблице film_views (в чужие таблицы колонки не добавляем).
Один зритель за 30 минут засчитывается один раз; просмотры самого автора не считаются.
"""
import csv
import io
from datetime import datetime

from flask import Blueprint, Response, render_template, session

from dbutil import db_cursor
from films import author_required
from rating import ratings_for

analytics_bp = Blueprint("analytics", __name__)

WANT_TYPES = ("want", "watchlist", "to_watch", "want_to_watch", "planned")
VIEW_WINDOW_MIN = 30

_DDL = """
CREATE TABLE IF NOT EXISTS film_views (
    id SERIAL PRIMARY KEY,
    film_id INTEGER NOT NULL REFERENCES films(id) ON DELETE CASCADE,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    viewed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_film_views_film ON film_views(film_id, viewed_at);
"""
_ready = False


def ensure_tables():
    global _ready
    if _ready:
        return
    with db_cursor(commit=True) as cur:
        cur.execute(_DDL)
    _ready = True


def record_view(film_id, user_id):
    """+1 просмотр фильма. Свои просмотры автора и повторы за 30 минут не считаются."""
    ensure_tables()
    with db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO film_views (film_id, user_id) "
            "SELECT f.id, %s FROM films f WHERE f.id = %s "
            " AND f.author_id IS DISTINCT FROM %s "
            " AND NOT EXISTS (SELECT 1 FROM film_views v WHERE v.film_id = f.id AND v.user_id = %s "
            "   AND v.viewed_at > CURRENT_TIMESTAMP - make_interval(mins => %s));",
            (user_id, film_id, user_id, user_id, VIEW_WINDOW_MIN))


def collect_stats(author_id):
    """Статистика по всем фильмам автора. Возвращает (список фильмов, итоги)."""
    ensure_tables()
    with db_cursor() as cur:
        cur.execute("SELECT id, title, year FROM films WHERE author_id = %s ORDER BY created_at DESC, id DESC;",
                    (author_id,))
        films = cur.fetchall()
        ids = [f["id"] for f in films]
        views, bookmarks, watched, dist = {}, {}, {}, {}
        if ids:
            cur.execute("SELECT film_id, COUNT(*) AS n, COUNT(DISTINCT user_id) AS u FROM film_views "
                        "WHERE film_id = ANY(%s) GROUP BY film_id;", (ids,))
            views = {r["film_id"]: (r["n"], r["u"]) for r in cur.fetchall()}
            cur.execute("SELECT film_id, list_type, COUNT(*) AS n FROM user_lists "
                        "WHERE film_id = ANY(%s) GROUP BY film_id, list_type;", (ids,))
            for r in cur.fetchall():
                target = bookmarks if r["list_type"] in WANT_TYPES else watched if r["list_type"] == "watched" else None
                if target is not None:
                    target[r["film_id"]] = target.get(r["film_id"], 0) + r["n"]
            cur.execute("SELECT film_id, ROUND(overall_score)::int AS bucket, COUNT(*) AS n FROM reviews "
                        "WHERE status = 'approved' AND film_id = ANY(%s) GROUP BY film_id, bucket;", (ids,))
            for r in cur.fetchall():
                dist.setdefault(r["film_id"], {})[min(max(r["bucket"], 1), 10)] = r["n"]
    ratings = ratings_for(ids)
    for f in films:
        i = f["id"]
        f["views"], f["viewers"] = views.get(i, (0, 0))
        f["bookmarks"] = bookmarks.get(i, 0)
        f["watched"] = watched.get(i, 0)
        f["rating"] = ratings[i]
        f["dist"] = [dist.get(i, {}).get(score, 0) for score in range(1, 11)]
        f["reviews"] = sum(f["dist"])
        f["dist_max"] = max(f["dist"]) or 1
    totals = {"films": len(films), "views": sum(f["views"] for f in films),
              "bookmarks": sum(f["bookmarks"] for f in films),
              "reviews": sum(f["reviews"] for f in films)}
    return films, totals


@analytics_bp.route("/analytics")
@author_required
def index():
    films, totals = collect_stats(session["user"]["id"])
    return render_template("analytics/index.html", films=films, totals=totals)


def _safe_cell(value):
    """Защита от формул в Excel: ячейка не должна начинаться с = + - @."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


@analytics_bp.route("/analytics/export.csv")
@author_required
def export_csv():
    films, _ = collect_stats(session["user"]["id"])
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow(["ID", "Название", "Год", "Просмотры", "Уникальные зрители", "Хочу посмотреть",
                     "Просмотрено", "Отзывов", "Взвешенный рейтинг", "Средняя оценка"]
                    + [f"Оценка {n}" for n in range(1, 11)])
    for f in films:
        r = f["rating"]
        writer.writerow([f["id"], _safe_cell(f["title"]), f["year"] or "", f["views"], f["viewers"],
                         f["bookmarks"], f["watched"], f["reviews"],
                         "" if r["value"] is None else str(r["value"]).replace(".", ","),
                         "" if r["average"] is None else str(r["average"]).replace(".", ",")] + f["dist"])
    name = f"report_{datetime.now():%Y%m%d}.csv"
    # BOM нужен, чтобы Excel правильно открыл русский текст; разделитель «;» — для русской локали
    return Response("﻿" + out.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})
