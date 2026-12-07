"""
Sample checker window for the web UI. Replaces frontend.widgets.sample_checker.SampleChecker.
"""
from __future__ import annotations
from logging import getLogger

from markupsafe import Markup
logger = getLogger(f"submissions.{__name__}")
from typing import Callable, TYPE_CHECKING, List
import webview, htpy as h, json
from tools import handle_results
from .api import db_call
from .components import *
from .p_scripts.sample_checker_js import SAMPLE_CHECKER_JS
if TYPE_CHECKING:
    from backend.validators.pydant import PydRun, PydClientSubmission, PydClientSubmissionSampleAssociation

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
    for index, sample in enumerate(samples, start=1):
        s = sample.improved_dict
        s['color'] = "red" if sample.sample_id in seen else "black"
        s['rank'] = getattr(sample, "submission_rank", None) or getattr(sample, "rank", None) or index
        s['index'] = index - 1
        seen.add(sample.sample_id)
        output.append(s)
    return output


class SampleCheckerApi(object):
    """
    js_api for one sample checker window. Method names match SampleChecker's Qt slots.

    Edits are only recorded here; accept() reloads the submission on its own thread and applies them,
    because ORM objects loaded during earlier calls are detached by then.
    """

    def __init__(self, ctx, obj: PydRun, create: bool = True, on_done: Callable[[], None] | None = None):
        """
        :param obj: The run being checked: a new (dummy) one for Add Run, an existing one for Edit Run.
        :param create: True (Add Run) creates the run on OK; False (Edit Run) just closes, as Run.edit did in the Qt app.
        """
        from backend.validators.pydant import PydRun
        if not isinstance(obj, PydRun):
            raise ValueError(f"Unaligned value type {type(obj)} for SampleChecker")
        self._ctx = ctx
        self._window = None
        # NOTE: Everything is kept as plain values, with a leading underscore. pywebview exposes every public attribute
        # of a js_api object and walks into it, so a public PydRun (self.obj) made it crawl the whole ORM graph.
        self._submission_id = obj.clientsubmission.sql_instance.id if create else None
        self._rsl_plate_number = handle_results(obj.rsl_plate_number) if create else None
        self._create = self._rsl_plate_number is not None
        self._samples = list(obj.sample)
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

    @classmethod
    def _page_body_div(cls, samples: List[PydClientSubmissionSampleAssociation], 
                       rsl_plate_number: str | None = None):
        from backend.validators.pydant import PydClientSubmissionSampleAssociation, PydSample
        # NOTE: Add Run / import pass submission-sample associations; Edit Run passes the run's PydSamples.
        assert all([isinstance(item, (PydClientSubmissionSampleAssociation, PydSample)) for item in samples]), pformat(samples)
        create = bool(rsl_plate_number)
        element = h.body if create else h.div
        body = element[
            h.section(id="samples")[
                h.h2[h.u["Sample Checker"]],
                [
                    h.label(for_="rsl_plate_number")["RSL Plate Number"], h.br,
                    h.input(type="text", id="rsl_plate_number", value=rsl_plate_number, size=40), h.br,
                ] if create else None,
                h.p["Take a moment to verify sample names"],
                h.form(onsubmit="return false")[
                    _tab(9), "Submitter ID", h.br,
                    ([
                        h.input(type="checkbox", class_="sample-enabled", id=f"{row['rank']}_enabled",
                                data_rank=row['rank'], checked=row['enabled']) if create else None,
                        str(row['rank']).zfill(3), _tab(2),
                        h.input(type="text", class_="sample-id", id=f"{row['rank']}_id", name="sample_id",
                                data_rank=row['rank'], data_index=row['index'], value=row['sample_id'], size="40", style=f"color:{row['color']};", disable=create),
                        h.br,
                    ] for row in format_sample_list(samples=samples)),
                ],
                h.div(id="checker-buttons", style="padding: 10px 0; display: flex; gap: 8px; justify-content: flex-end;")[
                    h.button(type="button", id="checker-cancel")["Cancel"],
                    h.button(type="button", id="checker-ok")["OK"],
                ] if create else "",
                h.script[Markup(SAMPLE_CHECKER_JS)],
            ]
        ]
        return body

    def _page(self, title: str = "Sample Checker") -> str:
        """
        The sample checker page. Port of templates/sample_checker.html; browser code in p_scripts/sample_checker_js.py.
        NOTE: Inputs carry the sample's submission rank (data-rank), which _create_run uses to apply the edits.
        """
        
        page = h.html[
            default_head(title),
            self._page_body_div(self._samples, rsl_plate_number=self._rsl_plate_number)
        ]
        # NOTE: A plain str: pywebview's WebView2 backend (pythonnet) rejects str subclasses such as Markup.
        return _plain(page)

def open_sample_checker(ctx, title: str, obj: PydRun, create: bool = True,
                          on_done: Callable[[], None] | None = None) -> None:
      """
      Opens a sample checker window.

      :param obj: The run: ClientSubmission.construct_dummy_run() for Add Run, run.to_pydantic() for Edit Run.
      :param create: True creates the run on OK (Add Run); False just closes on OK (Edit Run).
      :param on_done: Called after OK succeeds, e.g. to refresh the submissions list.
      """
      api = SampleCheckerApi(ctx, obj=obj, create=create, on_done=on_done)
      api._window = webview.create_window(title, html=api._page(title), js_api=api, width=950, height=650)