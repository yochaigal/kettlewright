"""Production entry point (gunicorn wsgi:application): patch networking before the app is imported."""

from gevent import monkey

monkey.patch_all()

from app import create_app  # noqa: E402

application = create_app()
