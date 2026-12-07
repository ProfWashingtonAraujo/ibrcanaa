#!/usr/bin/env bash
set -o errexit

pip install -r requirements.txt
python manage.py collectstatic --no-input
python manage.py migrate
python manage.py bootstrap_user
python manage.py import_bible data/porbr2018_vpl.txt --se-vazio
