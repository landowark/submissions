
"""
Browser code for details pages (PydBaseClass.to_html). Port of templates/js/details.js.
Written in Python and compiled to JavaScript with PScript (see DETAILS_PAGE_JS at the bottom).
"""
from __future__ import annotations
from pscript import py2js


def details_page_script():
    """
    Runs in the browser. Everything in here is compiled to JavaScript, so it uses the browser's `window` and
    `document`; Python's own modules and builtins (other than the few PScript copies, like len, str, print) don't exist.
    """
    
    # NOTE: Rich tooltips (HTML in title="") are RICH_TOOLTIP_JS, a separate <script> the procedure form uses too.

    # ── Clicking a.data-link opens that object's details in this window; Back goes to the previous one ─────

    def replace_page(page):
        # NOTE: Python returns the next page instead of calling load_html itself. load_html during a js_api call
        # replaces the page before pywebview hands back the return value, and its callback is gone with it
        # ("_returnValuesCallbacks... is not a function"). document.open/write keeps window.pywebview, and the new
        # page's own <script> (this code) runs again; open() also drops the old page's document listeners.
        if not page:
            return
        document.open()
        document.write(page.html)
        document.close()

    async def open_link(link):
        # NOTE: classList is a DOMTokenList, not a JS Array. PScript's `for` loop only handles real arrays,
        # so copy it into one first (Array.prototype.slice.call), then a list comprehension does the filtering.
        classes = window.Array.prototype.slice.call(link.classList)
        other = [cls for cls in classes if cls != "data-link"]
        print("Clicked element id:", link.id)          # print() compiles to console.log()
        print("Other classes:", other)
        api = window.pywebview.api if window.pywebview else None
        if not (api and callable(api.show_sub_details)):
            window.console.error("Backend function show_sub_details is not available.")
            return
        replace_page(await api.show_sub_details(link.id, " ".join(other)))

    async def go_back():
        replace_page(await window.pywebview.api.back())

    async def sign_off(button):
        # NOTE: A run's Sign Off button (PydRun._body_html) carries the run's name in data-run. DetailsApi.sign_off
        # returns the reloaded page, where the signed run no longer shows the button.
        run = button.dataset.run
        if not window.confirm("Sign off " + run + "?"):
            return
        button.disabled = True
        try:
            replace_page(await window.pywebview.api.sign_off(run))
        except Exception as err:
            button.disabled = False
            window.alert("Couldn't sign off " + run + ": " + str(err))

    def on_click(event):
        # NOTE: One listener on the document instead of one per link ("event delegation"), so links added later
        # also work and there's no need to wait for DOMContentLoaded. closest() finds the element clicked in.
        if event.target.closest("#details-back") is not None:
            go_back()
            return
        button = event.target.closest("button.sign-off")
        if button is not None:
            sign_off(button)
            return
        link = event.target.closest("a.data-link")
        if link is None:
            return
        event.preventDefault()
        open_link(link)

    document.addEventListener("click", on_click)

# NOTE: Compiled once, when this module is imported. py2js turns the function above into JavaScript source;
# the extra line calls it, so the code runs as soon as the <script> tag is reached.
DETAILS_PAGE_JS = py2js(details_page_script) + "\ndetails_page_script();\n"
