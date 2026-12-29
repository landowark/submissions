"""
Module for default excel writers
"""
from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.workbook.workbook import Workbook
from openpyxl.worksheet.worksheet import Worksheet
from openpyxl.cell import MergedCell
from pandas import DataFrame
from openpyxl.utils.dataframe import dataframe_to_rows
from tools import handle_keys, handle_results


class DefaultWriter(object):
    """
    Default object to handle writing of pydantic objects to Excel files.

    :cvar start_row: Default row to start writing at.
    :ivar pydantic_object: Object to be written to file.
    """

    start_row = 1

    def __repr__(self) -> str:
        try:
            return f"{self.__class__.__name__}<{self.filepath.stem}>"
        except AttributeError:
            return f"{self.__class__.__name__}<Unknown Filepath>"

    def __init__(self, pydant_obj, *args, **kwargs):
        """
        :param pydant_obj: Object to be written to file.
        :type pydant_obj: PydBaseClass
        """
        self.pydant_obj = pydant_obj
        if isinstance(self.pydant_obj, list):
            self.write_sheet = pydant_obj[0].class_config.write_sheet
        else:
            self.write_sheet = pydant_obj.class_config.write_sheet    
        
    
    def write_to_workbook(self, workbook: Workbook, sheet: str | None = None,
                          start_row: int | None = None, *args, **kwargs):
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
        
        if not sheet:
            sheet = self.write_sheet
        self.sheet = sheet
        sheetnames = workbook.sheetnames
        if isinstance(sheetnames, property):
            try:
                sheetnames = sheetnames.fget(workbook)
            except Exception as e:
                logger.exception(f"Couldn't resolve workbook sheetnames property due to {e}")
                sheetnames = []
        if self.sheet not in sheetnames:
            try:
                logger.debug(f"Attempting to name first sheet '{self.sheet}'")
                self.worksheet = workbook["Sheet"]
                self.worksheet.title = self.sheet
            except KeyError:
                logger.error(f"First sheet already taken, making new sheet.")
                self.worksheet = workbook.create_sheet(title=self.sheet)
        else:
            self.worksheet = workbook[self.sheet]
        try:
            assert hasattr(self, "worksheet")
        except AssertionError:
            raise AssertionError(f"This object {self} has no worksheet")
        start_row = self.delineate_start_row(start_row=start_row)
        self.worksheet = self.prewrite(self.worksheet, start_row=start_row)
        self.start_row = self.delineate_start_row(start_row=start_row)
        # NOTE: Declared in child classes
        self.end_row = self.delineate_end_row(start_row=start_row)
        return workbook

    def delineate_start_row(self, start_row: int | None = None) -> int:
        """
        Gets the first black row.

        :param start_row: row to start looking at. Defaults to 1.
        :type start_row: int
        :returns: First row including/after start_row with all negative values
        :rtype: int
        """
        if not start_row:
            try:
                start_row = self.__class__.start_row
            except AttributeError as e:
                logger.exception(f"Couldn't get start row due to {e}")
                start_row = 1
        for iii, row in enumerate(self.worksheet.iter_rows(min_row=start_row), start=start_row):
            if all([item.value is None for item in row]):
                return iii
        if self.worksheet.max_row == 1:
            return self.worksheet.max_row + 1
        else:
            return self.worksheet.max_row + 2

    def prewrite(self, worksheet: Worksheet, **kwargs) -> Worksheet:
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

    @staticmethod
    def format_worksheet_row(worksheet: Worksheet, row: int, font: dict | None = None, fill: dict | None = None,
                                align: dict | None = None) -> Worksheet:
        """
        Styles one row: by default the table header look (white bold text, blue fill, centred).
        Check openpyxl.styles.Font / PatternFill / Alignment for the allowed keys.
        """
        font_ = Font(**(font or dict(color="ffffffff", bold=True)))
        fill_ = PatternFill(**(fill or dict(start_color='376589', end_color='376589', fill_type="solid")))
        align_ = Alignment(**(align or dict(horizontal="center")))
        for cell in worksheet[row]:
            cell.font = font_
            cell.fill = fill_
            cell.alignment = align_
        return worksheet


