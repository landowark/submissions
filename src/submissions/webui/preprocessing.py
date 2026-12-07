"""
Preprocessing (results settings) for the web UI, e.g. the Diomni PCR plate map.
Implements the interface of backend.excel.writers.results_settings.QtSettingsUI.
"""
from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
import re
from pathlib import Path
import webview, htpy as h
from markupsafe import Markup
from .modal import ModalApi, exec_window
from .components import _plain, default_head
from .p_scripts.settings_page_js import SETTINGS_PAGE_JS

# NOTE: (value, label) for the Diomni reporter dyes.
DIOMNI_REPORTERS = [("aby", "ABY"), ("cy5", "CY5"), ("fam", "FAM"), ("jun", "JUN"), ("mustang_purple", "Mustang Purple"),
                    ("ned", "NED"), ("rox", "ROX"), ("sybr", "SYBR"), ("tamra", "TAMRA"), ("vic", "VIC")]

# NOTE: Page-only layout for the settings rows (the rest comes from app.css via default_head).
SETTINGS_PAGE_CSS = """
#dynamicForm .form-row { display: flex; gap: 15px; align-items: flex-end; margin-bottom: 15px; padding: 10px;
                         border: 1px solid #eee; border-radius: 8px; }
#dynamicForm .field-group { display: flex; flex-direction: column; }
#dynamicForm label { font-size: 0.85rem; font-weight: bold; margin-bottom: 5px; }
#dynamicForm input, #dynamicForm select { padding: 8px; border: 1px solid #ccc; border-radius: 4px; }
#dynamicForm input[type="color"] { width: 50px; height: 38px; padding: 2px; }
#dynamicForm button { padding: 8px 15px; cursor: pointer; border-radius: 4px; border: none; font-weight: bold; height: 38px; color:
 white; }
#dynamicForm .add-btn { background-color: #28a745; }
#dynamicForm .remove-btn { background-color: #dc3545; }
"""

def _ensure_hex(color: str | None) -> str:
    """
    A setting's colour as hex for <input type="color">: 'RGB(0,123,255)' -> '#007bff'. Defaults to '#007bff'.
    """
    if not color:
        return "#007bff"
    match = re.match(r"\s*rgb\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", color, re.IGNORECASE)
    if match:
        return "#{:02x}{:02x}{:02x}".format(*(int(part) for part in match.groups()))
    return color

def _diomni_row(values: dict, first: bool = False):
    """
    One Diomni PCR target. The first row has the add button; the others can be removed.
    """
    return h.div(class_="form-row")[
        h.div(class_="field-group")[
            h.label["Target Name"],
            h.input(type="text", data_key="Target Name", value=values.get("Target Name") or "", required=True),
        ],
        h.div(class_="field-group")[
            h.label["Reporter"],
            h.select(data_key="Reporter")[
                (h.option(value=value, selected=values.get("Reporter") == value)[label] for value, label in DIOMNI_REPORTERS)
            ],
        ],
        h.div(class_="field-group")[
            h.label["Target Color"],
            h.input(type="color", data_key="Target Color", value=_ensure_hex(values.get("Target Color"))),
        ],
        h.button(type="button", class_="add-btn")["+"] if first else h.button(type="button", class_="remove-btn")["-"],
    ]

def _diomni_settings_page(settings: list | None) -> str:
    """
    The Diomni PCR settings page: one row per target. Port of templates/diomnipcr_settings.html.
    """
    # NOTE: Only a list of target dicts is a saved setup; anything else (e.g. {'qPCR': {}} before the first save) starts
    # with one blank row, as the old template did.
    rows = [item for item in settings if isinstance(item, dict)] if isinstance(settings, list) else []
    rows = rows or [{}]
    page = h.html[
        default_head("Diomni PCR Settings"),
        h.body[
            h.style[Markup(SETTINGS_PAGE_CSS)],
            h.form(id="dynamicForm", onsubmit="return false")[
                h.div(id="rowContainer")[(_diomni_row(values, first=index == 0) for index, values in enumerate(rows))],
                h.template(id="row-template")[_diomni_row({})],
            ],
            h.div(style="padding: 10px 0; display: flex; gap: 8px; justify-content: flex-end;")[
                h.button(type="button", id="settings-cancel")["Cancel"],
                h.button(type="button", id="settings-ok")["OK"],
            ],
            h.script[Markup(SETTINGS_PAGE_JS)],
        ],
    ]
    return _plain(page)

# NOTE: Settings pages by the name DefaultSettings asks for: f"{results type name without spaces, lower case}_settings".
SETTINGS_PAGES = {
    "diomnipcr_settings": _diomni_settings_page,
}

class SettingsApi(ModalApi):
    """
    js_api for the settings window. update_settings matches DefaultSettingsDialog's Qt slot.
    """

    def __init__(self, settings):
        super().__init__()
        self._settings = settings

    def update_settings(self, settings) -> None:
        self._settings = settings

class WebSettingsUI(object):
    """
    The dialogs DefaultSettings needs, shown with pywebview. Use only from a pywebview API call.
    """

    def __init__(self, window):
        # NOTE: Main window, used as the owner of the save dialog.
        self._window = window

    def edit_settings(self, settings, template_name: str):
        page = SETTINGS_PAGES.get(template_name)
        if page is None:
            raise ValueError(f"No settings page for {template_name!r}.")
        api = SettingsApi(settings)
        if not exec_window("Settings", page(settings), api, width=900, height=600):
            return None
        return api._settings

    def choose_save_file(self, default_name: str, file_extension: str) -> Path | None:
        result = self._window.create_file_dialog(
            webview.FileDialog.SAVE, save_filename=f"{default_name}.{file_extension}",
            file_types=(f"{file_extension.upper()} files (*.{file_extension})",))
        if not result:
            return None
        return Path(result if isinstance(result, str) else result[0])