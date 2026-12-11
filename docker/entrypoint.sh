#!/bin/sh
# Apply database migrations, then run the container command (runserver by default).
set -e

python manage.py migrate --noinput

exec "$@"
