"""ФТ-2.1. Добавление и управление карточкой фильма (роли «Автор» и «Администратор»).
Страницы:
  /films/my              — список «Мои фильмы» (только добавленные автором)
  /films/new             — форма «Добавить фильм» (автор и админ)
  /films/<id>/edit       — редактирование карточки (админ — любую, автор — свою или незаполненную)
"""
import os
from functools import wraps
from flask import (Blueprint, current_app, flash, redirect, render_template,
                   request, session, url_for)
from database import connect_to_database
from author_applications import is_confirmed_author
from rating import ratings_for

films_bp = Blueprint("films", __name__)

GENRES = [
    "Драма", "Комедия", "Триллер", "Боевик", "Фантастика", "Фэнтези",
    "Ужасы", "Детектив", "Мелодрама", "Приключения", "Анимация",
    "Криминал", "Исторический", "Документальный",
]
MIN_YEAR, MAX_YEAR = 1888, 2100
MAX_DURATION = 10000
MAX_VIDEO_BYTES = 500 * 1024 * 1024
MAX_POSTER_BYTES = 10 * 1024 * 1024
ALLOWED_POSTER_EXTS = {".jpg", ".jpeg", ".jfif", ".png", ".webp", ".gif", ".avif"}

POSTER_FIT_OPTIONS = [
    ("cover-center", "Заполнить рамку по центру (стандарт)"),
    ("cover-top", "Выровнять по верху (чтобы не обрезать лица)"),
    ("cover-zoom", "Увеличить масштаб (убрать края / поля)"),
    ("contain", "Вписать целиком без обрезки"),
]
VALID_POSTER_FITS = {code for code, _ in POSTER_FIT_OPTIONS}

FILM_FIELDS = (
    "id, title, genres, year, country, director, actors, duration, "
    "description, trailer_url, poster_url, poster_fit, author_id, created_at"
)


# ---------- база данных ----------
def _row_to_dict(row):
    keys = [k.strip() for k in FILM_FIELDS.split(",")]
    return dict(zip(keys, row))


def _is_incomplete_film(film):
    """Незаполненная системная карточка, которую автор может помочь дополнить."""
    return (
        film.get("author_id") is None
        or not (film.get("description") or "").strip()
        or not (film.get("poster_url") or "").strip()
        or not (film.get("genres") or "").strip()
    )


