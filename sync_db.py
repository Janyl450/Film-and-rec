"""Единая синхронизация структуры PostgreSQL для команды.

Запуск: python sync_db.py
Безопасно повторять сколько угодно раз: существующие данные не удаляются.
"""
from dbutil import db_cursor
from models import init_user_storage
from schema import init_extra_tables

EXTRA_SYNC_SQL = """
-- Выравнивание колонок films между модулями
ALTER TABLE films ADD COLUMN IF NOT EXISTS trailer_url VARCHAR(500);
ALTER TABLE films ADD COLUMN IF NOT EXISTS poster_url VARCHAR(500);
ALTER TABLE films ADD COLUMN IF NOT EXISTS author_id INTEGER REFERENCES users(id) ON DELETE SET NULL;

-- ФТ-1.5: списки пользователя («Буду смотреть» / «Просмотрено»)
CREATE TABLE IF NOT EXISTS user_lists (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    film_id INTEGER NOT NULL REFERENCES films(id) ON DELETE CASCADE,
    list_type VARCHAR(20) NOT NULL CHECK (list_type IN ('watchlist', 'watched')),
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, film_id)
);

-- ФТ-2.4: авторские тематические подборки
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

-- Индексы для быстрого поиска и фильтрации (< 500 мс по ТЗ)
CREATE INDEX IF NOT EXISTS idx_films_year ON films(year);
CREATE INDEX IF NOT EXISTS idx_films_country ON films(country);
CREATE INDEX IF NOT EXISTS idx_reviews_film_status ON reviews(film_id, status);
CREATE INDEX IF NOT EXISTS idx_expert_film_status ON expert_reviews(film_id, status);
"""


def sync():
    if not init_user_storage():
        print("ОШИБКА: не удалось подключиться к PostgreSQL. Проверьте .env.")
        return False
    init_extra_tables()
    with db_cursor(commit=True) as cur:
        cur.execute(EXTRA_SYNC_SQL)
    print("OK: база данных полностью синхронизирована.")
    return True


if __name__ == "__main__":
    raise SystemExit(0 if sync() else 1)