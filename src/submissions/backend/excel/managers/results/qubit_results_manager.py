"""

"""
from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
from pathlib import Path
# from backend.db.models import 
from backend.validators.pydant import PydProcedure
from openpyxl import Workbook
from openpyxl.worksheet.worksheet import Worksheet
# from frontend.widgets.results_sample_matcher import ResultsSampleMatcher
# from tools import get_application_from_parent
# from frontend.widgets.functions import select_open_file
from backend.excel.parsers.results_parsers.qubit_results_parser import QubitSampleParser, QubitInfoParser
from . import DefaultResultsManager


class QubitManager(DefaultResultsManager):

    resultstype = "Qubit"

    def __init__(self, procedure: PydProcedure, parent, input_object: Path | str | Workbook | Worksheet | None = None, ui=None):
        if input_object is None:
            if ui is None:
                raise ValueError(f"{self.__class__.__name__} needs a ui (webui.results.WebResultsUI) or a file.")
            input_object = ui.choose_file(filetypes="CSV Files (*.csv)", parent=parent)
        if input_object is None:
            # NOTE: Cancelled. Stop here, or DefaultResultsManager would open the file picker a second time.
            raise FileNotFoundError("No results file selected.")
        super().__init__(procedure=procedure, parent=parent, input_object=input_object, ui=ui)
        self.sample_matcher()

    def sample_matcher(self):
        sqli = self.procedure.sql_instance
        for result in self.ui.match_samples(procedure=sqli, results=list(self.sample_parser.parsed_info),
                                              results_var_name="original_sample_conc.", results_type="Qubit"):
            result.save()

    def procedure_to_pydantic(self) -> None:
        """
        Qubit doesn't produce procedure-level results, so this method returns None.
        """
        return None

    def parse(self):
        if isinstance(self.input_object, Workbook):
             worksheet = self.get_worksheet(1)
        elif isinstance(self.input_object, Worksheet):
            worksheet = self.input_object
        else:
            raise TypeError(f"Unknown input object type: {type(self.input_object)}")
        self.info_parser = QubitInfoParser(worksheet=worksheet, procedure=self.procedure)
        self.sample_parser = QubitSampleParser(worksheet=worksheet, procedure=self.procedure)
        self.info = {k:v for k, v in self.info_parser.parsed_info}
        self.samples = [item for item in self.sample_parser.parsed_info]

__all__ = ["QubitManager"]