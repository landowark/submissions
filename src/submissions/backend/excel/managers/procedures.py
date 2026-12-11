"""
Module for manager of Procedure object.
"""
from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
from openpyxl.workbook import Workbook
from openpyxl.worksheet.worksheet import Worksheet
from backend.excel.managers import DefaultManager
from typing import TYPE_CHECKING, Literal
from pathlib import Path
from backend.excel.parsers import procedure_parsers, DefaultParser
from backend.excel.writers import DefaultTableWriter, DefaultInfoWriter
if TYPE_CHECKING:
    from backend.db.models import ProcedureType
    from backend.validators.pydant import PydProcedureType
    from backend.db.models import BaseClass
    from backend.validators.pydant import PydBaseClass


class DefaultProcedureManager(DefaultManager):

    _DEFAULT_PARSERS = {
        "info":      procedure_parsers.ProcedureInfoParser,
        "reagent":   procedure_parsers.ProcedureReagentParser,
        "equipment": procedure_parsers.ProcedureEquipmentParser,
        "sample":    procedure_parsers.ProcedureSampleParser,
    }

    def __init__(self, parent, input_object: Path | str | PydBaseClass | BaseClass | Workbook | Worksheet | None = None,
                 proceduretype: str | ProcedureType | PydProcedureType | None = None, **kwargs):
        from backend.db.models import ProcedureType, BaseClass
        from backend.validators import pydant
        if proceduretype is None:
            try:
                proceduretype = input_object.proceduretype
            except AttributeError:
                proceduretype = None
        match proceduretype:
            case str():
                proceduretype = ProcedureType.query(name=proceduretype, limit=1)
                if isinstance(proceduretype, ProcedureType):
                    self.proceduretype = proceduretype.to_pydantic()
                else:
                    self.proceduretype = None
            case ProcedureType():
                self.proceduretype = proceduretype.to_pydantic()
            case  _:
                self.proceduretype = proceduretype
        assert self.proceduretype is not None, "Procedure type must be provided to ProcedureManager"
        super().__init__(parent, input_object, **kwargs)
        match input_object:
            case _ if issubclass(input_object.__class__, pydant.PydBaseClass):
                self.pyd.sample = [sample.to_pydantic() for sample in input_object.sql_instance.sample]
                self.pyd.results = [result.to_pydantic() for result in input_object.sql_instance.results]
            case _ if issubclass(input_object.__class__, BaseClass):
                self.pyd.sample = [sample.to_pydantic() for sample in input_object.sample]
                self.pyd.results = [result.to_pydantic() for result in input_object.results]

    # @property
    # def reagent_exclude(self) -> List[str]:
    #     return self.pyd.reagent_exclude

    # @property
    # def reagent_order(self) -> List[str]:
    #     return self.pyd.reagent_order

    # @property
    # def equipment_exclude(self) -> List[str]:
    #     return self.pyd.equipment_exclude

    # @property
    # def equipment_order(self) -> List[str]:
    #     return self.pyd.equipment_order

    # def _order_names(self, field: str, active: bool) -> list[str]:
    #     """
    #     Names from the procedure type's stored order list (info_exclude_order / sample_exclude_order).
    #     active=False gives the excluded names; active=True gives the kept names in their saved order.
    #     """
    #     items = getattr(self.proceduretype, field, None) or []
    #     chosen = [item for item in items if bool(item.get("active")) == active]
    #     if active:
    #         chosen = sorted(chosen, key=lambda item: item.get("index", 0))
    #     return [item["name"] for item in chosen]

    # # NOTE: Override DefaultManager's versions, which read self.pyd: PydProcedure has no info_exclude etc.
    # @property
    # def info_exclude(self) -> list[str]:
    #     return self._order_names("info_exclude_order", active=False)

    # @property
    # def info_order(self) -> list[str]:
    #     return self._order_names("info_exclude_order", active=True)

    # @property
    # def sample_exclude(self) -> list[str]:
    #     return self._order_names("sample_exclude_order", active=False)

    # @property
    # def sample_order(self) -> list[str]:
    #     return self._order_names("sample_exclude_order", active=True)

    # @property
    # def _pyd_object(self):
    #     from backend.validators.pydant import PydProcedure
    #     return PydProcedure

    def _resolve_operator(self, operation: Literal['parse', 'write'], role: str) -> type:
        """
        Look up a named parser for this procedure type, falling back to the default.
        Logs a clear warning when a custom parser is not found, rather than silently
        catching AttributeError.

        :param operation: The operation to resolve, either 'parse' or 'write'.
        :type operation: Literal['parse', 'write']
        :param role: The role of the operator, e.g., 'info', 'reagent', 'equipment', 'sample'.
        :type role: str
        """
        class_name = f"{self.proceduretype.name.replace(' ', '')}{role.title()}{operation.title()}r"
        cls = getattr(procedure_parsers, class_name, None)
        if cls is None:
            match operation:
                case "parse":
                    cls = self._DEFAULT_PARSERS[role]
                # case "write":
                #     cls = self._DEFAULT_WRITERS[role]
                case _:
                    cls = DefaultParser
        return cls
    
    def parse(self):
        self.info_parser      = self._resolve_operator("parse", "info")(worksheet=self.input_object)
        self.reagent_parser   = self._resolve_operator("parse", "reagent")(worksheet=self.input_object, start_row=self.info_parser.end_row)
        self.equipment_parser = self._resolve_operator("parse","equipment")(worksheet=self.input_object, start_row=self.reagent_parser.end_row)
        self.sample_parser    = self._resolve_operator("parse","sample")(worksheet=self.input_object, start_row=self.equipment_parser.end_row)
        self.procedure = self.info_parser.to_pydantic()
        self.procedure.reagentlot = self.reagent_parser.to_pydantic()
        self.procedure.sample = self.sample_parser.to_pydantic()
        self.procedure.equipment = self.equipment_parser.to_pydantic()
        return self.procedure

    def write(self, workbook: Workbook) -> Workbook:
        from backend.db import Results
        from backend.validators.pydant import PydResults
        sheet = f"{self.proceduretype.name[:20]} Quality"
        self.info_writer = DefaultInfoWriter(self.pyd.export_info(caller="writer"), sheet=sheet)
        workbook = self.info_writer.write_to_workbook(workbook)
        self.reagent_writer = DefaultTableWriter(self.pyd.reagentlot_table(caller="writer"), sheet=sheet)
        workbook = self.reagent_writer.write_to_workbook(workbook, start_row=self.info_writer.end_row)
        self.equipment_writer = DefaultTableWriter(self.pyd.equipment_table(caller="writer"), sheet=sheet)
        workbook = self.equipment_writer.write_to_workbook(workbook, start_row=self.reagent_writer.end_row)
        self.sample_writer = DefaultTableWriter(self.pyd.padded_sample_table(caller="writer"), sheet=sheet)
        workbook = self.sample_writer.write_to_workbook(workbook, start_row=self.equipment_writer.end_row)
        # # TODO: Find way to group results by result_type.
        self.result_writers = []
        for resulttype_name, parents in self.pyd.sql_instance.grouped_results.items():
            # NOTE: One sheet per results type. The results build their own blocks (PydResults.export_info and
            #  export_tables, with any per-type layout registered there); the writers only put them on the sheet.
            grouped_writer = {}
            info_result = parents['info']
            if isinstance(info_result, list):
                info_result = info_result[-1] if info_result else None
            if isinstance(info_result, Results):
                try:
                    info_result = info_result.to_pydantic()
                except AttributeError as e:
                    logger.exception(f"Couldn't convert {info_result} for export: {e}")
                    info_result = None
            sample_results = [res.to_pydantic() if hasattr(res, "to_pydantic") else res for res in parents['sample']]
            first = info_result if info_result is not None else next(iter(sample_results), None)
            if first is None:
                continue
            sheet = first.write_sheet_name
            start_row = 1
            # NOTE: The procedure type's lists for this results type, for the export (caller "writer").
            procedure = self.pyd.sql_instance
            info = info_result.arranged_info(exclude=procedure.results_info_exclude(resulttype_name, "writer"),
                                            order=procedure.results_info_order(resulttype_name, "writer")) if info_result is not None else None
            if info is not None:
                grouped_writer['info'] = DefaultInfoWriter(info, sheet=sheet)
                workbook = grouped_writer['info'].write_to_workbook(workbook)
                start_row = grouped_writer['info'].end_row
            grouped_writer['sample'] = []
            for caption, df in PydResults.export_tables(sample_results,
                                                        exclude=procedure.results_sample_exclude(resulttype_name, "writer"),
                                                        order=procedure.results_sample_order(resulttype_name, "writer")):
                writer = DefaultTableWriter(df, sheet=sheet, caption=caption)
                workbook = writer.write_to_workbook(workbook, start_row=start_row)
                grouped_writer['sample'].append(writer)
                start_row = writer.end_row
            self.result_writers.append(grouped_writer)
        return workbook
    

__all__ = ["DefaultProcedureManager"]