class DefaultInfoWriter(DefaultWriter):
    """
    Writes a dict as Key | Value rows, e.g. PydProcedure.export_info. Keys get display names (handle_keys), values
    plain text (handle_results with html=False). Replaces DefaultKEYVALUEWriter: the dict is built by the model.
    """

    def __init__(self, data: dict, sheet: str, title: str | None = None, formatter=None):
        """
        :param data: The rows, in order: {field name: value}.
        :param sheet: The worksheet to write to (created if missing).
        :param title: Optional banner row above the rows, e.g. "Submitter Info" (was ClientSubmissionInfoWriter.prewrite).
        """
        self.data = dict(data or {})
        self.write_sheet = sheet
        self.title = title
        if formatter is None:
            from backend.validators.pydant import PydBaseClass
            formatter = PydBaseClass
        self.formatter = formatter

    def prewrite(self, worksheet: Worksheet, start_row: int = 1, **kwargs) -> Worksheet:
        """
        Prepare the worksheet for writing: add a banner row if self.title is set, and style it. 
        The rows will be written starting at start_row + 1 (or +2 if there's a title).

        :param worksheet: The worksheet to prepare.
        :type worksheet: Worksheet
        :param start_row: Row in which to start writing. Defaults to None.
        :type start row: int | None
        :returns: The prepared worksheet.
        :rtype: Worksheet
        """
        if self.title:
            banner = PatternFill(start_color='376589', end_color='376589', fill_type="solid")
            worksheet.cell(row=start_row, column=1, value=self.title)
            worksheet.cell(row=start_row, column=1).alignment = Alignment(horizontal="center")
            worksheet.cell(row=start_row, column=1).font = Font(bold=True, color="FFFFFF")
            worksheet.cell(row=start_row, column=1).fill = banner
            worksheet.cell(row=start_row, column=2).fill = banner
        return worksheet

    def delineate_end_row(self, start_row: int = 1) -> int:
        """
        The row after the last one written. NOTE: DefaultWriter.write_to_workbook passes the row it started at, which
        is the banner's row when there's a title, so the rows start one further down.

        :param start_row: Row in which to start writing. Defaults to None.
        :type start row: int | None
        :returns: The row after the last one written.
        :rtype: int
        """
        return start_row + len(self.data) + (1 if self.title else 0)
    
    def write_to_workbook(self, workbook: Workbook, start_row: int | None = None, *args, **kwargs) -> Workbook:
        """
        Writes the rows to self.write_sheet, from start_row (or the first blank row after it).

        :param workbook: The workbook object to be written to.
        :type workbook: Workbook
        :param start_row: Row in which to start writing. Defaults to None.
        :type start row: int | None
        :returns: The workbook. self.start_row / self.end_row are the first row written and the row after the last.
        :rtype: Workbook
        """
        workbook = super().write_to_workbook(workbook=workbook, sheet=self.write_sheet, start_row=start_row)
        for ii, (key, value) in enumerate(self.data.items(), start=self.start_row):
            self.worksheet.cell(column=1, row=ii, value=key)
            match value:
                case str() | int() | float():
                    pass
                case _:
                    value = self.formatter.handle_results(value, caller="writer")
            if value is None:
                continue
            self.worksheet.cell(column=2, row=ii, value=value)
        self.worksheet = self.columns_best_fit(worksheet=self.worksheet)
        return workbook


class DefaultTableWriter(DefaultWriter):
    """
    Writes a DataFrame as a table (styled header row, then one row per record), e.g. PydProcedure.reagentlot_table.
    Values are written as plain text (handle_results with html=False). Replaces DefaultTABLEWriter and
    NewDefaultTABLEWriter: the columns, their order, padding and linked fields are all decided by the model.
    """

    def __init__(self, df: DataFrame, sheet: str, blank_zeros: bool = False, caption: str | None = None, formatter=None):
        """
        :param df: The table; its column names are written as the header row.
        :param sheet: The worksheet to write to (created if missing).
        :param blank_zeros: Blank out 0 / "None" cells and centre the table (was ClientSubmissionSampleWriter.postwrite).
        :param caption: Optional title row above the header, e.g. a Diomni PCR sheet name (was DiomniPCRSampleWriter).
        """
        self.df = df
        self.write_sheet = sheet
        self.blank_zeros = blank_zeros
        self.caption = caption
        if formatter is None:
            from backend.validators.pydant import PydBaseClass
            formatter = PydBaseClass
        self.formatter = formatter

    def delineate_end_row(self, start_row: int = 1) -> int:
        """
        (Caption row +) header row + one row per record, and a blank row after.

        :param start_row: Row in which to start writing. Defaults to None.
        :type start row: int | None
        :returns: The row after the last one written.
        :rtype: int
        """
        return start_row + len(self.df) + 2 + (1 if self.caption else 0)

    def write_to_workbook(self, workbook: Workbook, start_row: int | None = None, *args, **kwargs) -> Workbook:
        """
        Writes the table to self.write_sheet, from start_row (or the first blank row after it).

        :param workbook: The workbook object to be written to.
        :type workbook: Workbook
        :param start_row: Row in which to start writing. Defaults to None.
        :type start row: int | None
        :returns: The workbook. self.start_row is the header row; self.end_row the row to start the next block at.
        """
        workbook = super().write_to_workbook(workbook=workbook, sheet=self.write_sheet, start_row=start_row)
        if self.caption:
            # NOTE: Written here rather than in prewrite: prewrite's row then makes DefaultWriter skip a row.
            cell = self.worksheet.cell(row=self.start_row, column=1, value=self.caption)
            cell.font = Font(bold=True, color="ffffffff", size=16)
            cell.fill = PatternFill(start_color='376589', end_color='376589', fill_type="solid")
            cell.alignment = Alignment(horizontal="center")
            self.start_row += 1
        for r_idx, row in enumerate(dataframe_to_rows(self.df, index=False, header=True), self.start_row):
            for c_idx, value in enumerate(row, 1):
                value = self.formatter.handle_results(value, caller="writer")
                if not isinstance(value, str):
                    print(type(value))
                if value is None:
                    continue
                self.worksheet.cell(row=r_idx, column=c_idx, value=value)
        self.worksheet = self.postwrite(self.worksheet)
        return workbook

    def postwrite(self, worksheet: Worksheet) -> Worksheet:
        """
        Performs post-processing on the worksheet after writing the table: best-fit columns, 
        style header row, optionally blank out 0 / "None" cells and centre the table.

        :param worksheet: The worksheet to post-process.
        :type worksheet: Worksheet
        :returns: The post-processed worksheet.
        :rtype: Worksheet
        """
        worksheet = self.columns_best_fit(worksheet=worksheet)
        worksheet = self.format_worksheet_row(worksheet=worksheet, row=self.start_row)
        if self.blank_zeros:
            for row in worksheet.iter_rows(min_row=self.start_row, max_row=self.end_row):
                for cell in row:
                    if isinstance(cell, MergedCell):
                        continue
                    if cell.value in [0, "0", "None"]:
                        cell.value = ""
                    cell.alignment = Alignment(horizontal="center")
        return worksheet


__all__ = ["DefaultWriter", "DefaultInfoWriter", "DefaultTableWriter"]
