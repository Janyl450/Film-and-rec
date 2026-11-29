"""ФТ-1.4. Предварительная антифрод-проверка отзыва (п. 4.6.1 ТЗ).

Возвращает:
- "approved" — отзыв публикуется сразу и учитывается в рейтинге;
- "pending"  — подозрительный отзыв уходит на модерацию администратору.
"""
import re

from dbutil import db_cursor

LINK_RE = re.compile(
    r"(https?://|www\.|t\.me/|@[a-zA-Z0-9_]{3,}|\b[a-z0-9-]+\.(ru|com|net|org|kg|kz|info|xyz)\b)"
)
REPEAT_RE = re.compile(r"(.)\1{4,}")

STOP_WORDS = (
    "казино",
    "ставки",
    "букмекер",
    "промокод",
    "заработок в",
    "подписывайся",
    "телеграм",
    "крипт",
    "хуй",
    "пизд",
    "бля",
    "еба",
    "нахуй",
)


def precheck_review(review):
    """review: словарь с user_id, film_id, text, plot_score, acting_score, visual_score."""
    text = (review.get("text") or "").strip()
    lower = text.lower()

    # 1. Ссылки, упоминания аккаунтов и реклама
    if LINK_RE.search(lower):
        return "pending"

    # 2. Стоп-слова, спам и ненормативная лексика
    if any(word in lower for word in STOP_WORDS):
        return "pending"

    # 3. Спам-повторы символов (например, «!!!!!» или «ооооо»)
    if REPEAT_RE.search(lower):
        return "pending"

    # 4. Злоупотребление заглавными буквами (КАПС > 60%)
    letters = [ch for ch in text if ch.isalpha()]
    if len(letters) >= 15 and sum(1 for ch in letters if ch.isupper()) / len(letters) > 0.6:
        return "pending"

    # 5. Накрутка или слив рейтинга: все оценки крайние (1/1/1 или 10/10/10) при пустом комментарии
    scores = [
        review.get("plot_score"),
        review.get("acting_score"),
        review.get("visual_score"),
    ]
    if scores in ([1, 1, 1], [10, 10, 10]) and len(text) < 25:
        return "pending"

    # 6. Лимит частых публикаций (флуд): не более 3 отзывов за последние 10 минут
    user_id = review.get("user_id")
    film_id = review.get("film_id")
    if user_id:
        try:
            with db_cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*) AS n FROM reviews "
                    "WHERE user_id = %s AND film_id <> %s "
                    "AND updated_at >= NOW() - INTERVAL '10 minutes';",
                    (user_id, film_id or 0),
                )
                row = cur.fetchone()
                if row and row["n"] >= 3:
                    return "pending"
        except Exception:
            pass

    return "approved"