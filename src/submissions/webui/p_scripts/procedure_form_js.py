"""
Browser code for the procedure form (PydProcedure.procedure_creation_form): the Equipment section.
Each role's Equipment, Process and Tips dropdowns are filled by ProcedureApi.select_equipment, one role at a time,
instead of from an equipment JSON object embedded in the page. Compiled to JavaScript with PScript.
"""
from __future__ import annotations
from pscript import py2js


def procedure_form_script():
    """
    Runs in the browser (see PROCEDURE_FORM_JS).

    Page contract: one `.equipmentrole_container` per equipment role, with the role's name in `data-role`, holding a
    `.procedure_checkbox`, a `select.equipmentrole`, a `select.process` and a `select.tips` (multiple).
    """
    # NOTE: role name -> number of the latest request, so a slow reply to an older change can't overwrite a newer one.
    requests = {}

    def api():
        return window.pywebview.api if window.pywebview else None

    def parts(container):
        return {
            "check": container.querySelector(".procedure_checkbox"),
            "equipment": container.querySelector("select.equipmentrole"),
            "process": container.querySelector("select.process"),
            "tips": container.querySelector("select.tips"),
        }

    def fill(select, options, chosen):
        # NOTE: chosen is always a list (one name for the single-choice dropdowns), so `in` works for all three.
        select.replaceChildren()
        for name in options:
            option = window.Option(name, name)      # PScript writes `new Option(...)` for capitalized names
            option.selected = name in chosen
            select.add(option)

    def show(container, result):
        p = parts(container)
        p["check"].checked = result.checked
        fill(p["equipment"], result.equipment_options, [result.equipment])
        fill(p["process"], result.processversion_options, [result.processversion])
        fill(p["tips"], result.tips_options, result.tips)
        for key in ["equipment", "process", "tips"]:
            p[key].disabled = not result.checked

    def selected_values(select):
        # NOTE: selectedOptions isn't a JS Array, so copy it before looping (PScript's `for` needs a real array).
        return [option.value for option in window.Array.prototype.slice.call(select.selectedOptions)]

    async def refresh(container, startup=False):
        role = container.dataset.role
        requests[role] = (requests[role] or 0) + 1
        ticket = requests[role]
        p = parts(container)
        try:
            if startup:
                result = await api().select_equipment(role)
            else:
                # NOTE: An empty dropdown's value is "", which Python should get as None.
                result = await api().select_equipment(role, p["equipment"].value or None, p["process"].value or None,
                                                    selected_values(p["tips"]), p["check"].checked)
        except Exception as err:
            window.console.error("Couldn't update equipment for " + role + ": " + str(err))
            return
        if ticket != requests[role]:
            return   # a newer change for this role is already on its way
        show(container, result)

    def on_change(event):
        # NOTE: One listener for every role's checkbox and dropdowns; the container says which role changed.
        container = event.target.closest(".equipmentrole_container")
        if container is not None:
            refresh(container)

    def start():
        for container in window.Array.prototype.slice.call(document.querySelectorAll(".equipmentrole_container")):
            refresh(container, True)

    document.addEventListener("change", on_change)
    if window.pywebview and window.pywebview.api and window.pywebview.api.select_equipment:
        start()
    else:
        window.addEventListener("pywebviewready", start)


# NOTE: Compiled once, when this module is imported.
PROCEDURE_FORM_JS = py2js(procedure_form_script) + "\nprocedure_form_script();\n"