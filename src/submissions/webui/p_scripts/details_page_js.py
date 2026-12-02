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
    # NOTE: Shared state lives in a dict. A nested function that *assigns* a name makes it local to that function
    # (Python rules, which PScript follows), so `box = ...` inside show_tooltip would not change this one.
    state = {"box": None}
    has_html = window.RegExp(r"<[a-z][\s\S]*>", "i")   # PScript adds `new` for capitalized names: new RegExp(...)

    # ── Clicking a.data-link opens that object's details in this window ─────────────────────────────────────

    def on_click(event):
        # NOTE: One listener on the document instead of one per link ("event delegation"), so links added later
        # also work and there's no need to wait for DOMContentLoaded. closest() finds the link the click was in.
        link = event.target.closest("a.data-link")
        if link is None:
            return
        event.preventDefault()
        # NOTE: classList is a DOMTokenList, not a JS Array. PScript's `for` loop only handles real arrays,
        # so copy it into one first (Array.prototype.slice.call), then a list comprehension does the filtering.
        classes = window.Array.prototype.slice.call(link.classList)
        other = [cls for cls in classes if cls != "data-link"]
        print("Clicked element id:", link.id)          # print() compiles to console.log()
        print("Other classes:", other)
        api = window.pywebview.api if window.pywebview else None
        if api and callable(api.show_sub_details):
            api.show_sub_details(link.id, " ".join(other))
        else:
            window.console.error("Backend function show_sub_details is not available.")

    document.addEventListener("click", on_click)


# NOTE: Compiled once, when this module is imported.
DETAILS_PAGE_JS = py2js(details_page_script) + "\ndetails_page_script();\n"