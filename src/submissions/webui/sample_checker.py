"""
Sample checker window for the web UI. Replaces frontend.widgets.sample_checker.SampleChecker.
"""
from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
from typing import Callable, TYPE_CHECKING
import webview, htpy as h, json
from tools import handle_results
from .api import db_call
from .components import *
if TYPE_CHECKING:
    from backend.validators.pydant import PydRun, PydClientSubmission

BUTTONS = """
    <div id="checker-buttons" style="padding: 10px 0; display: flex; gap: 8px; justify-content: flex-end;">
    <button type="button" onclick="backend.cancel()">Cancel</button>
    <button type="button" id="checker-ok" onclick="this.disabled = true; backend.accept()">OK</button>
    </div>
"""


def format_sample_list(samples: list) -> list[dict]:
    """
    Marks repeated sample ids red, as SampleChecker.format_sample_list does.
    """
    seen = set()
    output = []
    for sample in samples:
        # s = sample.improved_dict
        sample.color = "red" if sample.sample_id in seen else "black"
        seen.add(sample.sample_id)
        output.append(sample)
    return output


class SampleCheckerApi(object):
    """
    js_api for one sample checker window. Method names match SampleChecker's Qt slots.

    Edits are only recorded here; accept() reloads the submission on its own thread and applies them,
    because ORM objects loaded during earlier calls are detached by then.
    """

    def __init__(self, ctx, 
                # submission_id: int | None, rsl_plate_number: str | None,
                obj: PydRun | None,
                on_done: Callable[[], None] | None = None):
        from backend.validators.pydant import PydRun
        self._ctx = ctx
        self._window = None
        # NOTE: None for Edit (run), which saves nothing on OK, same as Run.edit in the Qt app.
        match obj:
            case PydRun():
                self._submission_id = obj.clientsubmission.sql_instance.id
                self._rsl_plate_number = handle_results(obj.rsl_plate_number)
            case _:
                raise ValueError(f"Unaligned value type {type(obj)} for SampleChecker")
        self.obj = obj
        self._on_done = on_done
        self._edits = {}

    def text_changed(self, submission_rank: str, key: str, new_value: str) -> None:
          self._edits.setdefault(int(submission_rank), {})[key] = new_value

    def enable_sample(self, submission_rank: int, enabled: bool) -> None:
        self._edits.setdefault(int(submission_rank), {})["enabled"] = enabled

    def set_rsl_plate_number(self, rsl_plate_number: str) -> None:
        self._rsl_plate_number = rsl_plate_number

    def cancel(self) -> None:
        logger.warning("Run cancelled.")
        self._window.destroy()

    @db_call
    def accept(self) -> None:
        if self._submission_id is not None:
            try:
                self._create_run()
            except Exception as e:
                logger.exception(f"Couldn't create run: {e}")
                message = json.dumps(f"Couldn't create run: {e}")
                self._window.evaluate_js(f"alert({message}); document.getElementById('checker-ok').disabled = false;")
                return
        self._window.destroy()
        if self._on_done:
              self._on_done()

    def _create_run(self) -> None:
        from backend.db.models import ClientSubmission
        submission = self._ctx.database.session().get(ClientSubmission, self._submission_id)
        samples = [assoc.to_pydantic() for assoc in submission.clientsubmissionsampleassociation]
        for sample in samples:
            for key, value in self._edits.get(int(sample.submission_rank), {}).items():
                setattr(sample, key, value)
        submission.create_run(samples=samples, rsl_plate_number=self._rsl_plate_number)

    def _page(self, is_child: bool = False):
        element = h.div if is_child else h.body
        # disabled = bool(getattr(self, "_rsl_plate_number", None))
        page = element[
            h.h2[h.u["Sample Checker"]], h.br,
            [
                h.label(for_="rsl_plate_number")["RSL Plate Number"], h.br,
                h.input(type="text", id="rsl_plate_number", name="sample_id", value=self._rsl_plate_number, size=40)
            ] if self._rsl_plate_number else "", h.br,
            h.p["Take a moment to verify sample names"], h.br,
            h.form[
                _tab(9), "Submitter ID", h.br,
                (
                    [h.input(type="checkbox", id=f"{sample.rank}_enabled", name="sample", checked=sample.enabled) if self._rsl_plate_number else "",
                     str(sample.rank).zfill(3), _tab(2),
                     h.input(type="text", id=f"{ sample.rank }_id", name="sample_id", value=sample.sample_id, size="40", style=f"color:{ sample.color };"), h.br,
                     ] for sample in format_sample_list(self.obj.sample)
                )
            ]
        ]
        return _plain(page)

def open_sample_checker(ctx, 
                        title: str, 
                        # samples: list, 
                        # rsl_plate_number: str | None,
                        # submission_id: int | None = None, 
                        obj: PydRun | None = None,
                        on_done: Callable[[], None] | None = None) -> None:
    """
    Opens a sample checker window.

    :param submission_id: Submission to create a run from on OK. None just closes on OK (Edit run).
    :param on_done: Called after OK succeeds, e.g. to refresh the submissions list.
    """
    api = SampleCheckerApi(ctx, obj=obj, on_done=on_done)
    # html = render_details_template(template="sample_checker", samples=format_sample_list(samples),
    #                                 rsl_plate_number=rsl_plate_number)
    # html = html.replace("</form>", "</form>" + BUTTONS, 1)
    api._window = webview.create_window(title, html=api._page(is_child=False), js_api=api, width=950, height=650)