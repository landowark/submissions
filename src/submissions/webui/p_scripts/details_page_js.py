from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
from pscript import py2js

def details_page_script():

    async def init():
        info = await window.pywebview.api.app_info()
        document.querySelectorAll(".data-link .proceduresampleassociation").forEach(addEventListener("clicked", link_clicked));

    def link_clicked(e):
        print(e)    


# NOTE: Compiled once, when this module is imported.
DETAILS_PAGE_JS = py2js(details_page_script) + "\ndetails_page_script();\n"