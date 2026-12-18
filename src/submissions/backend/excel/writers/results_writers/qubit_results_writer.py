"""
Writers for PCR results from Qubit device
"""
from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
from openpyxl import Workbook
from . import DefaultResultsInfoWriter, DefaultResultsSampleWriter


class QubitInfoWriter(DefaultResultsInfoWriter):

    def write_to_workbook(self, workbook: Workbook, start_row: int = 1, *args, **kwargs) -> Workbook:
        """
        Essentially a no-op for Qubit results. This is because Qubit results are not written as key-value pairs, but rather as rows of sample data.
        Currently this method only updates the end_row attribute of the writer to the provided start_row value. This is necessary for proper formatting of the Excel sheet.

        :param workbook: The workbook object to be written to.
        :type workbook: Workbook
        :param start_row: Row in which to start writing. Defaults to None.
        :type start row: int | None
        :returns: Workbook with values written.
        :rtype: Workbook
        """
        self.end_row = start_row
        return workbook


class QubitSampleWriter(DefaultResultsSampleWriter):

    def write_to_workbook(self, workbook: Workbook, sheet: str | None = None, start_row: int = 1, *args, **kwargs) -> Workbook:
        """
        Updates start_row to be one less than the provided value, then calls super().write_to_workbook() to write the sample data to the workbook.

        :param workbook: The workbook object to be written to.
        :type workbook: Workbook
        :param sheet: The name of the sheet to write to. If None, will use the default sheet name.
        :type sheet: str | None
        :param start_row: Row in which to start writing. Defaults to None.
        :type start row: int | None
        :returns: Workbook with values written.
        :rtype: Workbook
        """
        start_row -= 1
        workbook = super().write_to_workbook(workbook, sheet, start_row, *args, **kwargs)
        return workbook

    
__all__ = ["QubitInfoWriter", "QubitSampleWriter"]