def init_films_storage():
    """Создаёт таблицу films и недостающие колонки, если их ещё нет."""
    connection = connect_to_database()
    if not connection:
        return False
    cursor = connection.cursor()
    try:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS films (
                id SERIAL PRIMARY KEY,
                title VARCHAR NOT NULL,
                genres TEXT,
                year INTEGER,
                country VARCHAR,
                director VARCHAR,
                actors TEXT,
                duration INTEGER,
                description TEXT,
                trailer_url VARCHAR,
                poster_url VARCHAR,
                poster_fit VARCHAR DEFAULT 'cover-center',
                author_id INTEGER REFERENCES users(id),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        cursor.execute(
            "ALTER TABLE films ADD COLUMN IF NOT EXISTS poster_fit VARCHAR DEFAULT 'cover-center';"
        )
        connection.commit()
        return True
    except Exception as error:
        connection.rollback()
        print("Ошибка создания таблицы films:", error)
        return False
    finally:
        cursor.close()
        connection.close()


def _values(data):
    return (data["title"], data["genres"], data["year"], data["country"],
            data["director"], data["actors"], data["duration"],
            data["description"], data["trailer_url"], data["poster_url"],
            data["poster_fit"])


def create_film(user, data):
    """Добавляет фильм. Для автора привязывает к его профилю, для админа — в общую базу."""
    author_id = None if user.get("role") == "admin" else user["id"]
    connection = connect_to_database()
    if not connection:
        return None
    cursor = connection.cursor()
    try:
        cursor.execute(
            "INSERT INTO films (title, genres, year, country, director, actors, "
            "duration, description, trailer_url, poster_url, poster_fit, author_id) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id;",
            _values(data) + (author_id,),
        )
        film_id = cursor.fetchone()[0]
        connection.commit()
        return film_id
    except Exception as error:
        connection.rollback()
        print("Ошибка добавления фильма:", error)
        return None
    finally:
        cursor.close()
        connection.close()


def get_film(film_id):
    """Возвращает фильм словарём или None, если его нет."""
    connection = connect_to_database()
    if not connection:
        return None
    cursor = connection.cursor()
    try:
        cursor.execute(f"SELECT {FILM_FIELDS} FROM films WHERE id = %s;", (film_id,))
        row = cursor.fetchone()
        return _row_to_dict(row) if row else None
    except Exception as error:
        print("Ошибка чтения фильма:", error)
        return None
    finally:
        cursor.close()
        connection.close()


def list_films_by_author(author_id):
    """Только фильмы, добавленные этим автором с нуля."""
    connection = connect_to_database()
    if not connection:
        return None
    cursor = connection.cursor()
    try:
        cursor.execute(
            f"SELECT {FILM_FIELDS} FROM films WHERE author_id = %s "
            "ORDER BY created_at DESC, id DESC;",
            (author_id,),
        )
        return [_row_to_dict(row) for row in cursor.fetchall()]
    except Exception as error:
        print("Ошибка чтения списка фильмов:", error)
        return None
    finally:
        cursor.close()
        connection.close()


def update_film(film_id, user, data):
    """Обновляет фильм (админ — любой, автор — свой или незаполненный, не меняя author_id)."""
    connection = connect_to_database()
    if not connection:
        return False
    cursor = connection.cursor()
    try:
        if user.get("role") == "admin":
            cursor.execute(
                "UPDATE films SET title = %s, genres = %s, year = %s, country = %s, "
                "director = %s, actors = %s, duration = %s, description = %s, "
                "trailer_url = %s, poster_url = %s, poster_fit = %s WHERE id = %s;",
                _values(data) + (film_id,),
            )
        else:
            cursor.execute(
                "UPDATE films SET title = %s, genres = %s, year = %s, country = %s, "
                "director = %s, actors = %s, duration = %s, description = %s, "
                "trailer_url = %s, poster_url = %s, poster_fit = %s "
                "WHERE id = %s AND ("
                "   author_id = %s OR author_id IS NULL "
                "   OR description IS NULL OR TRIM(description) = '' "
                "   OR poster_url IS NULL OR TRIM(poster_url) = '' "
                "   OR genres IS NULL OR TRIM(genres) = ''"
                ");",
                _values(data) + (film_id, user["id"]),
            )
        changed = cursor.rowcount == 1
        connection.commit()
        return changed
    except Exception as error:
        connection.rollback()
        print("Ошибка изменения фильма:", error)
        return False
    finally:
        cursor.close()
        connection.close()


def _set_poster_url(film_id, poster_url):
    connection = connect_to_database()
    if not connection:
        return False
    cursor = connection.cursor()
    try:
        cursor.execute("UPDATE films SET poster_url = %s WHERE id = %s;", (poster_url, film_id))
        connection.commit()
        return True
    except Exception as error:
        connection.rollback()
        print("Ошибка сохранения ссылки на постер:", error)
        return False
    finally:
        cursor.close()
        connection.close()


# ---------- проверка данных формы ----------
def _to_int(raw, low, high):
    raw = raw.strip()
    if raw.isascii() and raw.isdigit():
        number = int(raw)
        if low <= number <= high:
            return number
    return None


def _text(form, name, limit, label, errors):
    value = form.get(name, "").strip()
    if len(value) > limit:
        errors.append(f"Поле «{label}» слишком длинное: не больше {limit} символов. Сократите текст.")
    return value or None


def _url(form, name, label, errors):
    value = form.get(name, "").strip()
    if not value:
        return None
    if (not value.lower().startswith(("http://", "https://"))
            or " " in value or len(value) > 500):
        errors.append(f"{label} должна начинаться с http:// или https://. "
                      "Скопируйте адрес целиком из браузера.")
    return value


def validate_film_form(form):
    """Проверяет форму. Возвращает (данные, список_ошибок)."""
    errors = []
    title = form.get("title", "").strip()
    if not title:
        errors.append("Укажите название фильма.")
    elif len(title) > 255:
        errors.append("Название слишком длинное: не больше 255 символов.")
    chosen = form.getlist("genres")
    genres = [g for g in GENRES if g in chosen]
    year = None
    year_raw = form.get("year", "").strip()
    if year_raw:
        year = _to_int(year_raw, MIN_YEAR, MAX_YEAR)
        if year is None:
            errors.append(f"Год выпуска должен быть числом от {MIN_YEAR} до {MAX_YEAR}.")
    duration = None
    duration_raw = form.get("duration", "").strip()
    if duration_raw:
        duration = _to_int(duration_raw, 1, MAX_DURATION)
        if duration is None:
            errors.append("Длительность должна быть положительным числом минут, например 120.")
    poster_fit = form.get("poster_fit", "cover-center").strip()
    if poster_fit not in VALID_POSTER_FITS:
        poster_fit = "cover-center"
    data = {
        "title": title,
        "genres": ", ".join(genres) or None,
        "year": year,
        "country": _text(form, "country", 255, "Страна", errors),
        "director": _text(form, "director", 255, "Режиссёр", errors),
        "actors": _text(form, "actors", 2000, "Актёрский состав", errors),
        "duration": duration,
        "description": _text(form, "description", 5000, "Описание", errors),
        "trailer_url": _url(form, "trailer_url", "Ссылка на трейлер", errors),
        "poster_url": _url(form, "poster_url", "Ссылка на постер", errors),
        "poster_fit": poster_fit,
    }
    return data, errors


# ---------- постер и видеофайл фильма ----------
def check_poster(file):
    """Проверяет загруженный файл постера. Возвращает текст ошибки или None."""
    if not file or not file.filename:
        return None
    ext = os.path.splitext(file.filename.lower())[1]
    mimetype = (file.mimetype or "").lower()
    if ext not in ALLOWED_POSTER_EXTS and not mimetype.startswith("image/"):
        return "Выберите изображение (JPG, JFIF, PNG, WebP, GIF или AVIF)."
    file.stream.seek(0, os.SEEK_END)
    size = file.stream.tell()
    file.stream.seek(0)
    if size == 0:
        return "Файл постера пустой. Выберите другую картинку."
    if size > MAX_POSTER_BYTES:
        return "Размер постера слишком большой: не больше 10 МБ."
    return None


def _store_poster(film_id, file):
    """Сохраняет картинку постера в static/posters/ и возвращает URL или None."""
    if not file or not file.filename:
        return None
    ext = os.path.splitext(file.filename.lower())[1]
    if ext not in ALLOWED_POSTER_EXTS:
        ext = ".jpg"
    folder = os.path.join(current_app.static_folder, "posters")
    try:
        os.makedirs(folder, exist_ok=True)
        for old_ext in ALLOWED_POSTER_EXTS:
            old_path = os.path.join(folder, f"{film_id}{old_ext}")
            if os.path.isfile(old_path):
                os.remove(old_path)
        filename = f"{film_id}{ext}"
        file.save(os.path.join(folder, filename))
        return url_for("static", filename=f"posters/{filename}")
    except OSError as error:
        print("Ошибка сохранения постера:", error)
        return None


def _video_paths(film_id):
    folder = os.path.join(current_app.static_folder, "videos")
    return folder, os.path.join(folder, f"{film_id}.mp4")


def film_has_video(film_id):
    return os.path.isfile(_video_paths(film_id)[1])


def check_video(file):
    """Проверяет загруженный файл. Возвращает текст ошибки или None."""
    if not file or not file.filename:
        return None
    if not file.filename.lower().endswith(".mp4"):
        return "Видео должно быть в формате MP4. Выберите файл с расширением .mp4."
    head = file.stream.read(12)
    file.stream.seek(0, os.SEEK_END)
    size = file.stream.tell()
    file.stream.seek(0)
    if head[4:8] != b"ftyp":
        return "Этот файл не похож на видео MP4. Выберите другой файл."
    if size > MAX_VIDEO_BYTES:
        return "Видео слишком большое: не больше 500 МБ. Возьмите короткий ролик."
    return None


def _store_video(film_id, file):
    """Сохраняет видео, если оно выбрано. Возвращает False при ошибке записи."""
    if not file or not file.filename:
        return True
    try:
        folder, path = _video_paths(film_id)
        os.makedirs(folder, exist_ok=True)
        file.save(path)
        return True
    except OSError as error:
        print("Ошибка сохранения видео:", error)
        return False


@films_bp.record_once
def _set_upload_limit(state):
    state.app.config["MAX_CONTENT_LENGTH"] = MAX_VIDEO_BYTES + 15 * 1024 * 1024


@films_bp.app_errorhandler(413)
def file_too_large(_):
    return render_template("error.html", code=413,
                           text="Файл слишком большой. Загрузите видео не больше 500 МБ."), 413


# ---------- права доступа ----------
def author_required(view):
    """Пускает только подтверждённого автора (для личного раздела «Мои фильмы»)."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        user = session.get("user")
        if not user:
            flash("Войдите в аккаунт, чтобы открыть эту страницу.", "error")
            return redirect(url_for("login"))
        if user.get("role") != "author":

            flash("Этот раздел доступен только авторам.", "error")
            return redirect(url_for("reviews.index"))
        if not is_confirmed_author(user["id"]):
            flash("Добавлять фильмы можно после подтверждения профиля администратором. "
                  "Отправьте заявку на странице «Статус автора».", "error")
            return redirect(url_for("author_application.apply"))
        return view(*args, **kwargs)
    return wrapper


def author_or_admin_required(view):
    """Пускает администратора или подтверждённого автора (п. 4.4.1 ТЗ)."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        user = session.get("user")
        if not user:
            flash("Войдите в аккаунт, чтобы открыть эту страницу.", "error")
            return redirect(url_for("login"))
        role = user.get("role")
        if role == "admin":
            return view(*args, **kwargs)
        if role != "author":
            flash("Добавлять и изменять фильмы могут только авторы и администраторы.", "error")
            return redirect(url_for("login"))

            flash("Добавлять и изменять фильмы могут только авторы. "
                  "Подайте заявку на статус автора.", "error")
            return redirect(url_for("author_application.apply"))

        if not is_confirmed_author(user["id"]):
            flash("Добавлять фильмы можно после подтверждения профиля администратором. "
                  "Отправьте заявку на странице «Статус автора».", "error")
            return redirect(url_for("author_application.apply"))
        return view(*args, **kwargs)
    return wrapper


# ---------- вспомогательное для страниц ----------
def _split_genres(value):
    return [g.strip() for g in (value or "").split(",") if g.strip()]


def _film_meta(film):
    parts = []
    if film["year"]:
        parts.append(str(film["year"]))
    if film["country"]:
        parts.append(film["country"])
    if film["duration"]:
        parts.append(f"{film['duration']} мин")
    return " · ".join(parts)


def _film_to_form(film):
    """Превращает фильм из базы в значения для полей формы."""
    res = {key: ("" if film[key] is None else str(film[key]))
           for key in ("title", "year", "country", "director", "actors",
                       "duration", "description", "trailer_url")}
    raw_poster = film.get("poster_url") or ""
    # В текстовом поле показываем только внешние ссылки, локальный файл виден в превью
    res["poster_url"] = "" if raw_poster.startswith("/static/") else raw_poster
    res["poster_fit"] = film.get("poster_fit") or "cover-center"
    return res


def _render_form(form, selected, film_id=None, current_poster_url=None):
    return render_template("films/form.html", form=form, selected=selected,
                           genres=GENRES, film_id=film_id,
                           poster_fit_options=POSTER_FIT_OPTIONS,
                           current_poster_url=current_poster_url,
                           has_video=bool(film_id) and film_has_video(film_id))


def _load_editable_film(film_id):
    """Возвращает (фильм, None) или (None, редирект с сообщением)."""
    film = get_film(film_id)
    if film is None:
        flash("Такого фильма нет.", "error")
        return None, redirect(url_for("reviews.index"))
    user = session["user"]
    if user.get("role") == "admin":
        return film, None
    if film["author_id"] != user["id"] and not _is_incomplete_film(film):
        flash("Эту карточку уже заполнил другой автор.", "error")
        return None, redirect(url_for("reviews.film_page", film_id=film_id))
    return film, None


_storage_ready = False


@films_bp.before_app_request
def ensure_films_storage():
    global _storage_ready
    if not _storage_ready:
        _storage_ready = init_films_storage()


# ---------- страницы ----------
@films_bp.route("/films/my")
@author_required
def my_films():
    films = list_films_by_author(session["user"]["id"])
    if films is None:
        flash("Не удалось загрузить фильмы. Проверьте, что PostgreSQL запущен, "
              "и обновите страницу.", "error")
        films = []
    for film in films:
        film["genre_list"] = _split_genres(film["genres"])
        film["meta"] = _film_meta(film)
    ratings = ratings_for([film["id"] for film in films])
    for film in films:
        film["rating"] = ratings[film["id"]]
    return render_template("films/my_films.html", films=films)


@films_bp.route("/films/<int:film_id>")
@author_required
def view_film(film_id):
    film = get_film(film_id)
    if film is None or film["author_id"] != session["user"]["id"]:
        flash("Такой карточки нет в ваших фильмах.", "error")
        return redirect(url_for("films.my_films"))
    film["genre_list"] = _split_genres(film["genres"])
    film["meta"] = _film_meta(film)
    film["rating"] = ratings_for([film_id])[film_id]
    video_url = None
    if film_has_video(film_id):
        video_url = url_for("static", filename=f"videos/{film_id}.mp4")
    return render_template("films/view.html", film=film, video_url=video_url)


@films_bp.route("/films/new", methods=["GET", "POST"])
@author_or_admin_required
def add_film():
    if request.method == "POST":
        data, errors = validate_film_form(request.form)
        poster = request.files.get("poster_file")
        poster_error = check_poster(poster)
        if poster_error:
            errors.append(poster_error)
        video = request.files.get("video")
        video_error = check_video(video)
        if video_error:
            errors.append(video_error)
        if errors:
            for message in errors:
                flash(message, "error")
        else:
            film_id = create_film(session["user"], data)
            if film_id:
                if poster and poster.filename:
                    saved_poster_url = _store_poster(film_id, poster)
                    if saved_poster_url:
                        _set_poster_url(film_id, saved_poster_url)
                flash(f"Фильм «{data['title']}» добавлен.", "success")
                if not _store_video(film_id, video):
                    flash("Карточка сохранена, но видео загрузить не удалось. "
                          "Откройте «Редактировать» и попробуйте ещё раз.", "error")
                if session["user"].get("role") == "admin":
                    return redirect(url_for("reviews.film_page", film_id=film_id))
                return redirect(url_for("films.my_films"))
            flash("Не удалось сохранить фильм. Проверьте, что PostgreSQL запущен, "
                  "и попробуйте ещё раз.", "error")
        return _render_form(request.form, request.form.getlist("genres"))
    return _render_form({}, [])


@films_bp.route("/films/<int:film_id>/edit", methods=["GET", "POST"])
@author_or_admin_required
def edit_film(film_id):
    film, redirect_response = _load_editable_film(film_id)
    if redirect_response:
        return redirect_response
    existing_poster = film.get("poster_url")
    if request.method == "POST":
        data, errors = validate_film_form(request.form)
        poster = request.files.get("poster_file")
        poster_error = check_poster(poster)
        if poster_error:
            errors.append(poster_error)
        video = request.files.get("video")
        video_error = check_video(video)
        if video_error:
            errors.append(video_error)
        if errors:
            for message in errors:
                flash(message, "error")
        else:
            if request.form.get("remove_poster") == "1":
                data["poster_url"] = None
            elif poster and poster.filename:
                saved_poster_url = _store_poster(film_id, poster)
                if saved_poster_url:
                    data["poster_url"] = saved_poster_url
            elif not data["poster_url"] and existing_poster:
                data["poster_url"] = existing_poster

            if update_film(film_id, session["user"], data):
                flash(f"Изменения в фильме «{data['title']}» сохранены.", "success")
                if not _store_video(film_id, video):
                    flash("Данные сохранены, но видео загрузить не удалось. "
                          "Попробуйте ещё раз.", "error")
                return redirect(url_for("reviews.film_page", film_id=film_id))
            flash("Не удалось сохранить изменения. Попробуйте ещё раз.", "error")
        return _render_form(request.form, request.form.getlist("genres"), film_id, existing_poster)
    return _render_form(_film_to_form(film), _split_genres(film["genres"]), film_id, existing_poster)