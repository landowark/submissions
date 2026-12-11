"""
htpy versions of the manager pages: templates/managers/default_manager.html (the object picker) and
templates/managers/manager_form.html (an object's form, PydBaseClass.html_form).

Browser code is in p_scripts/manager_page_js.py
"""
from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
from operator import itemgetter
from markupsafe import Markup
import json, webview, htpy as h
from .window_thread import WindowThread, on_window_thread
from .components import *
from .p_scripts.ordered_list_js import ORDER_LIST_JS
from .p_scripts.manager_page_js import MANAGER_PAGE_JS


class ManagerForm(object):

    def __init__(self, ctx, object_type: type):
        from backend.db.models import BaseClass
        self._ctx = ctx
        self._window = None
        self._thread = WindowThread(ctx)
        self._object_type = object_type
        self._sql_type = BaseClass.find_subclasses(class_name=object_type.__name__.replace('Pyd', ''))
        self._pydant = None
        html = self._thread.run(self._page)
        self._window = webview.create_window(f"Manage {self._sql_type.__name__}", html=html, js_api=self, width=1100, height=800)
        self._window.events.closed += self._thread.close
    
    def _page(self):
        """
        The object picker page (default_manager.html). The chosen object's form is loaded into #object_form.
        """
        page = h.html[
            default_head(title=f"Manage {self._sql_type.__name__}"),
            # NOTE: data-object tells the page script which class is managed (e.g. to protect Default SubmissionType).
            h.body(data_object=self._sql_type.__name__)[
                h.select(id="initial_object")[Markup(self._picker_options())],
                h.div(id="object_form"),
                h.script[Markup(MANAGER_PAGE_JS)],
                h.script[Markup(ORDER_LIST_JS)]
            ],
        ]
        return _plain(page)

    def _picker_options(self) -> str:
        """
        The <option>s for #initial_object, rebuilt from the database so a newly saved object shows up.
        """
        q = self._sql_type.query()
        objects = sorted(
            [dict(name=item.name, active=item.is_active) for item in q if item.name != "Default SubmissionType"],
            key=itemgetter("active"), reverse=True) if q is not None else []
        object_list = [dict(name="", active=True), dict(name="--New--", active=True)] + objects
        return _plain(h.fragment[(h.option(value=item["name"],
                                            style=None if item["active"] else "color:gray",
                                            title=None if item["active"] else "Inactive")[item["name"]]
                                for item in object_list)])

    @on_window_thread
    def update_selection(self, selection: str) -> str:
        if selection == "--New--":
            self._pydant = self._object_type()
            self._pydant.new = True
        else:
            sql_instance = self._object_type._sql_class.query(name=selection, limit=1)
            if not sql_instance:
                logger.error(f"Could not find instance with name: {selection}")
                self._pydant = None
                return ""
            self._pydant = sql_instance.to_pydantic()
            self._pydant.new = False
        return self._pydant.create_manager_form()

    @on_window_thread
    def get_results_order_form(self, field: str, resultstype: str) -> str:
        """
        A results type's two order lists (info and sample fields, each with details / writer boxes), shown under the
        procedure type's results types when one is clicked in Selected Options. Other association lists: nothing.
        The lists are the unsaved edits if there are any, else the saved ones, plus fields found in recent results.
        """
        if field != "resultstype" or self._pydant is None or not resultstype:
            return ""
        sql = getattr(self._pydant, "sql_instance", None)
        assoc = next((item for item in (getattr(sql, "proceduretyperesultstypeassociation", None) or [])
                    if item.resultstype.name == resultstype), None)
        columns = []
        for kind, label in (("info", "info fields"), ("sample", "sample fields")):
            field_name = f"resultstype_{kind}_exclude_order"
            pending = (getattr(self._pydant, field_name, None) or {}).get(resultstype)
            if assoc is not None:
                items = assoc.order_items(kind, stored=pending)
            else:
                # NOTE: Added but not saved yet: no results to look at.
                items = [dict(item, index=ii) for ii, item in enumerate(pending or [])]
            columns.append(_keyed_order_column(field_name, resultstype, f"{resultstype} {label}", items))
        return _plain(h.fragment[columns])

    @on_window_thread
    def update_results_order(self, field: str, resultstype: str, items: list) -> None:
        """
        Stores one results type's order list (sent by ordered_list_js); the other types' lists are left as they are.
        Saved with Submit, like the other fields.
        """
        lists = dict(getattr(self._pydant, field, None) or {})
        lists[resultstype] = items
        setattr(self._pydant, field, lists)

    @on_window_thread
    def update_instrumentedattribute(self, field: str, value: str) -> None:
        self._pydant.update_instrumentedattribute(field, value)

    @on_window_thread
    def get_association_form(self, field: str, value: str | None = None) -> str:
        # NOTE: manager.js passes the selected value too; the Qt slot ignored it.
        if self._pydant is None:
            raise AttributeError("No object selected. Unable to get association form.")
        # NOTE: Was manager_form(...), which doesn't exist (NameError). Association forms have no Submit button.
        return self._pydant.get_association_class(field)().create_manager_form()

    @on_window_thread
    def add_relationship(self, field: str, value: str, data: dict | None = None) -> None:
        self._pydant.add_relationship(field, value, data)

    @on_window_thread
    def remove_relationship(self, field: str, value: str) -> None:
        self._pydant.remove_relationship(field, value)

    @on_window_thread
    def submit(self) -> str | None:
        logger.debug(f"Converting to sql:\n{pformat(self._pydant.__dict__)}")
        try:
            sql_instance = self._pydant.to_sql()
            if isinstance(sql_instance, tuple):
                sql_instance = sql_instance[0]
            logger.debug(f"Output sql:\n{pformat(sql_instance.__dict__)}")
            sql_instance.save()
        except Exception as e:
            logger.exception(f"Couldn't save {self._sql_type.__name__}: {e}")
            message = json.dumps(f"Couldn't save: {e}")
            self._window.evaluate_js(f"alert({message})")
            return
        self._pydant = None
        # self._window.load_html(self._page())
        self._pydant = None
        return self._picker_options()

    def save_html(self) -> None:
        # NOTE: OmniManager.write_html is an empty stub, so this does nothing in the Qt app either.
        pass
