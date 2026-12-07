"""
Browser code for the submission import / edit window (webui.submission_form) and its submission type chooser.
Port of the old FORM_SCRIPT string and inline handlers. Compiled to JavaScript with PScript.
"""
from __future__ import annotations
from pscript import py2js


def submission_form_script():
    """
    Runs in the browser (see SUBMISSION_FORM_JS).

    Page contract:
      form#submission-form with one [data-key] control per field (inside div.field, with its <label for=...>
        carrying data-title). Disabled and read-only controls are not saved.
      section#samples (import only) with input.sample-id[data-index] per sample (see SampleCheckerApi._page_body_div).
      button#form-save, button#form-cancel.
    """
    def api():
        return window.pywebview.api

    def as_array(items):
        # NOTE: NodeLists aren't JS Arrays; PScript's `for` needs a real array.
        return window.Array["from"](items)

    def mark_updated(control):
        label = document.querySelector('label[for="' + control.id + '"]')
        if label is not None:
            label.textContent = "UPDATED " + label.dataset.title

    def mark_duplicates():
        """
        Marks sample ids that appear more than once (red, via .duplicate). Returns whether there are any.
        """
        inputs = as_array(document.querySelectorAll("#samples input.sample-id"))
        counts = {}
        for field in inputs:
            counts[field.value] = (counts[field.value] or 0) + 1
        repeated = False
        for field in inputs:
            duplicate = counts[field.value] > 1
            field.classList.toggle("duplicate", duplicate)
            if duplicate:
                repeated = True
        return repeated

    # NOTE: sample_checker_js calls this on each keystroke in a sample box (the sample list is shared markup).
    window.markDuplicates = mark_duplicates

    async def save(button):
        if mark_duplicates() and not window.confirm("Some sample ids are repeated (shown in red). Save anyway?"):
            return
        button.disabled = True
        values = {}
        for control in as_array(document.querySelectorAll("#submission-form [data-key]")):
            if not control.disabled and not control.readOnly:
                values[control.dataset.key] = control.value
        samples = {}
        for field in as_array(document.querySelectorAll("#samples input.sample-id")):
            samples[field.dataset.index] = field.value
        result = await api().save(values, samples)
        if result and not result.ok:
            window.alert(result.message)
            button.disabled = False

    def on_change(event):
        if event.target.closest("#submission-form") is not None and event.target.dataset.key:
            mark_updated(event.target)

    def on_click(event):
        if event.target.id == "form-save":
            save(event.target)
        elif event.target.id == "form-cancel":
            api().cancel()

    document.addEventListener("change", on_change)
    document.addEventListener("click", on_click)
    mark_duplicates()


def choice_script():
    """
    Runs in the browser (see CHOICE_JS): the submission type chooser shown when an import's type can't be worked out.
    """
    def on_change(event):
        if event.target.id == "choice":
            window.pywebview.api.choose(event.target.value)

    document.addEventListener("change", on_change)


# NOTE: Compiled once, when this module is imported.
SUBMISSION_FORM_JS = py2js(submission_form_script) + "\nsubmission_form_script();\n"
CHOICE_JS = py2js(choice_script) + "\nchoice_script();\n"