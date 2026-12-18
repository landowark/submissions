"""
Details windows for the web UI. Replaces frontend.widgets.submission_details.SubmissionDetails.
"""
from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
from webui.components import _plain
from datetime import datetime
from getpass import getuser
import htpy as h
import webview
from . import db_call
from .pdf import save_pdf_button, save_pdf


class DetailsApi(object):
    """
    js_api for one details window. Method names match the Qt slots the templates call through `backend`.
    """

    def __init__(self, ctx, obj):
        self._ctx = ctx
        self._window = None
        # NOTE: (model class, id) pairs; ORM objects can't be kept because every call runs on a new thread.
        self._current = (type(obj), obj.id)
        self._history = []
        title, html = self._page(obj)
        self._window = webview.create_window(title, html=html, js_api=self, width=1000, height=750)

    def _toolbar(self):
        """
        The Back / Export PDF bar at the top of every details page; hidden when printing.
        NOTE: Back is handled by DETAILS_PAGE_JS (#details-back); it's disabled while there's nothing to go back to.
        """
        return h.fragment[
            h.div(id="details-toolbar", style="padding: 6px 0 10px; display: flex; gap: 8px;")[
                h.button(type="button", id="details-back", disabled=not self._history)["Back"],
                h.button(type="button", onclick="window.print()")["Print"],
                save_pdf_button(),
            ],
            h.style["@media print { #details-toolbar { display: none !important; } }"],
        ]

    def _page(self, obj) -> tuple[str, str]:
        """
        Renders an object's details page.

        :return: Window title and html.
        """
        pyd = obj.to_pydantic()
        html = pyd.to_html(creation=False)
        html = html.replace("<body>", "<body>" + _plain(self._toolbar()), 1)
        self._pdf_name = str(getattr(pyd.name, 'value', pyd.name))
        return f"{pyd.__class__.__name__} Details - {self._pdf_name}", html

    def save_pdf(self) -> dict:
        """
        Saves the page shown as a PDF (webui.pdf: the print dialog's own PDF options don't work in pywebview).
        """
        return save_pdf(self._window, self._pdf_name)
     

    def _show(self, obj, push: bool = True) -> dict:
        if push and self._current is not None:
            self._history.append(self._current)
        self._current = (type(obj), obj.id)
        title, html = self._page(obj)
        self._window.set_title(title)
        # self._window.load_html(html)
        return dict(title=title, html=html)

    def _reload(self, push: bool = False) -> None:
        model, id = self._current
        return self._show(self._ctx.database.session().get(model, id), push=push)

    @db_call
    def show_sub_details(self, sub_name: str, sub_type: str) -> None:
        """
        Shows another object's details in this window (a.data-link clicks).
        """
        from backend.db import models
        clss = models.BaseClass.find_subclasses(class_name=sub_type)
        if isinstance(clss, list):
            clss = clss[0] if clss else None
        if not clss:
            logger.error(f"No class found for {sub_type}.")
            return
        obj = clss.query(name=sub_name, limit=1)
        if isinstance(obj, list):
            obj = obj[0] if obj else None
        if obj is None:
            logger.error(f"{sub_type} with name {sub_name} not found.")
            return
        # self._show(obj)
        return self._show(obj)

    @db_call
    def sign_off(self, run_name: str) -> None:
        """
        Marks a run as complete. The template only shows the button to users with permission.
        """
        from backend.db.models import Run
        from tools import is_power_user
        # NOTE: Checked here too, not only by hiding the button: the page's script can call this directly.
        if not is_power_user():
            raise PermissionError(f"User {getuser()} isn't allowed to sign off runs.")
        logger.info(f"Signing off on {run_name} - ({getuser()})")
        run = Run.query(name=run_name)
        run.signed_by = getuser()
        run.completed_date = datetime.now()
        run.save()
        return self._reload()

    @db_call
    def back(self) -> None:
        if not self._history:
            return
        self._current = self._history.pop()
        return self._reload()

# def open_details_window(ctx, obj) -> None:
#     """
#     Opens a new details window for a database object.
#     """
#     api = DetailsApi(ctx)
#     api._current = (type(obj), obj.id)
#     title, html = api._page(obj)
#     api._window = webview.create_window(title, html=html, js_api=api, width=1000, height=750)