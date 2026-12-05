"""
tracker package

This folder holds all the Python code for osrs-ge-tracker.

Having this __init__.py file makes the folder a "package", which lets
us run scripts from the project's top folder like this:

    python -m tracker.setup_db

The "-m" flag tells Python to run a module inside a package. Doing it
this way means files inside the package can import each other cleanly
(for example "from tracker.db import get_connection"), and it works the
same on your Windows machine and on GitHub Actions' Linux servers.
"""
