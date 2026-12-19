@echo off
REM Windows helper: install deps, migrate, run.
if not exist venv python -m venv venv
call venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo
python manage.py runserver
