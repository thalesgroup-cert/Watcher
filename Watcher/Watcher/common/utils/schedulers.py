"""Whether this process runs the scheduled jobs: the web server, never another manage.py command."""
import os
import sys


def schedulers_enabled():
    """
    Gunicorn sets WATCHER_SCHEDULERS=1 (gunicorn.conf.py) and `manage.py runserver` runs the jobs too. The other commands
    (migrate, createsuperuser, test, shell...) also load the URL configuration, for their checks: they started the jobs
    on a database being migrated, and the logs of the jobs came in the middle of their own output.
    """
    if os.environ.get('WATCHER_SCHEDULERS') == '1':
        return True
    return len(sys.argv) > 1 and sys.argv[1] == 'runserver'
