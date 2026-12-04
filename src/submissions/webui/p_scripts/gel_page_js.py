"""
Browser code for the Gel Box results window (webui.results._gel_page): zoom / brightness / contrast for the gel image,
and OK / Cancel. Port of the inline script in the old HTML string. Compiled to JavaScript with PScript.
"""
from __future__ import annotations
from pscript import py2js


def gel_page_script():
    """
    Runs in the browser (see GEL_PAGE_JS).

    Page contract:
      img#gel: the gel image.
      input#zoom, input#brightness, input#contrast: range sliders, in percent.
      input[data-row][data-col]: one per control and results column (data-row = control name, data-col = column).
      textarea#comment, button#gel-ok, button#gel-cancel.
    """
    gel = document.getElementById("gel")

    def slider(name):
        return document.getElementById(name).value

    def view():
        # NOTE: str() before + "px": PScript's + follows Python, which won't add a number to a string.
        gel.style.width = str(gel.naturalWidth * int(slider("zoom")) / 100) + "px"
        gel.style.filter = "brightness(" + slider("brightness") + "%) contrast(" + slider("contrast") + "%)"

    def result():
        """
        The form as GelManager expects it: {control: {column: "Neg" / "Pos"}, ..., "comment": text}.
        """
        output = {}
        # NOTE: querySelectorAll isn't a JS Array, so copy it before looping (PScript's `for` needs a real array).
        for field in window.Array.prototype.slice.call(document.querySelectorAll("input[data-row]")):
            row = field.dataset.row
            if row not in output:
                output[row] = {}
            output[row][field.dataset.col] = field.value
        output["comment"] = document.getElementById("comment").value
        return output

    def on_click(event):
        if event.target.id == "gel-ok":
            # NOTE: One call that both stores the form and closes (GelApi.finish), so nothing can arrive late.
            event.target.disabled = True
            window.pywebview.api.finish(result())
        elif event.target.id == "gel-cancel":
            window.pywebview.api.cancel()

    for name in ["zoom", "brightness", "contrast"]:
        document.getElementById(name).addEventListener("input", view)
    gel.addEventListener("load", view)
    if gel.complete:
        view()   # NOTE: A data: image can finish loading before this runs, and then "load" never fires.
    document.addEventListener("click", on_click)


# NOTE: Compiled once, when this module is imported.
GEL_PAGE_JS = py2js(gel_page_script) + "\ngel_page_script();\n"