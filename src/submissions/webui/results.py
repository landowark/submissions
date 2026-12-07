"""
Results dialogs for the web UI. Implements the interface of backend.managers.results.QtResultsUI.
"""
from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
from io import BytesIO
from itertools import zip_longest
import numpy as np, json, base64, re, webview, htpy as h
from datetime import datetime
from json import JSONDecodeError
from pathlib import Path
from markupsafe import Markup
from tools import convert_well_to_row_column
from .modal import ModalApi, add_buttons, exec_window
from .components import _plain, default_head
from . import css
from .p_scripts.gel_page_js import GEL_PAGE_JS
from .p_scripts.results_match_js import RESULTS_MATCH_JS

# NOTE: Results types the web UI can add (menu names, i.e. ResultsType names). "Gel" uses GelManager.
WEB_RESULTS_TYPES = {"Diomni PCR", "Qubit", "Gel", "Gel Box"}


class SheetChooserApi(ModalApi):

    def __init__(self):
        super().__init__()
        self._selected = set()

    def toggle(self, name: str, checked: bool) -> None:
        if checked:
            self._selected.add(name)
        else:
            self._selected.discard(name)


class MatcherApi(ModalApi):
    """
    js_api for the results sample matcher. Method names match ResultsSampleMatcher's Qt slots.
    Only records choices; WebResultsUI.match_samples builds the Results on the calling thread.
    """

    def __init__(self):
        super().__init__()
        # NOTE: row -> {enabled, sample, result}. Keyed by the result's row on the page, not its displayed value as in
        # the Qt version, so two results showing the same value no longer overwrite each other's match.
        self._matches = {}

    def set_match(self, enabled: bool, sample: str, row: str, result: str) -> None:
        self._matches[row] = dict(enabled=enabled, sample=sample, result=result)

    def update_match(self, sample: str, row: str) -> None:
        if row in self._matches:
            self._matches[row]["sample"] = sample

def _association(procedure, sample: str):
    """
    Finds the procedure's sample association for a 'sample_id' or 'sample_id:well' choice.
    """
    if ":" in sample:
        sample_id, well = sample.split(":", 1)
        row, column = convert_well_to_row_column(well)
    else:
        sample_id, row, column = sample, None, None
    return next((assoc for assoc in procedure.proceduresampleassociation
                if assoc.sample.sample_id == sample_id and assoc.row == row and assoc.column == column), None)

def _match_page(results: list, results_var_name: str, samples: list) -> str:
    """
    The results matching page: per result, a tick box, its value and the sample (or sample:well) it belongs to.
    Port of templates/results_sample_match.html; browser code in p_scripts/results_match_js.py.
    NOTE: The whole result is kept as JSON in data-value (it used to be Python's repr, parsed back with a quote swap,
    which broke on None/True/False or an apostrophe in any value).
    """
    options = [f"{assoc.sample.sample_id}:{assoc.well}" if assoc.well else assoc.sample.sample_id for assoc in samples]
    spacer = Markup("&nbsp;&nbsp;")
    page = h.html[
        default_head("Matching results"),
        h.body[
            (h.div(class_="resultholder", data_row=str(row), style="border-style: solid; border-width: 2px")[
                h.input(type="checkbox", id=f"{row}_check", class_="checker"), spacer,
                h.span(id=f"{row}_var", class_="variable", data_value=json.dumps(result, default=str))[
                    str(result.get(results_var_name, "")) if isinstance(result, dict) else str(result)
                ], spacer,
                h.select(id=f"{row}_select", class_="selecter", disabled=True)[(h.option(value=option)[option] for option in options)],
            ] for row, result in enumerate(results, start=1)),
            h.script[Markup(RESULTS_MATCH_JS)],
        ],
    ]
    return _plain(page)

def _sheet_page(sheetnames: list) -> str:
    page = h.html[
        h.body(style="font: 14px 'Segoe UI' sans-serif;")[
            h.p["Select the sheet to import"],
            ([h.label[h.input(type="checkbox", onchange=f"pywebview.api.toggle({json.dumps(name)}, this.checked)"), " ", name], h.br] for name in sheetnames)
        ]
    ]
    return _plain(page)
    # boxes = "".join(
    #     f'<label><input type="checkbox" onchange="pywebview.api.toggle('
    #     f'{html_lib.escape(json.dumps(name))}, this.checked)"> {html_lib.escape(name)}</label><br>'
    #     for name in sheetnames)
    # return f'<html><body style="font: 14px \'Segoe UI\', sans-serif;"><p>Select the sheet to import:</p>{boxes}</body></html>'

class GelApi(ModalApi):

    def __init__(self):
        super().__init__()
        self._result = None

    def finish(self, result: dict) -> None:
        # NOTE: One call that both stores the form and closes, so no separate update can arrive late.
        self._result = result
        self.accept()


