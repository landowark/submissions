"""
Module for managing Runs object
"""
from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
from openpyxl.workbook.workbook import Workbook
from backend.excel.managers import DefaultManager


class DefaultRunManager(DefaultManager):

    def write(self, workbook: Workbook | None = None) -> Workbook:
        """
        Write the Run object to an Excel workbook.

        :param workbook: An optional Workbook object to write to. If not provided, a new Workbook will be created.
        :type workbook: Workbook or None
        :return: The Workbook object with the Run data written to it.
        :rtype: Workbook
        """
        from backend.excel.managers import DefaultClientSubmissionManager, DefaultProcedureManager
        logger.info(f"Initializing write")
        clientsubmission = self.pyd.sql_instance.clientsubmission
        # Question: what the hell is this even for?
        # Answer: It's to write all the client submission info apparently
        self.clientsubmission = DefaultClientSubmissionManager(parent=self.parent, 
                                                               input_object=clientsubmission)
        if not workbook:
            workbook = Workbook()
        self.clientsubmission.pyd.add_run_comments(run=self.pyd)
        workbook = self.clientsubmission.write(workbook=workbook)
        self.procedures = []
        for procedure in self.pyd.sql_instance.procedure:
            procedure = DefaultProcedureManager(parent=self.parent, input_object=procedure)
            workbook: Workbook = procedure.write(workbook=workbook)
            self.procedures.append(procedure)
        return workbook

__all__ = ["DefaultRunManager"]