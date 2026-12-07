"""
Submission import/edit window for the web UI. Replaces SubmissionFormContainer and
ClientSubmissionFormWidget in frontend.widgets.submission_widget.
"""
from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
from datetime import date
from pathlib import Path
from typing import Callable, List
import webview, htpy as h
from markupsafe import Markup

from .components import _plain
from .modal import ModalApi, add_buttons, exec_window
from .sample_checker import format_sample_list
from .window_thread import WindowThread, on_window_thread
from .p_scripts.submission_form_js import SUBMISSION_FORM_JS, CHOICE_JS
from . import css
from tools import handle_results, list_names, lookup_first


class ChoiceApi(ModalApi):

    def __init__(self, first: str | None):
        super().__init__()
        self._choice = first

    def choose(self, value: str) -> None:
        self._choice = value


class SubmissionFormApi(object):
    """
    js_api for one import/edit window: a Sample Checker page (import only), then the submission form.
    Every @on_window_thread method runs on this window's thread; they must not call each other.
    """

    def __init__(self, ctx, input_obj: int | Path, on_done: Callable[[], None] | None = None, *args):
        self._ctx = ctx
        self._window = None
        self._thread = WindowThread(ctx)
        self._edit = isinstance(input_obj, int)
        self._input_object = input_obj
        self._on_done = on_done
        self._pyd = None
        self._disable = []
        self._fields = []
        self._sample_ids = {}
        title, html = self._thread.run(self._load_edit if self._edit else self._load_import, *args)
        self._window = webview.create_window(title, html=html, js_api=self, width=1250, height=850)
        self._window.events.closed += self._thread.close

    def choose_submissiontype(self, message: str):
        """
        Web stand-in for the Qt ObjectSelector (see backend.validators.set_submissiontype_chooser).
        """
        from backend.db.models import SubmissionType
        names = list_names(SubmissionType.query())
        page = _plain(h.html[
            h.body(style="font: 14px 'Segoe UI', sans-serif;")[
                h.p[message],
                h.select(id="choice")[(h.option[name] for name in names)],
                h.script[Markup(CHOICE_JS)],
            ]
        ])
        api = ChoiceApi(names[0] if names else None)
        if not exec_window("Couldn't parse submission type.", add_buttons(page), api, width=420, height=260):
            return None
        return SubmissionType.query(name=api._choice) if api._choice else None

    def _load_import(self) -> tuple[str, str]:
        from backend.managers import DefaultClientSubmissionManager
        from backend.validators import set_submissiontype_chooser
        from backend.validators.pydant import PydClientSubmission
        set_submissiontype_chooser(self.choose_submissiontype)
        self._pyd = DefaultClientSubmissionManager(parent=None, input_object=self._input_object).to_pydantic()
        if not isinstance(self._pyd, PydClientSubmission):
            raise TypeError(f"Got wrong type for {self._pyd}: {type(self._pyd)}")
        return self._form(with_samples=True)

    def _load_edit(self) -> tuple[str, str]:
        from backend.db.models import ClientSubmission
        from backend.managers import DefaultClientSubmissionManager
        submission = self._ctx.database.session().get(ClientSubmission, self._input_object)
        self._pyd = DefaultClientSubmissionManager(parent=None, input_object=submission).to_pydantic()
        self._disable = ['submitter_plate_id']
        return self._form()

    def _sample_rows(self) -> list[dict]:
        """
        One row per sample in the parsed submission, keyed by list position. At import the samples are
        PydSamples, which have `rank` (not the association's `submission_rank`).
        """
        from backend.validators.pydant import PydClientSubmissionSampleAssociation
        rows = []
        for index, sample in enumerate(self._pyd.sample):
            rank = getattr(sample, "rank", None)
            sample.index = index
            sample.rank = rank if isinstance(rank, int) and rank > 0 else index + 1
            rows.append(sample)
        return rows

    @classmethod
    def form_fields(cls, pyd, disable: list) -> list[dict]:
        """
        One entry per form field, following SubmissionFormWidget.InfoItem.set_widget.
        """
        from backend.db.models import ClientSubmission, ClientLab, SubmissionType
        excluded = pyd.class_config.excluded + ["sample_count"]
        submission_type = SubmissionType.query(name=pyd.submissiontype.get('value'))
        fields = []
        for key in pyd.__class__.model_fields.keys():
            if key in excluded:
                continue
            try:
                raw = getattr(pyd, key)
            except AttributeError:
                raw = (pyd.model_extra or {}).get(key, dict(value=None, missing=True))
            value = handle_results(raw)
            field = dict(key=key, title=key.replace('_', ' ').title().replace("Rsl", "RSL").replace("Pcr", "PCR"),
                        status=cls._status(raw), disabled=key in disable)
            match key:
                case 'clientlab':
                    field.update(kind="select", options=lookup_first(ClientLab, value))
                case 'submission_category':
                    categories = ['Diagnostic', "Surveillance", "Research"] + list_names(SubmissionType.query())
                    first = value if value in categories else getattr(submission_type, "name", None)
                    if first in categories:
                        categories.insert(0, categories.pop(categories.index(first)))
                    field.update(kind="select", options=categories)
                case _:
                    try:
                        field_type = ClientSubmission.determine_field_type(key)
                    except AttributeError:
                        logger.error(f"Could not get fieldtype for {key}")
                        continue
                    match field_type:
                        case "TIMESTAMP":
                            field.update(kind="date", value=(value if isinstance(value, date) else date.today()).isoformat()[:10])
                        case "INTEGER":
                            field.update(kind="int", value=value if isinstance(value, int) else 0)
                        case "RELATIONSHIPSCALAR":
                            field.update(kind="select", options=lookup_first(ClientSubmission.get_relationship_sqlclass(key), value))
                        case "Invalid":
                            continue
                        case _:
                            field.update(kind="text", value=value if isinstance(value, str) else "NA")
            fields.append(field)
        return fields

    @classmethod
    def _status(cls, value) -> str:
        # NOTE: Same wording as ParsedQLabel.
        check = value.get('missing', True) if isinstance(value, dict) else True
        return "Parsed" if check else "MISSING"

    @classmethod
    def _field(cls, field: dict):
        """
        One form field: its label ("Parsed"/"MISSING" + title) and control. The control's data-key is what save() gets.
        """
        attrs = dict(id=f"f-{field['key']}", data_key=field["key"])
        if field["disabled"]:
            attrs.update(disabled=True, title="Widget disabled to protect database integrity.")
        match field["kind"]:
            case "select":
                control = h.select(**attrs)[(h.option[str(option)] for option in field["options"])]
            case "date":
                control = h.input(type="date", value=field["value"], **attrs)
            case "int":
                # NOTE: Read-only because the Qt form never saved number fields either (InfoItem.parse_form skips QSpinBox).
                control = h.input(type="number", value=str(field["value"]), readonly=True, **attrs)
            case _:
                control = h.input(type="text", value=field["value"], **attrs)
        return h.div(class_="field")[
            h.label(for_=f"f-{field['key']}", data_title=field["title"])[f"{field['status']} {field['title']}"],
            control,
        ]

    @classmethod
    def _form_page(cls, title: str, fields: List[dict], samples: list | None = None) -> str:
        """
        The import / edit page: the submission's fields, and (import only) the sample list. Browser code is in
        p_scripts/submission_form_js.py.
        """
        from .sample_checker import SampleCheckerApi
        page = h.html[
            h.head[h.meta(charset="utf-8"), h.title[title], h.style[Markup(css)]],
            h.body[
                h.h2[title],
                h.div(class_="columns")[
                    h.form(id="submission-form", onsubmit="return false")[(cls._field(field) for field in fields)],
                    SampleCheckerApi._page_body_div(samples) if samples else "",
                ],
                h.div(style="display: flex; gap: 8px; margin-top: 12px;")[
                    h.button(type="button", id="form-cancel")["Cancel"],
                    h.button(type="button", id="form-save")["Save"],
                ],
                h.script[Markup(SUBMISSION_FORM_JS)],
            ],
        ]
        return _plain(page)

    def _form(self, with_samples: bool = False) -> tuple[str, str]:
        self._fields = self.form_fields(self._pyd, self._disable)
        samples = self._sample_rows() if with_samples else None
        # NOTE: Remember what was shown, so save() only writes back the ids the user changed.
        self._sample_ids = {row.index: row.sample_id for row in samples or []}
        title = "Edit Submission" if self._edit else "New Submission"
        return title, self._form_page(title, self._fields, samples)

    def cancel(self) -> None:
        logger.warning("Submission cancelled.")
        self._window.destroy()

    @on_window_thread
    def save(self, values: dict, samples: dict | None = None) -> dict:
        """
        Port of ClientSubmissionFormWidget.create_new_submission.
        """
        from backend.validators.pydant import PydSample
        try:
            for index, sample_id in (samples or {}).items():
                index = int(index)
                if self._sample_ids.get(index) == sample_id:
                    continue
                setattr(self._pyd.sample[index], "sample_id", sample_id)
            kinds = {field["key"]: field["kind"] for field in self._fields}
            for key, value in values.items():
                if key == "sample" or key not in kinds:
                    continue
                if kinds[key] == "date":
                    value = date.fromisoformat(value)
                setattr(self._pyd, key, value)
            self._pyd.sample = [item for item in self._pyd.sample if PydSample.is_sample_id_valid(item)]
            sql = self._pyd.to_sql()
            if isinstance(sql, tuple):
                sql = sql[0]
            # NOTE: Remove any sample info accidentally left in misc_info by pyd.to_sql
            try:
                del sql._misc_info['sample']
            except (KeyError, TypeError):
                pass
            sql.save()
        except Exception as e:
            logger.exception(f"Couldn't save submission: {e}")
            return dict(ok=False, message=f"Couldn't save submission: {e}")
        self._window.destroy()
        if self._on_done:
            self._on_done()
        return dict(ok=True)