def _gel_controls(procedure, resultstype: str) -> dict:
    """
    Controls table layout, with the same defaults as ControlsForm.
    """
    settings = procedure.load_resultstype_settings(resultstype) or {}
    try:
        tip = "\n".join(f"{item.sample_id} - CELL {item.well}" for item in procedure.sample if item.is_control < 0)
    except TypeError:
        tip = ""
    return dict(
        tip=tip,
        headers=settings.get('column headers', ["Negative Control Key", "Description", "Results - 65 C", "Results - 63 C", "Results - Spike"]),
        ntcs=settings.get('ntcs', ["RSL-NTC", "ENC-NTC", "NTC"]),
        ntc_types=settings.get('ntc types', ["Processing Negative (PBS)", "Extraction Negative (Extraction buffers ONLY)",
                                            "Artic no-template control (mastermix ONLY)"]),
    )


def _png_base64(image) -> str:
    """
    The image as base64 PNG for display, scaled to 8 bits if it's e.g. a 16-bit TIFF.
    """
    from PIL import Image
    if image.mode not in ("L", "RGB", "RGBA"):
        pixels = np.array(image).astype(float)
        span = pixels.max() - pixels.min() or 1
        image = Image.fromarray((255 * (pixels - pixels.min()) / span).astype(np.uint8))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")



# NOTE: (label, id, min, max) for the image sliders, in percent.
GEL_SLIDERS = [("Zoom", "zoom", 25, 400), ("Brightness", "brightness", 50, 300), ("Contrast", "contrast", 50, 300)]


def _gel_page(title: str, image_b64: str, controls: dict) -> str:
    """
    The Gel Box window: the gel image with view sliders, and the controls table (one row per negative control,
    a Neg/Pos box per results column) with a comment. Browser code is in p_scripts/gel_page_js.py.
    """
    headers, columns, tip = controls["headers"], controls["headers"][2:], controls["tip"]
    ntcs = [(ntc, ntc_type) for ntc, ntc_type in zip_longest(controls["ntcs"], controls["ntc_types"]) if ntc]
    page = h.html[
        h.head[h.meta(charset="utf-8"), h.title[title], h.style[Markup(css)]],
        h.body[
            h.div(class_="viewer")[h.img(id="gel", src=f"data:image/png;base64,{image_b64}")],
            h.div(class_="sliders")[
                (h.label[label, " ", h.input(type="range", id=name, min=low, max=high, value=100)]
                for label, name, low, high in GEL_SLIDERS)
            ],
            h.div(class_="bottom")[
                h.table[
                    # NOTE: The first header's tooltip lists the plate's negative controls (None leaves it out).
                    h.tr[h.th(title=tip or None, class_="tip" if tip else None)[headers[0]], h.th[headers[1]],
                        [h.th[column] for column in columns]],
                    (h.tr[h.td[ntc], h.td[ntc_type or ""],
                        [h.td[h.input(list="negpos", value="Neg", data_row=ntc, data_col=column)] for column in columns]]
                    for ntc, ntc_type in ntcs),
                ],
                h.label["Comments:", h.br, h.textarea(id="comment")],
            ],
            h.datalist(id="negpos")[h.option["Neg"], h.option["Pos"]],
            h.div(class_="buttons")[
                h.button(type="button", id="gel-cancel")["Cancel"],
                h.button(type="button", id="gel-ok")["OK"],
            ],
            h.script[Markup(GEL_PAGE_JS)],
        ],
    ]
    # NOTE: A plain str, not markupsafe.Markup: pywebview's WebView2 backend (pythonnet) rejects str subclasses.
    return _plain(page)
    

class WebResultsUI(object):
    """
    The dialogs the results managers need, shown with pywebview. Use only from a pywebview API call.
    """

    def __init__(self, window):
        # NOTE: Main window, used as the owner of the file picker.
        self._window = window

    def choose_file(self, filetypes: str, parent=None) -> Path | None:
        filetypes = re.sub(r"\s+(?=\*)", ";", filetypes)
        result = self._window.create_file_dialog(webview.FileDialog.OPEN, file_types=(filetypes,))
        if not result:
            return None
        return Path(result if isinstance(result, str) else result[0])

    def choose_sheets(self, workbook) -> list:
        api = SheetChooserApi()
        if not exec_window("Select Excel Sheet", add_buttons(_sheet_page(workbook.sheetnames)), api, width=380, height=360):
            return []
        return [workbook[name] for name in workbook.sheetnames if name in api._selected]

    

    def match_samples(self, procedure, results: list, results_var_name: str, results_type: str) -> list:
        from backend.db.models import Results
        api = MatcherApi()
        page = _match_page(results, results_var_name, procedure.proceduresampleassociation)
        if not exec_window("Matching results", add_buttons(page), api):
            return []
        output = []
        for row, match in api._matches.items():
            if not match["enabled"]:
                continue
            try:     
                result = json.loads(match["result"])
            except JSONDecodeError as e:
                logger.exception(f"Could not decode string: {match['result']} due to\n{e}")
                continue
            date_analyzed = result.pop("date_analyzed", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            output.append(Results(sampleprocedureassociation=_association(procedure, match["sample"]), result=result,
                                resultstype=results_type, date_analyzed=date_analyzed))
        return output    

    def gel_results(self, procedure, image, resultstype: str) -> dict | None:
        api = GelApi()
        title = Path(getattr(image, "filename", "") or "Gel image").name
        page = _gel_page(title, _png_base64(image), _gel_controls(procedure, resultstype))
        if not exec_window(title, page, api, width=1300, height=950):
            return None
        return api._result

    