"""
Browser code for the preprocessing settings window (webui.preprocessing), e.g. the Diomni PCR targets: adding and
removing rows, saving every change to SettingsApi, and OK / Cancel. Port of the script in the old
templates/diomnipcr_settings.html. Compiled to JavaScript with PScript.
"""
from __future__ import annotations
from pscript import py2js


def settings_page_script():
    """
    Runs in the browser (see SETTINGS_PAGE_JS).

    Page contract:
      form#dynamicForm holding div#rowContainer, with one div.form-row per setting. Each field in a row carries the
        setting's key in data-key (e.g. "Target Name"); a "Target Color" field is an <input type="color"> (hex).
      template#row-template: a blank row, cloned by the add button.
      button.add-btn (first row), button.remove-btn (other rows), button#settings-ok, button#settings-cancel.
    """
    form = document.getElementById("dynamicForm")
    container = document.getElementById("rowContainer")

    def api():
        return window.pywebview.api

    def hex_to_rgb(value):
        # NOTE: The settings store colours as 'RGB(r,g,b)', as Diomni expects; the colour picker works in hex.
        if not value or value[0] != "#":
            return value
        red = window.parseInt(value.slice(1, 3), 16)
        green = window.parseInt(value.slice(3, 5), 16)
        blue = window.parseInt(value.slice(5, 7), 16)
        return "RGB(" + str(red) + "," + str(green) + "," + str(blue) + ")"

    def collect():
        data = []
        # NOTE: NodeLists aren't JS Arrays, so copy them before looping (PScript's `for` needs a real array).
        for row in window.Array.prototype.slice.call(container.querySelectorAll(".form-row")):
            item = {}
            for field in window.Array.prototype.slice.call(row.querySelectorAll("[data-key]")):
                value = field.value
                if field.dataset.key == "Target Color":
                    value = hex_to_rgb(value)
                item[field.dataset.key] = value
            data.append(item)
        return data

        def send():
        return api().update_settings(collect())

    def add_row():
        row = document.getElementById("row-template").content.firstElementChild.cloneNode(True)
        container.appendChild(row)

    async def ok(button):
        # NOTE: OK shows the browser's own messages for blank required fields and stays open, as
        # DefaultSettingsDialog.accept did.
        if not form.reportValidity():
            return
        button.disabled = True
        await send()
        api().accept()

        def on_click(event):
        target = event.target
        if target.classList.contains("add-btn"):
            add_row()
        elif target.classList.contains("remove-btn"):
            target.closest(".form-row").remove()
            send()
        elif target.id == "settings-ok":
            ok(target)
        elif target.id == "settings-cancel":
            api().cancel()

    form.addEventListener("change", send)
    document.addEventListener("click", on_click)


# NOTE: Compiled once, when this module is imported.
SETTINGS_PAGE_JS = py2js(settings_page_script) + "\nsettings_page_script();\n"