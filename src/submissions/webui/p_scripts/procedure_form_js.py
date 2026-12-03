"""
Browser code for the procedure form (PydProcedure.procedure_creation_form): the Reagents and Equipment sections.
Each role's dropdowns are filled by ProcedureApi.select_reagent / select_equipment, one role at a time, instead of
from data embedded in the page. Compiled to JavaScript with PScript.
"""
from __future__ import annotations
from pscript import py2js


def procedure_form_script():
    """
    Runs in the browser (see PROCEDURE_FORM_JS).

    Page contract, one container per role, with the role's name in `data-role`:
    .reagentrole_container: a `.procedure_checkbox`, a `select.reagentrole` and an empty `.new_reagent` box.
    .equipmentrole_container: a `.procedure_checkbox`, a `select.equipmentrole`, a `select.process` and a
        `select.tips` (multiple).
    """
    NEW = "--New--"
    # NOTE: "reagent:<role>" / "equipment:<role>" -> number of the latest request for that role, so a slow reply to an
    # older change can't overwrite a newer one. The kind is part of the key in case a reagent and an equipment role
    # share a name.
    requests = {}

    def api():
        return window.pywebview.api if window.pywebview else None

    def selected_values(select):
        # NOTE: selectedOptions isn't a JS Array, so copy it before looping (PScript's `for` needs a real array).
        return [option.value for option in window.Array.prototype.slice.call(select.selectedOptions)]

    def fill(select, options, chosen):
        # NOTE: chosen is always a list (one name for single-choice dropdowns), so `in` works for every dropdown.
        select.replaceChildren()
        for name in options:
            option = window.Option(name, name)      # PScript writes `new Option(...)` for capitalized names
            option.selected = name in chosen
            select.add(option)

    def kind_of(container):
        return "reagent" if container.classList.contains("reagentrole_container") else "equipment"

    # ── Reagents ────────────────────────────────────────────────────────────────────────────────────────────

    def reagent_parts(container):
        return {
            "check": container.querySelector(".procedure_checkbox"),
            "select": container.querySelector("select.reagentrole"),
            "new": container.querySelector(".new_reagent"),
        }

    def close_new_form(container):
        form = container.querySelector(".new_reagent_form")
        if form is not None:
            form.remove()

    def show_reagent(container, result):
        p = reagent_parts(container)
        p["check"].checked = result.checked
        p["select"].multiple = result.multiple
        fill(p["select"], result.lot_options + [NEW], result.lots)
        p["select"].disabled = not result.checked
        # NOTE: Kept on the container: the "--New--" form lists these reagents, and Cancel restores these lots.
        container.reagent_options = result.reagent_options
        container.current_lots = result.lots
        close_new_form(container)

    def labelled(text, field):
        label = document.createElement("label")
        label.append(text + " ", field)
        return label

    def open_new_form(container):
        p = reagent_parts(container)
        if p["new"].querySelector(".new_reagent_form") is not None:
            return
        form = document.createElement("div")
        form.className = "new_reagent_form"
        reagent = document.createElement("select")
        reagent.className = "new_reagent_name"
        for name in container.reagent_options or []:
            reagent.add(window.Option(name, name))
        lot = document.createElement("input")
        lot.type = "text"
        lot.className = "new_reagent_lot"
        expiry = document.createElement("input")
        expiry.type = "date"
        expiry.className = "new_reagent_expiry"
        add = document.createElement("button")
        add.type = "button"
        add.className = "new_reagent_add"
        add.textContent = "Add lot"
        cancel = document.createElement("button")
        cancel.type = "button"
        cancel.className = "new_reagent_cancel"
        cancel.textContent = "Cancel"
        message = document.createElement("span")
        message.className = "new_reagent_message"
        for part in [labelled("Reagent:", reagent), document.createElement("br"), labelled("Lot:", lot),
                    document.createElement("br"), labelled("Expiry:", expiry), document.createElement("br"),
                    add, cancel, message]:
            form.appendChild(part)
        p["new"].appendChild(form)
        lot.focus()

    async def add_lot(container):
        form = container.querySelector(".new_reagent_form")
        reagent = form.querySelector(".new_reagent_name").value
        lot = form.querySelector(".new_reagent_lot").value.strip()
        expiry = form.querySelector(".new_reagent_expiry").value
        if not lot:
            form.querySelector(".new_reagent_message").textContent = " Enter a lot number."
            return
        await run(container, lambda: api().add_reagent_lot(container.dataset.role, reagent, lot, expiry or None))

    # ── Equipment ───────────────────────────────────────────────────────────────────────────────────────────

    def equipment_parts(container):
        return {
            "check": container.querySelector(".procedure_checkbox"),
            "equipment": container.querySelector("select.equipmentrole"),
            "process": container.querySelector("select.process"),
            "tips": container.querySelector("select.tips"),
        }

    def show_equipment(container, result):
        p = equipment_parts(container)
        p["check"].checked = result.checked
        fill(p["equipment"], result.equipment_options, [result.equipment])
        fill(p["process"], result.processversion_options, [result.processversion])
        fill(p["tips"], result.tips_options, result.tips)
        for key in ["equipment", "process", "tips"]:
            p[key].disabled = not result.checked

    # ── Calling Python ──────────────────────────────────────────────────────────────────────────────────────

    async def run(container, request):
        """
        Sends one role's request (a function returning the API call's promise) and shows the reply, unless a newer
        request for the same role went out meanwhile.
        """
        kind = kind_of(container)
        key = kind + ":" + container.dataset.role
        requests[key] = (requests[key] or 0) + 1
        ticket = requests[key]
        try:
            result = await request()
        except Exception as err:
            window.console.error("Couldn't update " + kind + " for " + container.dataset.role + ": " + str(err))
            return
        if ticket != requests[key]:
            return   # a newer change for this role is already on its way
        if kind == "reagent":
            show_reagent(container, result)
        else:
            show_equipment(container, result)

    def refresh(container, startup=False):
        role = container.dataset.role
        if kind_of(container) == "reagent":
            if startup:
                return run(container, lambda: api().select_reagent(role))
            p = reagent_parts(container)
            lots = [value for value in selected_values(p["select"]) if value != NEW]
            return run(container, lambda: api().select_reagent(role, lots, p["check"].checked))
        if startup:
            return run(container, lambda: api().select_equipment(role))
        p = equipment_parts(container)
        # NOTE: An empty dropdown's value is "", which Python should get as None.
        return run(container, lambda: api().select_equipment(role, p["equipment"].value or None,
                                                            p["process"].value or None,
                                                            selected_values(p["tips"]), p["check"].checked))

    # ── The procedure's own fields: Technician, Repeat / Repeat of, dates ─────────────────────────────────

    def on_field(event):
        """
        Sends a changed field to Python. Returns True when the event was one of these fields.
        NOTE: Technician is sent on every keystroke (`input`), as the Qt-era script did: pywebview runs each call on
        its own thread, so a value sent only on blur could reach Python after the OK click. The others send on
        `change`, which fires as soon as they're changed.
        """
        target = event.target
        if target.id == "technician" and event.type == "input":
            api().text_changed("technician", target.value)
        elif target.id == "repeat" and event.type == "change":
            api().check_toggle("repeat", target.checked)
            repeat_of = document.getElementById("repeat_of")
            if target.checked:
                repeat_of.classList.remove("hidden_input")
            else:
                repeat_of.classList.add("hidden_input")
                repeat_of.value = ""
        elif target.id == "repeat_of" and event.type == "change":
            api().text_changed("repeat_of", target.value)
        elif target.id in ["started_date", "completed_date"] and event.type == "change":
            if target.value:
                api().update_date(target.id, target.value)
        else:
            return False
        return True

    def on_input(event):
        on_field(event)

    def on_change(event):
        if on_field(event):
            return
        # NOTE: One listener for every role's checkbox and dropdowns; the container says which role changed.
        if event.target.closest(".new_reagent_form") is not None:
            return   # typing in the "--New--" form isn't a change to the role yet
        container = event.target.closest(".reagentrole_container, .equipmentrole_container")
        if container is None:
            return
        if event.target.matches("select.reagentrole") and NEW in selected_values(event.target):
            open_new_form(container)
            return
        refresh(container)

    def on_click(event):
        button = event.target.closest(".new_reagent_add, .new_reagent_cancel")
        if button is None:
            return
        container = button.closest(".reagentrole_container")
        if button.classList.contains("new_reagent_add"):
            add_lot(container)
        else:
            close_new_form(container)
            # NOTE: Put back the lots shown before "--New--" was chosen.
            role = container.dataset.role
            checked = reagent_parts(container)["check"].checked
            run(container, lambda: api().select_reagent(role, container.current_lots or [], checked))

    def start():
        for container in window.Array.prototype.slice.call(
                document.querySelectorAll(".reagentrole_container, .equipmentrole_container")):
            refresh(container, True)

    document.addEventListener("change", on_change)
    document.addEventListener("input", on_input)
    document.addEventListener("click", on_click)
    if window.pywebview and window.pywebview.api and window.pywebview.api.select_reagent:
        start()
    else:
        window.addEventListener("pywebviewready", start)


# NOTE: Compiled once, when this module is imported.
PROCEDURE_FORM_JS = py2js(procedure_form_script) + "\nprocedure_form_script();\n"