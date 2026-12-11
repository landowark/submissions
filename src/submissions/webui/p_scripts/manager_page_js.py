"""
Browser code for the manager window (webui.manager_page.ManagerForm): choosing an object, editing its fields, moving
relationship options between the two lists, association forms, and Submit. Port of templates/js/manager.js (with the
`backend` proxy from bridge.js no longer needed). Compiled to JavaScript with PScript.
"""
from __future__ import annotations
from pscript import py2js

def manager_page_script():
    """
    Runs in the browser (see MANAGER_PAGE_JS). Listens on `document`, because each object's form is put into
    #object_form with innerHTML, and <script> tags (or listeners on elements) from before that are gone.

    Page contract (webui.components / PydBaseClass.create_manager_form):
      select#initial_object: the object picker. body[data-object]: the managed class, e.g. "ProcedureType".
      [data-field] inputs/selects in #object_form: one field each, saved on change.
      div.dual-listbox-container#<field>: <field>_selectedOptions, <field>_availableOptions, and buttons
        .addSelectedBtn / .removeSelectedBtn with name=<field>. An association list's available <select> has
        class association-available, and form#<field>association_Form gets that association's own form.
      button#manager-submit: Submit.
    """
    if window.managerPageReady:
        return
    window.managerPageReady = True
    DEFAULT = "Default SubmissionType"

    def api():
        return window.pywebview.api

    def as_array(items):
        # NOTE: NodeLists / iterators aren't JS Arrays; PScript's `for` needs a real array.
        return window.Array["from"](items)

    def editing_name():
        name = document.getElementById("name")
        return name.value if name is not None else ""

    async def select_object(value):
        html = await api().update_selection(value)
        document.getElementById("object_form").innerHTML = html or ""

    def field_changed(target):
        if target.value == DEFAULT:
            window.alert("Cannot modify Default SubmissionType.")
            return
        value = target.checked if target.type == "checkbox" else target.value
        api().update_instrumentedattribute(target.dataset.field, value)

    def association_data(form):
        """
        An association form's values as {key: value}, or {key: [values]} for list boxes / repeated keys.
        """
        data = window.FormData(form)
        # NOTE: FormData leaves unticked checkboxes out, so "always used" could never be turned off; send every
        # checkbox as true / false instead.
        for box in as_array(form.querySelectorAll("input[type=checkbox][name]")):
            data.delete(box.name)
        for container in as_array(form.querySelectorAll(".dual-listbox-container")):
            selected = container.querySelector("select.selected")
            if selected is not None:
                for option in as_array(selected.options):
                    data.append(container.id, option.value)
        output = {}
        for box in as_array(form.querySelectorAll("input[type=checkbox][name]")):
            output[box.name] = box.checked
        for key in as_array(data.keys()):
            if key in output:
                continue
            values = data.getAll(key)
            box = document.getElementById(key)
            is_list_box = box is not None and box.classList.contains("dual-listbox-container")
            output[key] = values if is_list_box or len(values) > 1 else values[0]
        return output

    def move_options(button, adding):
        field = button.name
        source = document.getElementById(field + ("_availableOptions" if adding else "_selectedOptions"))
        destination = document.getElementById(field + ("_selectedOptions" if adding else "_availableOptions"))
        # NOTE: Lists inside an association's own form only move; the association is sent when it's added.
        inside_association = button.closest("form.associationForm") is not None
        association_form = document.getElementById(field + "association_Form")
        data = association_data(association_form) if adding and association_form is not None else {}
        for option in as_array(source.selectedOptions):
            if adding:
                if not inside_association:
                    api().add_relationship(field, option.value, data)
            else:
                if option.value == DEFAULT and document.body.dataset.object == "ProcedureType":
                    window.alert("Cannot remove default submission type.")
                    continue
                if editing_name() == DEFAULT and field == "proceduretype":
                    window.alert("Can't remove procedure types from Default SubmissionType.")
                    continue
                if not inside_association:
                    api().remove_relationship(field, option.value)
            destination.appendChild(option)

    async def show_order_lists(select):
        # NOTE: A selected item's settings (a results type's order lists); empty for lists that have none.
        field = select.dataset.field
        row = document.getElementById(field + "_orderRow")
        html = await api().get_results_order_form(field, select.value)
        if row is not None:
            row.innerHTML = html or ""

    async def show_association_form(select):
        field = select.dataset.field
        html = await api().get_association_form(field, select.value)
        document.getElementById(field + "association_Form").innerHTML = html or ""

    async def submit(button):
        button.disabled = True
        options = await api().submit()
        button.disabled = False
        if options is None:
            return   # save failed; Python already showed the alert
        document.getElementById("initial_object").innerHTML = options
        document.getElementById("object_form").innerHTML = ""

    def on_change(event):
        target = event.target
        if target.id == "initial_object":
            select_object(target.value)
        elif target.classList.contains("association-available"):
            show_association_form(target)
        elif target.classList.contains("association-selected"):
            show_order_lists(target)
        elif target.dataset.field and target.closest("form.associationForm") is None:
            # NOTE: Fields inside an association form belong to the association; they're sent when it's added.
            field_changed(target)

    def on_click(event):
        target = event.target
        if target.classList.contains("addSelectedBtn"):
            event.preventDefault()
            move_options(target, True)
        elif target.classList.contains("removeSelectedBtn"):
            event.preventDefault()
            move_options(target, False)
        elif target.id == "manager-submit":
            submit(target)

    document.addEventListener("change", on_change)
    document.addEventListener("click", on_click)


# NOTE: Compiled once, when this module is imported.
MANAGER_PAGE_JS = py2js(manager_page_script) + "\nmanager_page_script();\n"