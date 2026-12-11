"""Center Pro domain logic."""
import os
import sys


def load_tests(loader, tests, pattern):
    """Run the Center Pro tests only under Django's runner.

    These are Django TestCases that need configured settings and a test database.
    Plain `python -m unittest discover` skips them; CI runs them with
    `python manage.py test center_pro`.
    """
    if os.path.basename(sys.argv[0]) == 'manage.py' and 'test' in sys.argv[1:2]:
        here = os.path.dirname(__file__)
        tests.addTests(loader.discover(start_dir=here, pattern=pattern or 'test*.py',
                                       top_level_dir=os.path.dirname(here)))
    return tests
