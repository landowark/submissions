"""
Save the page in a window as a PDF without the print dialog.

NOTE: window.print() hands the page to WebView2's print dialog. Physical printers and OneNote work from there, but its
"Save as PDF" and "Microsoft Print to PDF" both need a Save As box opened by the dialog itself, and inside pywebview's
window that box never appears (the dialog just closes or refreshes its preview). Here Python asks where to save
(pywebview's own Save dialog), then WebView2 writes the PDF directly with CoreWebView2.PrintToPdfAsync. The page's
@media print rules still apply, so the toolbar stays out of the PDF.
"""
from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
import re, webview, htpy as h

# NOTE: The button for a page's toolbar. Errors come back as {ok: False, message} and are shown in an alert.
SAVE_PDF_ONCLICK = ("window.pywebview.api.save_pdf().then(function (r) { if (r && !r.ok && r.message) "
                    "{ window.alert(r.message); } })")


def save_pdf_button(label: str = "Save PDF") -> h.Element:
    return h.button(type="button", onclick=SAVE_PDF_ONCLICK)[label]


def save_pdf(window: webview.Window, filename: str) -> dict:
    """
    Asks where to save, then writes the window's page there as a PDF.

    :param window: The pywebview window whose page is saved.
    :param filename: Suggested file name (".pdf" is added).
    :return: {ok: True, path} or {ok: False, message} (message is None when the user cancelled).
    """
    filename = re.sub(r'[<>:"/\\|?*]+', "_", filename).strip() or "export"
    chosen = window.create_file_dialog(webview.FileDialog.SAVE, save_filename=f"{filename}.pdf",
                                       file_types=("PDF files (*.pdf)",))
    if not chosen:
        return dict(ok=False, message=None)
    path = chosen if isinstance(chosen, str) else chosen[0]
    if not path.lower().endswith(".pdf"):
        path += ".pdf"
        try:
            # NOTE: Windows only (pythonnet's System module). window.native is pywebview's WinForms form.
            from System import Func, Type
            form = window.native
        except ImportError as e:
            logger.error(f"Saving PDFs needs the Windows app: {e}")
            return dict(ok=False, message="Saving PDFs only works in the Windows app.")
        started = {}
    
        def start():
            # NOTE: Everything WebView2 runs here, on the window's UI thread: even reading CoreWebView2 from another
            # thread fails ("CoreWebView2 can only be accessed from the UI thread"). Backgrounds are on so plate map
            # wells and highlighted cells keep their colours (the default PDF leaves them white).
            try:
                core = form.webview.CoreWebView2
                settings = core.Environment.CreatePrintSettings()
                settings.ShouldPrintBackgrounds = True
                started["task"] = core.PrintToPdfAsync(path, settings)
            except Exception as e:
                started["error"] = e
    
            try:
                form.Invoke(Func[Type](start))
                if "error" in started:
                    raise started["error"]
                task = started["task"]
                # NOTE: Poll, don't block on task.Result: a blocking .NET call keeps Python's GIL, and pywebview's WebView2
                #  event handlers (Python, on the UI thread) need it while the PDF is made, so .Result waited forever with no
                #  file and no error. time.sleep lets them run.
                waited = 0.0
                while not task.IsCompleted and waited < TIMEOUT:
                    time.sleep(0.1)
                    waited += 0.1
                if not task.IsCompleted:
                    logger.error(f"WebView2 didn't finish {path} within {TIMEOUT} s")
                    return dict(ok=False, message=f"Saving the PDF timed out after {TIMEOUT} seconds.")
                if task.IsFaulted:
                    raise Exception(str(task.Exception))
                ok = bool(task.Result)
            except Exception as e:
                logger.exception(f"Couldn't save PDF to {path}: {e}")
                return dict(ok=False, message=f"Couldn't save the PDF: {e}")
            logger.info(f"PrintToPdfAsync finished for {path}: {ok} after {waited:.1f} s")
            if not ok:
                return dict(ok=False, message=f"WebView2 couldn't write {path}. Is the file open in another program?")
            if not os.path.exists(path):
                logger.error(f"PrintToPdfAsync reported success but {path} doesn't exist")
                return dict(ok=False, message=f"WebView2 said it saved the PDF, but {path} isn't there.")
            return dict(ok=True, path=path)
     

class PdfApi(object):
    """
    js_api for a window whose only Python call is Save PDF (e.g. the Cost Report).
    """

    def __init__(self, filename: str):
        self._window = None
        self._filename = filename

    def save_pdf(self) -> dict:
        return save_pdf(self._window, self._filename)
    