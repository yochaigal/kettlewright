#!/bin/sh

# Run database migrations, if there are any: finding that out with flask takes longer than starting the server.
python migrated.py || flask db upgrade

# Set the number of workers (default to 1 if not set)
WORKERS=${WORKERS:-1}

# --preload loads the app once in gunicorn's master so several workers share its memory. With one worker
# it only adds a second copy of the app in the master (about 60 MB), so a single worker loads it itself.
# The gevent worker patches networking before loading the app either way (and wsgi.py does too).
PRELOAD=""
if [ "$WORKERS" -gt 1 ]; then
    PRELOAD="--preload"
fi

exec gunicorn -k gevent $PRELOAD -w "$WORKERS" -b 0.0.0.0:8000 --timeout 120 wsgi:application
