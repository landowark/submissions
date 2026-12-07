"""
Browser code for the sample checker window (webui.sample_checker). Port of the script in the old
templates/sample_checker.html. Compiled to JavaScript with PScript.
"""
from __future__ import annotations
from pscript import py2js


def sample_checker_script():
    """
    Runs in the browser (see SAMPLE_CHECKER_JS).

    Page contract:
    input.sample-id[data-rank]: a sample's id, data-rank being its submission rank.
    input.sample-enabled[data-rank]: whether that sample goes on the run (Add Run only).
    input#rsl_plate_number (Add Run only), button#checker-ok, button#checker-cancel.
    """
    def api():
        return window.pywebview.api

    def on_input(event):
        target = event.target
        if target.classList.contains("sample-id"):
            # NOTE: The import form shares this markup but saves sample ids itself (SubmissionFormApi has no
            # text_changed); it only needs the duplicate highlighting.
            if api().text_changed:
                api().text_changed(target.dataset.rank, "sample_id", target.value)
            if window.markDuplicates:
                window.markDuplicates()
        elif target.id == "rsl_plate_number":
            api().set_rsl_plate_number(target.value)

    def on_change(event):
        target = event.target
        if target.classList.contains("sample-enabled"):
            api().enable_sample(int(target.dataset.rank), target.checked)

    def on_click(event):
        if event.target.id == "checker-ok":
            # NOTE: Disabled until Python answers; accept() re-enables it if creating the run fails.
            event.target.disabled = True
            api().accept()
        elif event.target.id == "checker-cancel":
            api().cancel()

    document.addEventListener("input", on_input)
    document.addEventListener("change", on_change)
    document.addEventListener("click", on_click)


# NOTE: Compiled once, when this module is imported.
SAMPLE_CHECKER_JS = py2js(sample_checker_script) + "\nsample_checker_script();\n"