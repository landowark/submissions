from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
from pscript import py2js

def details_page_script():

    async def load():
        for ii in document.querySelectorAll(".data-link .proceduresampleassociation"):
            ii.addEventListener("click", link_clicked)

    def link_clicked(e):
        console.log(e)    


# NOTE: Compiled once, when this module is imported.
DETAILS_PAGE_JS = py2js(details_page_script) + "\ndetails_page_script();\n"