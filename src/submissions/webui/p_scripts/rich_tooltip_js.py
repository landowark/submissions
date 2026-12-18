"""
Browser code for rich tooltips: any title="" holding HTML (e.g. a plate map well's sample tooltip,
PydProcedureSampleAssociation.construct_tooltip) is shown in a floating .rich-tooltip box (app.css) instead.
Used by the details pages and the procedure form. Compiled to JavaScript with PScript (see RICH_TOOLTIP_JS).
"""
from __future__ import annotations
from pscript import py2js


def rich_tooltip_script():
    """
    Runs in the browser. Everything in here is compiled to JavaScript, so it uses the browser's `window` and
    `document`; Python's own modules and builtins (other than the few PScript copies, like len, str, print) don't exist.
    """
    # NOTE: Browsers show title="" text literally (Qt WebEngine rendered it as rich text), so any title containing
    # HTML is moved to data-tooltip and shown in a floating box instead.
    # NOTE: Shared state lives in a dict. A nested function that *assigns* a name makes it local to that function
    # (Python rules, which PScript follows), so `box = ...` inside on_mouseover would not change this one.
    state = {"box": None}
    has_html = window.RegExp(r"<[a-z][\s\S]*>", "i")   # PScript adds `new` for capitalized names: new RegExp(...)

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
    # NOTE: No mouse events fire during a drag (the procedure form's plate map), so the box would stay where the
    # drag started.
    document.addEventListener("dragstart", hide_tooltip)
    
    
# NOTE: Compiled once, when this module is imported.
RICH_TOOLTIP_JS = py2js(rich_tooltip_script) + "\nrich_tooltip_script();\n"