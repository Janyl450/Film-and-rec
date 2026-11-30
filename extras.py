"""Подключение ФТ-2.4 и ФТ-2.5 к сайту. В app.py достаточно двух строк:
    from extras import register_extras
    register_extras(app)
"""
from flask import request, session


def register_extras(app):
    from analytics import analytics_bp, record_view
    from film_collections import collections_bp, similar_films

    app.register_blueprint(collections_bp)
    app.register_blueprint(analytics_bp)

    @app.context_processor
    def similar_helper():
        # В шаблоне: {% set similar = get_similar_films(film.id) %}
        def get_similar_films(film_id):
            try:
                return similar_films(film_id, (session.get("user") or {}).get("id"))
            except Exception as error:
                print("Похожие фильмы недоступны:", error)
                return []
        return {"get_similar_films": get_similar_films}

    @app.after_request
    def count_film_view(response):
        """+1 к просмотрам, когда пользователь открыл страницу фильма (успешный GET)."""
        if (request.method == "GET" and request.endpoint == "reviews.film_page"
                and response.status_code == 200 and session.get("user")):
            try:
                record_view(request.view_args["film_id"], session["user"]["id"])
            except Exception as error:  # статистика не должна ломать страницу
                print("Не удалось записать просмотр:", error)
        return response
