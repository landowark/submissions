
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

    # ── Rich tooltips ───────────────────────────────────────────────────────────────────────────────────────
    # NOTE: Browsers show title="" text literally (Qt WebEngine rendered it as rich text), so any title containing
    # HTML is moved to data-tooltip and shown in a floating box instead.

    def tooltip_element(target):
        el = target.closest("[title], [data-tooltip]") if target and target.closest else None
        if el and el.hasAttribute("title") and has_html.test(el.getAttribute("title")):
            el.setAttribute("data-tooltip", el.getAttribute("title"))
            el.removeAttribute("title")
        return el if el and el.hasAttribute("data-tooltip") else None

    def place(x, y):
        box = state["box"]
        r = box.getBoundingClientRect()
        # NOTE: str() before + "px": PScript's + follows Python, which won't add a number to a string.
        box.style.left = str(max(4, min(x + 14, window.innerWidth - r.width - 4))) + "px"
        box.style.top = str(max(4, min(y + 14, window.innerHeight - r.height - 4))) + "px"

    def hide_tooltip():
        if state["box"] is not None:
            state["box"].style.display = "none"

    def on_mouseover(event):
        el = tooltip_element(event.target)
        if el is None:
            hide_tooltip()
            return
        if state["box"] is None:
            box = document.createElement("div")
            box.className = "rich-tooltip"
            document.body.appendChild(box)
            state["box"] = box
        state["box"].innerHTML = el.getAttribute("data-tooltip")
        state["box"].style.display = "block"
        place(event.clientX, event.clientY)

    def on_mousemove(event):
        if state["box"] is not None and state["box"].style.display == "block":
            place(event.clientX, event.clientY)

    document.addEventListener("mouseover", on_mouseover)
    document.addEventListener("mousemove", on_mousemove)
    document.documentElement.addEventListener("mouseleave", hide_tooltip)

# NOTE: Compiled once, when this module is imported. py2js turns the function above into JavaScript source;
# the extra line calls it, so the code runs as soon as the <script> tag is reached.
DETAILS_PAGE_JS = py2js(details_page_script) + "\ndetails_page_script();\n"
