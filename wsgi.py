"""Production entry point (gunicorn wsgi:application): patch networking before the app is imported."""

from gevent import monkey

monkey.patch_all()

import gc  # noqa: E402

from app import create_app  # noqa: E402

application = create_app()

# What the app is made of stays until the server stops, so the garbage collector needn't look at it again. With several
# workers (--preload) its looking also gave each one a copy of the memory they share: about 45 MB more with two.
gc.collect()
gc.freeze()
