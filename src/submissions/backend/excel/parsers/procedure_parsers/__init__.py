"""
Default procedure parsers (currently unused).
"""
from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
from typing import Generator
from backend.excel.parsers import DefaultTABLEParser, DefaultKEYVALUEParser
from openpyxl.worksheet.worksheet import Worksheet


class ProcedureInfoParser(DefaultKEYVALUEParser):

    def __init__(self, worksheet: Worksheet, start_row: int =1, end_row: int | None = None, *args, **kwargs):
        """
        :param worksheet: The Excel worksheet to parse.
        :type worksheet: Worksheet
        :param start_row: The starting row for parsing. Defaults to 1.
        :type start_row: int
        :param end_row: The ending row for parsing. If None, it will be determined automatically.
        :type end_row: int | None
        :param *args: Additional positional arguments.
        :param **kwargs: Additional keyword arguments.
        """
        from backend.validators.pydant import PydProcedure
        super().__init__(worksheet=worksheet, start_row=start_row, end_row=end_row, *args, **kwargs)
        self._pyd_object = PydProcedure

    @property
    def parsed_info(self) -> Generator[tuple, None, None]:
        """
        Information parsed from the worksheet. Yields tuples of key-value pairs, with special handling for the "procedure_type" key.

        :yield: Tuples of key-value pairs from the parsed information.
        :rtype: Generator[tuple, None, None]
        """
        for item in super().parsed_info:
            if item[0] == "procedure_type":
                yield ("proceduretype", item[1])
            else:
                yield item


class ProcedureSampleParser(DefaultTABLEParser):

    def __init__(self, worksheet: Worksheet, start_row: int =1, end_row: int | None = None, *args, **kwargs):
        from backend.validators.pydant import PydSample
        super().__init__(worksheet=worksheet, start_row=start_row, end_row=end_row, *args, **kwargs)
        self._pyd_object = PydSample

    @property
    def parsed_info(self) -> Generator[dict, None, None]:
        """
        Information parsed from the worksheet. Yields dictionaries of sample information, with an added "rank" key indicating the order of the samples.
        
        :yield: Dictionaries of sample information.
        :rtype: Generator[dict, None, None]
        """
        for ii, sample in enumerate(super().parsed_info, start=1):
            sample['rank'] = ii
            yield sample


class ProcedureReagentParser(DefaultTABLEParser):

    def __init__(self, worksheet: Worksheet, start_row: int =1, end_row: int | None = None, *args, **kwargs):
        from backend.validators.pydant import PydReagent
        super().__init__(worksheet=worksheet, start_row=start_row, end_row=end_row, *args, **kwargs)
        self._pyd_object = PydReagent

    @property
    def parsed_info(self):
        """
        Information parsed from the worksheet. Yields dictionaries of reagent information, with special handling for missing "lot" values and renaming of certain keys.
        
        :yield: Dictionaries of reagent information.
        :rtype: Generator[dict, None, None]
        """
        output = super().parsed_info
        for item in output:
            if item.get('lot', None) is None:
                continue
            item['reagentrole'] = item.pop('reagent_role', "NA")
            item['reagent'] = item.pop('reagent_name', "NA")
            yield item


class ProcedureEquipmentParser(DefaultTABLEParser):

    def __init__(self, worksheet: Worksheet, start_row: int =1, end_row: int | None = None, *args, **kwargs):
        from backend.validators.pydant import PydProcedureEquipmentAssociation
        super().__init__(worksheet=worksheet, start_row=start_row, end_row=end_row, *args, **kwargs)
        self._pyd_object = PydProcedureEquipmentAssociation

    @property
    def parsed_info(self):
        """
        Information parsed from the worksheet. Yields dictionaries of equipment information, with additional details fetched from the database based on the equipment name.
        
        :yield: Dictionaries of equipment information.
        :rtype: Generator[dict, None, None]
        """
        from backend.db.models import Equipment
        output = super().parsed_info
        for item in output:
            equipment = item.get('equipment', None)
            if equipment is None :
                continue
            eq = Equipment.query(name=equipment)
            item['asset_number'] = eq.asset_number
            item['nickname'] = eq.nickname
            item['processversion'] = item.pop("process_version", None)
            item['tipslot'] = item.pop("tips_lot", None)
            item['equipmentrole'] = item.pop('equipment_role', None)
            yield item

__all__ = ["ProcedureInfoParser", "ProcedureSampleParser", "ProcedureReagentParser", "ProcedureEquipmentParser"]
