"""
Browser code for the results matching window (webui.results._match_page): ticking a result and choosing its sample.
Port of the script in the old templates/results_sample_match.html. Compiled to JavaScript with PScript.
"""
from __future__ import annotations
from pscript import py2js


def results_match_script():
    """
    Runs in the browser (see RESULTS_MATCH_JS).

    Page contract, one div.resultholder[data-row] per result, holding:
    input.checker: whether this result is saved.
    span.variable[data-value]: the value shown, and the whole result as JSON.
    select.selecter: the sample (or sample:well) it belongs to; disabled until the result is ticked.
    """
    def on_change(event):
        # NOTE: One listener for every row; the holder says which result changed.
        target = event.target
        holder = target.closest(".resultholder")
        if holder is None:
            return
        select = holder.querySelector(".selecter")
        variable = holder.querySelector(".variable")
        if target.classList.contains("checker"):
            select.disabled = not target.checked
            window.pywebview.api.set_match(target.checked, select.value, holder.dataset.row, variable.dataset.value)
        elif target.classList.contains("selecter"):
            window.pywebview.api.update_match(select.value, holder.dataset.row)

    document.addEventListener("change", on_change)
    
# NOTE: Compiled once, when this module is imported.
RESULTS_MATCH_JS = py2js(results_match_script) + "\nresults_match_script();\n"