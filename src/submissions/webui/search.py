"""
Search windows for the web UI. Replaces frontend.widgets.omni_search.SearchBox.
The page is built with htpy (HTML as Python objects) and its browser code is written in Python and
compiled to JavaScript with PScript, so there's no template or hand-written JS for this window.
"""
from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
import json
from threading import Timer
from typing import Callable
import htpy as h
from markupsafe import Markup
from .p_scripts.search_page_js import SEARCH_PAGE_JS
import webview
from .api import db_call
from . import css


class SearchApi(object):
    """
    js_api for one search window. Port of SearchBox / FieldSearch / SearchResults.
    """
    def __init__(self, ctx, object_type: type, on_pick: Callable[[object], str | None] | None = None):
        """
        :param on_pick: Pick mode: double-clicking a row calls this with the object (in this window's session, so
            take plain values from it) instead of opening its details. It returns an error message to show, or None,
            and then this window closes. Used by the procedure form's Insert Sample.
        """
        self._ctx = ctx
        self._window = None
        self._object_type = object_type
        self._on_pick = on_pick
        self.title = f"{'Pick' if on_pick else 'Search'} {self._object_type.__name__}"
        self._last_model = object_type
        # NOTE: ids of the last results, by row, so double-click doesn't need to re-query by column values.
        self._ids = []
        self._window = webview.create_window(self.title, html=self._page, js_api=self, width=1000, height=750)

    @property
    def _page(self) -> str:
        """
        The whole search page as an HTML string, CSS and JS included.
        """
        
        subclasses = [cls.__name__ for cls in self._object_type.__subclasses__()]
        subclass_select = None
        if subclasses:
            subclass_select = h.label["Type ", h.select(id="subclass")[(h.option[name] for name in ["Any"] + subclasses)]]
        page = h.html[
            # h.head[h.meta(charset="utf-8"), h.title[title], h.style[Markup(_css(STYLE))]],
            h.head[h.meta(charset="utf-8"), h.title[self.title], h.style[Markup(css)]],
            h.body(data_verb="insert" if self._on_pick else "open")[
                h.h2[self.title],
                subclass_select,
                h.div(id="fields"),
                h.p(id="message"),
                h.div(id="results")[h.table[h.thead, h.tbody]],
                h.script[Markup(SEARCH_PAGE_JS)],
            ],
        ]
        # NOTE: htpy renders to markupsafe.Markup, a str subclass. pythonnet (used by pywebview's WebView2 backend)
        # won't pass a str subclass to .NET, so NavigateToString rejects it; hand over a plain str.
        return str.__str__(str(page))

    
    def _model(self, subclass: str | None):
        if not subclass or subclass == "Any":
            return self._object_type
        found = self._object_type.find_subclasses(class_name=subclass)
        return found[0] if isinstance(found, list) else (found or self._object_type)
    
    @db_call
    def fields(self, subclass: str | None = None) -> list:
        return self._model(subclass).get_searchables()
    
    @db_call
    def search(self, fields: dict, subclass: str | None = None) -> dict:
        model = self._model(subclass)
        objects = model.fuzzy_search(**{key: value for key, value in fields.items() if value})
        self._last_model = model
        self._ids = [obj.id for obj in objects]
        if not objects:
            return dict(columns=[], data=[])
        df = model.results_to_df(objects=objects)
        if df is None or df.empty:
            return dict(columns=[], data=[])
        if "id" in df.columns:
            # NOTE: Same id formatting as SearchResults.setData.
            df["id"] = df["id"].astype(str).str.zfill(3)
        return json.loads(df.to_json(orient="split", index=False, date_format="iso", default_handler=str))
    
    @db_call
    def open(self, row: int) -> dict:
        obj = self._ctx.database.session().get(self._last_model, self._ids[int(row)])
        if self._on_pick is not None:
            if obj is None:
                return dict(ok=False, message="That row is no longer in the database.")
            problem = self._on_pick(obj)
            if problem:
                return dict(ok=False, message=problem)
            # NOTE: Closed just after this call returns, so pywebview can still deliver the reply to this page.
            Timer(0.1, self._window.destroy).start()
            return dict(ok=True, message="")
        # NOTE: Same rule as SearchResults.parse_row: only types with edit_from_search open anything,
        # and Sample.edit_from_search just shows details.
        if obj is None or not hasattr(obj, "edit_from_search"):
            return dict(ok=False, message=f"Nothing to open for a {self._last_model.__name__}.")
        from .details import open_details_window
        open_details_window(self._ctx, obj)
        return dict(ok=True, message="")

# def open_search_window(ctx, object_type: type) -> None:
#     api = SearchApi(ctx, object_type)
#     api._window = webview.create_window(title, html=api._page(), js_api=api, width=1000, height=750)
