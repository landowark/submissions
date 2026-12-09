"""
Module for manager defaults.
"""
from __future__ import annotations
from logging import getLogger
from typing import List

logger = getLogger(f"submissions.{__name__}")
from copy import deepcopy
from pathlib import Path
from backend.validators import pydant
from backend.db.models import BaseClass
from openpyxl.workbook import Workbook
from openpyxl.worksheet.worksheet import Worksheet
from openpyxl.utils.dataframe import dataframe_to_rows
from pandas import DataFrame
from PIL.ImageFile import ImageFile
from csv import reader as csvreader
from tools import handle_keys, handle_results


class DefaultManager(object):

    """
    The job of the manager class is to handle the interface between excel files and pydantic objects, 
    converting one to the other.
    """

    def __new__(cls, *args, **kwargs):
        """
        Is called before __init__. Ensures filepath is present.
        """
        try:
            input_object = kwargs.get('input_object') or args[1]
        except IndexError:
            input_object = None
        if isinstance(input_object, str):
            input_object = Path(input_object)
        if isinstance(input_object, Path):
            try:
                assert input_object.exists()
            except AssertionError:
                raise FileNotFoundError(f"File {input_object} does not exist.")
        instance = super().__new__(cls)
        instance.input_object = input_object
        return instance

    def __init__(self, parent, input_object: Path | str | pydant.PydBaseClass | BaseClass | Workbook | Worksheet | None = None, **kwargs):
        self.parent = parent
        self.input_object = input_object
        self.sheets = self.set_sheets()
        self.set_pyd()

    def set_sheets(self) -> List[dict]:
        try:
            return self.__class__.sheets
        except AttributeError:
            return [dict(sheet="Client Info", start_row=1)]

    def set_pyd(self, _depth: int=0):
        if _depth > 2:
            raise RecursionError("set_pyd called too many times; could not resolve input_object.")
        match self.input_object:
            case Workbook() | Worksheet() | ImageFile():
                self.pyd = self.parse()
            case _ if issubclass(self.input_object.__class__, pydant.PydBaseClass):
                self.pyd = self.input_object
            case _ if issubclass(self.input_object.__class__, BaseClass):
                self.pyd = self.input_object.to_pydantic()
            case _:
                logger.warning(f"Unmatched input object: {type(self.input_object)}. Looking for file.")
                if self.parent is not None:
                    from frontend.widgets.functions import select_open_file
                    # TODO: Allow for multiple filters. For now, just look for xlsx.
                    self.input_object = select_open_file(filetypes="Excel Files (*.xlsx)", obj=get_application_from_parent(self.parent))
                    if self.input_object is not None:
                        self.set_pyd(_depth=_depth + 1)
                else:
                    raise ValueError(f"No parent, cannot get user input.")

    def parse(self):
        raise NotImplementedError("Parse only implemented in subclasses.")

    @property
    def _pyd_object(self):
        try:
            return getattr(pydant, f"Pyd{self.__class__.__name__.replace('Manager', '').replace('Default', '')}")
        except AttributeError as e:
            logger.exception(
                f"Couldn't get pyd object: Pyd{self.__class__.__name__.replace('Manager', '').replace('Default', '')}, using {self.__class__.pyd_name}")
            try:
                return getattr(pydant, self.__class__.pyd_name)
            except AttributeError:
                logger.exception(f"Couldn't get pyd object using pyd_name. Returning None")
                return None
        
    @classmethod
    def csv2xlsx(cls, filepath):
        wb = Workbook()
        ws = wb.active
        with open(filepath, "r") as f:
            reader = csvreader(f, delimiter=",")
            for row in reader:
                ws.append(row)
        return wb, ws

    def to_pydantic(self):
        return self.pyd

    def get_worksheet(self, sheet: Worksheet | str | int = 0):
        match sheet:
            case Worksheet():
                return sheet
            case str():
                return self.input_object[sheet]
            case int():
                return self.input_object.worksheets[sheet - 1]
            case _:
                raise TypeError(f"Invalid type for worksheet retrieval: {type(sheet)}")

    @staticmethod
    def delineate_start_row(worksheet: Worksheet, start_row: int = 1) -> int:
        """
        Gets the first blank row.

        :param start_row: row to start looking at. Defaults to 1.
        :type start_row: int
        :returns: First row including/after start_row with all negative values
        :rtype: int
        """
        for iii, row in enumerate(worksheet.iter_rows(min_row=start_row), start=start_row):
            if all([item.value is None for item in row]):
                return iii
        if worksheet.max_row == 1:
            return worksheet.max_row + 1
        else:
            return worksheet.max_row + 2

    def write_dataframe_to_worksheet(self, df: DataFrame, worksheet: Worksheet, start_row: int = 1, *args, **kwargs) -> Worksheet:
        """
        Write to a named sheet of a provided workbook. Will create new sheet if named one doesn't exist.

        :param workbook: The workbook object to be written to.
        :type workbook: Workbook
        :param sheet: The name of the sheet to which to write. Defaults to None. If None will attempt to get from cvar Writer.sheet
        :type type: str | None
        :param start_row: Row in which to start writing. Defaults to None. 
        :type start row: int | None
        :param records: List of objects to write to rows. One record per row.
        :type records: List[dict]
        :returns: Workbook with values written.
        :rtype: Workbook
        """
        rows = dataframe_to_rows(df, index=False, header=True)
        for r_idx, row in enumerate(rows, start_row):
            for c_idx, value in enumerate(row, 1):
                value = handle_results(value, html=False)
                if value is None:
                    continue
                worksheet.cell(row=r_idx, column=c_idx, value=value)
        worksheet = self.postwrite(worksheet)
        return worksheet

    def write_dictionary_to_worksheet(self, dc: dict, worksheet: Worksheet, start_row: int = 1, *args, **kwargs) -> Worksheet:
        """
        Write to a named sheet of a provided workbook. Will create new sheet if named one doesn't exist.

        :param workbook: The workbook object to be written to.
        :type workbook: Workbook
        :param sheet: The name of the sheet to which to write. Defaults to None. If None will attempt to get from cvar Writer.sheet
        :type type: str | None
        :param start_row: Row in which to start writing. Defaults to None. 
        :type start row: int | None
        :returns: Workbook with values written.
        :rtype: Workbook
        """
        for ii, (k, v) in enumerate(dc.items(), start=start_row):
            worksheet.cell(column=1, row=ii, value=handle_keys(k))
            value = handle_results(v, html=False)
            if value is None:
                continue
            worksheet.cell(column=2, row=ii, value=value)
        worksheet = self.postwrite(worksheet)
        return worksheet

    def prewrite(self, worksheet: Worksheet, **kwargs) -> Worksheet:
        """
        Steps taken to make a worksheet ready to receive values.

        To be defined in child classes.

        :param worksheet: The worksheet which to prepare.
        :type worksheet: Worksheet
        :returns: In this case, the same worksheet.
        """
        return worksheet

    def postwrite(self, worksheet: Worksheet, ** kwargs) -> Worksheet:
        """
        Steps taken to make a worksheet ready to receive values.

        To be defined in child classes.

        :param worksheet: The worksheet which to prepare.
        :type worksheet: Worksheet
        :returns: In this case, the same worksheet.
        """
        return worksheet

    @classmethod
    def columns_best_fit(cls, worksheet: Worksheet) -> Worksheet:
        """
        Make all columns' widths best fit.

        :param worksheet: The worksheet on which to change column widths.
        :type worksheet: 
        """
        for col in worksheet.columns:
            setlen = 0
            try:
                column = col[0].column_letter  # Get the column name
            except AttributeError:
                continue
            for cell in col:
                if len(str(cell.value)) > setlen:
                    setlen = len(str(cell.value))
            set_col_width = setlen + 5
            # Note: Setting the column width
            worksheet.column_dimensions[column].width = set_col_width
        return worksheet


from .clientsubmissions import *
from .procedures import *
from .results import *
from .runs import *
