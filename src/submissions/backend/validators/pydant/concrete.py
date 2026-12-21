
from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
from functools import cached_property
from re import compile as rcompile
from csv import writer as csvwriter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Dict, Generator, List, Literal, Tuple, TYPE_CHECKING, Union, ClassVar
from pydantic import AfterValidator, ConfigDict, Field, field_validator, computed_field, model_validator
from backend.validators import RSLNamer
from backend.validators.shared import coerce_none_to_na, parse_optional_datetime, booleanize, parse_expiry
from backend.validators.pydant import PydConcrete, SourcedField, _coerce_datetime_field, _coerce_int_field, _coerce_str_field, RelationshipField
from backend.validators.pydant.abstract import PydEquipmentRole, PydProcedureType, PydReagent, PydResultsType, PydReagentRole
from pandas import DataFrame
from markupsafe import Markup
import htpy as h
from webui.components import *
from webui.p_scripts.rich_tooltip_js import RICH_TOOLTIP_JS
from webui.p_scripts.procedure_form_js import PROCEDURE_FORM_JS
from webui.p_scripts.plate_map_js import PLATE_MAP_JS
from tools import (
    Alert, AlertStatus, Report, convert_well_to_row_column, get_prioritized_dict_prefix, handle_results, iterable_enforcer, 
    convert_row_column_to_well, sort_by_attr_or_key, ResultsMode, handle_keys, is_power_user
)
if TYPE_CHECKING:
    from backend.db.models.submissions import Run, ClientSubmission


class PydResults(PydConcrete, arbitrary_types_allowed=True):

    id: int | None = Field(default=None)
    result: dict | list = Field(default_factory=dict, repr=False)
    resultstype: Annotated[str | PydResultsType, RelationshipField(uselist=False)] = Field(default="NA")
    image: None | bytes = Field(default=None, repr=False)
    procedure: Annotated[str | PydProcedure | None, RelationshipField(uselist=False)] = Field(default=None)
    sample: Annotated[str | PydSample | None, RelationshipField(uselist=False)] = Field(default=None)
    date_analyzed: datetime | None = Field(default=None, repr=False, validate_default=True)
    is_sample: bool = Field(default=False, repr=False)

    model_config = ConfigDict(
            json_schema_extra = {"excluded": ['excluded', 'id', 'misc_info', 'rank', 'enabled', 'result', 'comment',
                                              'sampleclientsubmissionassociation', 'sampleprocedureassociation', 'resultstype',
                                              'write_sheet_name']},
        )

    @field_validator("date_analyzed", mode="before")
    @classmethod
    def parse_analyzed(cls, value):
        return parse_optional_datetime(value)

    @computed_field
    @property
    def name(self) -> str:
        if isinstance(self.procedure, PydProcedure):
            assoc = self.procedure.name
        else:
            assoc = self.procedure
        if isinstance(self.resultstype, PydResultsType):
            resultstype = self.resultstype.name
        else:
            resultstype = self.resultstype
        return f"{assoc}-{resultstype}"

    @property
    def improved_dict(self) -> dict:
        """
        Creates a dict for this result, with sample_id first (if any), then the result dict, prioritized by the results type's sample_key_order (if any) or info_key_order (if no sample).

        :return: dict with sample_id (if any) and result dict, prioritized by results type's key order.
        :rtype: dict
        """
        output = super().improved_dict
        if self.sample:
            output['sample_id'] = self.sample.name if isinstance(self.sample, PydSample) else self.sample
            output['result'] = get_prioritized_dict_prefix(self.result, target_prefixes=self.resultstype.sample_key_order)
        else:
            output['result'] = get_prioritized_dict_prefix(self.result, target_prefixes=self.resultstype.info_key_order)
        return output

    @property
    def write_sheet_name(self) -> str:
        """
        Returns the name of the sheet to which this result should be written in an Excel workbook. If the result has an associated sample, the sheet name is derived from the sample's name; otherwise, it is derived from the results type's name.
        
        :returns: The name of the sheet for writing this result.
        :rtype: str
        """
        return self.sql_instance.write_sheet_name

    # NOTE: The procedure manager writes one sheet per results type: export_info of the procedure-level result (if
    #  any) as Key | Value rows, then each table from export_tables(sample-level results). Types with their own layout
    #  register functions under their name with register_export (see Qubit and Diomni PCR below the class); the
    #  rest use the defaults. Replaces the results writers (DefaultResultsInfoWriter / DefaultResultsSampleWriter...).
    export_info_exclude: ClassVar[List[str]] = ["excluded", "sampleprocedureassocation", "img", "sample"]
    export_sample_exclude: ClassVar[List[str]] = ["excluded", "name", "procedure", "sample", "sampleprocedureassociation",
                                                "result", "image", "img", "plate_barcode", "resultstype", "reagent_lot#",
                                                "is_sample", "id", "write_sheet_name"]
    export_sample_order: ClassVar[List[str]] = ["sample_id"]
    _export_info_by_type: ClassVar[dict] = {}
    _export_tables_by_type: ClassVar[dict] = {}

    @classmethod
    def register_export(cls, resultstype: str, info=None, tables=None, columns=None, tooltip=None) -> None:
        """
        Gives a results type its own export layout.

        :param resultstype: The results type's name, e.g. "Diomni PCR".
        :param info: function(result: PydResults) -> dict | None, the Key | Value rows (None: no info block).
        :param tables: function(results: List[PydResults]) -> List[tuple[str | None, DataFrame]], captioned tables.
        :param columns: function(results: List[PydResults]) -> List[str], the raw column names those tables can have
        (what the type's sample order list offers). Give it whenever tables is given.
        :param tooltip: function(results: List[PydResults], fields: List[str]) -> List[str], a sample's tooltip lines.
        """
        if info is not None:
            cls._export_info_by_type[resultstype] = info
        if tables is not None:
            cls._export_tables_by_type[resultstype] = tables
        if columns is not None:
            cls._export_columns_by_type[resultstype] = columns
        if tooltip is not None:
            cls._tooltip_by_type[resultstype] = tooltip

    @property
    def resultstype_name(self) -> str:
        """
        Returns the name of the results type associated with this result. If the results type is a PydResultsType object, its name attribute is returned; otherwise, the string representation of the results type is returned.
        
        :returns: The name of the results type.
        :rtype: str
        """
        return self.resultstype.name if isinstance(self.resultstype, PydResultsType) else str(self.resultstype)

    @property
    def export_sample_id(self) -> str | None:
        """
        Gets the sample ID associated with this result. If the result has an associated sample, its name is returned; otherwise, None is returned.

        :returns: The sample ID if available, otherwise None.
        :rtype: str | None
        """
        return self.sample.name if isinstance(self.sample, PydSample) else self.sample

    @property
    def export_info(self) -> dict | None:
        """
        The Key | Value rows for this (procedure-level) result: by default the result dict, less export_info_exclude.
        None means no info block.

        :returns: A dictionary containing the Key | Value pairs for this result, or None if no info block is present.
        :rtype: dict | None
        """
        custom = self._export_info_by_type.get(self.resultstype_name)
        if custom is not None:
            return custom(self)
        result = self.result if isinstance(self.result, dict) else {}
        return {key: value for key, value in result.items() if key not in self.export_info_exclude}

    @staticmethod
    def arrange(data: dict, exclude: List[str] | None = None, order: List[str] | None = None) -> dict:
        """
        data less the keys in exclude, with order's keys first (in that order), then the rest as they were. Keys in
        neither list are kept: they're new fields, shown until the type's list is changed (see order_items).

        :param data: The dictionary to arrange.
        :type data: dict
        :param exclude: List of keys to exclude from the output dictionary.
        :type exclude: List[str] | None
        :param order: List of keys to prioritize in the output dictionary, in the specified order.
        :type order: List[str] | None
        :return: A new dictionary with the specified keys excluded and the remaining keys arranged according to the specified order.
        :rtype: dict
        """
        exclude = set(exclude or [])
        order = [key for key in (order or []) if key in data and key not in exclude]
        return {**{key: data[key] for key in order},
                **{key: value for key, value in data.items() if key not in exclude and key not in order}}

    @staticmethod
    def arrange_columns(df: DataFrame, exclude: List[str] | None = None, order: List[str] | None = None) -> DataFrame:
        """
        arrange() for a table's (raw, not yet display-named) columns.

        :param df: The DataFrame whose columns are to be arranged.
        :type df: DataFrame
        :param exclude: List of column names to exclude from the output DataFrame.
        :type exclude: List[str] | None
        :param order: List of column names to prioritize in the output DataFrame, in the specified order.
        :type order: List[str] | None
        :return: A new DataFrame with the specified columns excluded and the remaining columns arranged according to the specified order.
        :rtype: DataFrame
        """
        columns = list(PydResults.arrange(dict.fromkeys(df.columns), exclude=exclude, order=order))
        return df[columns]

    def arranged_info(self, exclude: List[str] | None = None, order: List[str] | None = None) -> dict | None:
        """
        export_info with a results type's info list applied (Procedure.results_info_exclude / _order). None: no block.

        :param exclude: List of keys to exclude from the output dictionary.
        :type exclude: List[str] | None
        :param order: List of keys to prioritize in the output dictionary, in the specified order.
        :type order: List[str] | None
        :return: A new dictionary with the specified keys excluded and the remaining keys arranged according to the specified order, or None if no info block is present.
        :rtype: dict | None
        """
        info = self.export_info
        return None if info is None else self.arrange(info, exclude=exclude, order=order)
    

    _export_columns_by_type: ClassVar[dict] = {}
    _tooltip_by_type: ClassVar[dict] = {}

    @classmethod
    def tooltip_lines(cls, results: List[PydResults], fields: List[str]) -> List[str]:
        """
        Lines for a sample's plate map tooltip from its results of one type: the given fields (the type's saved sample
        list, ticked for details), in that order. By default "field: value" per result; types with their own layout
        register a function (register_export(tooltip=...)).

        :param results: List of PydResults objects for a sample's results of one type.
        :type results: List[PydResults]
        :param fields: List of field names to include in the tooltip lines.
        :type fields: List[str]
        :return: A list of strings representing the tooltip lines for the sample's results.
        :rtype: List[str]
        """
        results, fields = list(results or []), list(fields or [])
        if not results or not fields:
            return []
        custom = cls._tooltip_by_type.get(results[0].resultstype_name)
        if custom is not None:
            return custom(results, fields)
        lines = []
        for result in results:
            record = result.export_record
            lines += [f"{field}: {cls.handle_results(record[field])}" for field in fields
                        if record.get(field) not in (None, "")]
        return lines
    
    @classmethod
    def export_columns(cls, results: List[PydResults]) -> List[str]:
        """
        The raw column names (before display names) of the tables export_tables would make for these sample-level
        results: what a results type's sample order list offers. Types with their own tables register their own.

        :param results: List of PydResults objects for a sample's results of one type.
        :type results: List[PydResults]
        :return: A list of strings representing the raw column names for the sample-level results tables.
        :rtype: List[str]
        """
        results = list(results or [])
        if not results:
            return []
        custom = cls._export_columns_by_type.get(results[0].resultstype_name)
        if custom is not None:
            return custom(results)
        excluded = set(cls.export_sample_exclude) | {"sql_instance", "new", "excluded"}
        columns = list(dict.fromkeys(key for result in results for key in result.export_record if key not in excluded))
        return [key for key in cls.export_sample_order if key in columns] + [key for key in columns if key not in cls.export_sample_order]
    
    @classmethod
    def export_tables(cls, results: List[PydResults], exclude: List[str] | None = None,
                        order: List[str] | None = None) -> List[tuple[str | None, DataFrame]]:
        """
        The tables for a results type's sample-level results, as (caption, DataFrame) pairs: by default one table, a
        row per result, sample_id first, less export_sample_exclude. (The writers' exclude lists were never applied,
        so the old sheets also had Excluded / Name / Procedure / raw Result / Results Type... columns.)

        :param results: List of PydResults objects for a sample's results of one type.
        :type results: List[PydResults]
        :param exclude: List of column names to exclude from the output DataFrames.
        :type exclude: List[str] | None
        :param order: List of column names to prioritize in the output DataFrames, in the specified order.
        :type order: List[str] | None
        :return: A list of tuples, each containing a caption (sheet name) and a DataFrame representing the sample-level results tables.
        :rtype: List[tuple[str | None, DataFrame]]
        """
        results = list(results or [])
        if not results:
            return []
        custom = cls._export_tables_by_type.get(results[0].resultstype_name)
        if custom is not None:
            return custom(results, exclude=exclude, order=order)
        # NOTE: exclude / order are a results type's sample list (Procedure.results_sample_exclude / _order); the fixed
        #  export_sample_exclude always applies too. Without a stored list, sample_id first as before.
        return [(None, cls._table(results, exclude=list(cls.export_sample_exclude) + list(exclude or []),
                                    order=order or cls.export_sample_order))]

    def result_as_list(self, dict_level: dict | None = None) -> List[dict]:
        """
        Results dict as a list of dicts with name / value keys, recursively descending into nested dicts. Used for
        export_tables when a results type's sample list has no order (or the result has keys not in it).

        :param dict_level: The dictionary level to convert to a list of dicts. If None, the top-level result dict is used.
        :type dict_level: dict | None
        :return: A list of dictionaries, each containing 'name' and 'value' keys representing the flattened structure of the input dictionary.
        :rtype: List[dict]
        """
        if not dict_level:
            dict_level = self.result
        output = []
        for k, v in dict_level.items():
            if k == "comment":
                continue
            match v:
                case dict():
                    value = self.result_as_list(dict_level=v)
                case _:
                    value = v
            output.append(dict(name=k, value=value))
        return output

    def to_sql(self) -> Tuple[Any, None]:
        """
        Convert the result to a SQL model instance.

        :return: A tuple containing the SQL model instance and None (for compatibility with the base class).
        :rtype: tuple[Results, None]
        """
        from backend.db.models import Results
        lookup = dict(resultstype=self.resultstype, result=self.result)
        if self.id is not None:
            lookup = dict(id=self.id)          # PK lookup is exact and cheap
        sql, _ = Results.query_or_create(**lookup)
        try:
            check = sql.image
        except FileNotFoundError:
            check = False
        if not check and self.image:
            sql.image = self.image
        if not sql.date_analyzed:
            sql.date_analyzed = self.date_analyzed
        sql.procedure = self.procedure
        if self.sample is not None:
            sql.is_sample = True
            sql.sampleprocedureassociation = self.sample
            if sql.sampleprocedureassociation is None:
                logger.warning(f"Sample {self.sample} has no sampleprocedureassociation for procedure {self.procedure}")
        return sql, None

def _qubit_export_info(result: PydResults) -> None:
    """
    Qubit results have no info block on their sheet (was QubitInfoWriter).
    (Keep this function around so the type's export_info is None, not the default result dict.)

    :param result: The PydResults object representing the Qubit result.
    :type result: PydResults
    """
    return None

def _diomni_pcr_export_tables(results: List[PydResults], exclude=None, order=None) -> List[tuple[str | None, DataFrame]]:
    """
    One table per sheet of the Diomni workbook (the keys of each result), captioned with the sheet's name: a row per
    sample and target. Port of DiomniPCRSampleWriter.create_results_dataframes.

    :param result: The PydResults object representing the Qubit result.
    :type result: PydResults
    :param exclude: List of column names to exclude from the output DataFrames.
    :type exclude: List[str] | None
    :param order: List of column names to prioritize in the output DataFrames, in the specified order.
    :type order: List[str] | None
    :return: A list of tuples, each containing a caption (sheet name) and a DataFrame representing the sample-level results tables for Diomni PCR.
    :rtype: List[tuple[str | None, DataFrame]]
    """
    # NOTE: Sheets in the order the results have them (the writer used a set, so their order changed between runs).
    sheets = list(dict.fromkeys(key for result in results if isinstance(result.result, dict) for key in result.result))
    tables = []
    for sheet in sheets:
        rows = []
        for result in results:
            targets = result.result.get(sheet, {}) if isinstance(result.result, dict) else {}
            if not isinstance(targets, dict):
                continue
            for target, data in targets.items():
                rows.append({"Sample ID": result.export_sample_id, "Target": target,
                                **(data if isinstance(data, dict) else {"value": data})})
        if rows:
            df = PydResults.arrange_columns(DataFrame(rows), exclude=exclude, order=order)
            tables.append((sheet, PydResults.format_dataframe(df)))
    return tables
    
    
PydResults.register_export("Qubit", info=_qubit_export_info)

def _diomni_pcr_export_columns(results: List[PydResults]) -> List[str]:
    """
    Every column the Diomni tables can have (one list for all its sheets): Sample ID, Target, then the targets' keys.

    :param results: List of PydResults objects for a sample's results of one type.
    :type results: List[PydResults]
    :return: A list of strings representing the raw column names for the Diomni PCR sample-level results tables.
    :rtype: List[str]
    """
    keys = dict.fromkeys(["Sample ID", "Target"])
    for result in results:
        for targets in (result.result.values() if isinstance(result.result, dict) else []):
            for data in (targets.values() if isinstance(targets, dict) else []):
                keys.update(dict.fromkeys(data if isinstance(data, dict) else ["value"]))
    return list(keys)

def _diomni_pcr_tooltip(results: List[PydResults], fields: List[str]) -> List[str]:
    """
    A sample's Diomni lines: one per target, "N1: ct 33.95, call Detected", with the sheet's name after the target
    for every sheet but the first, e.g. "N1 (Melt Curve): tm 78.4".

    :param results: List of PydResults objects for a sample's results of one type.
    :type results: List[PydResults]
    :param fields: List of field names to include in the tooltip lines.
    :type fields: List[str]
    :return: A list of strings representing the tooltip lines for the sample's Diomni PCR results.
    :rtype: List[str]
    """
    lines = []
    for result in results:
        sheets = list(result.result) if isinstance(result.result, dict) else []
        for position, sheet in enumerate(sheets):
            targets = result.result.get(sheet)
            if not isinstance(targets, dict):
                continue
            for target, data in targets.items():
                data = data if isinstance(data, dict) else {"value": data}
                parts = [f"{field} {result.handle_results(data[field])}" for field in fields if field in data]
                if parts:
                    label = target if position == 0 else f"{target} ({sheet})"
                    lines.append(f"{label}: {', '.join(parts)}")
    return lines
    
    
PydResults.register_export("Diomni PCR", tables=_diomni_pcr_export_tables, columns=_diomni_pcr_export_columns,
                               tooltip=_diomni_pcr_tooltip)
                          

class PydReagentLot(PydConcrete):

    lot: str = Field(default="NA", description="Lot number of this reagent.")
    lims_id: str = Field(default="0000000", description="Lot number contained in a barcode.")
    reagent: Annotated[str | PydReagent | None, RelationshipField(uselist=False)] = Field(default=None, description="Type of reagent this lot is.")
    reagentrole: str | None = Field(default=None, repr=False)
    expiry: datetime = Field(default = None, description="Expiry date of this reagent lot.", validate_default=True)
    missing: bool = Field(default=True, repr=False)
    active: bool = Field(default=True, description="Is this lot currently in use?", repr=False)

    _validate_bool = field_validator("missing", "active", mode="before")(booleanize)

    def __repr__(self) -> str:
        return f"<PydReagentLot({self.constructed_name})>"
    
    @property
    def constructed_name(self) -> str:
        """
        Creates a constructed name for the reagent lot by combining the reagent name and lot number. If the reagent is a PydReagent object, its name is used; otherwise, the reagent string or "Unassigned Reagent" is used. If the lot number is not provided, "Unassigned Lot" is used.

        :return: A string representing the constructed name of the reagent lot.
        :rtype: str
        """
        match self.reagent:
            case PydReagent():
                reagent = self.reagent.name
            case _:
                reagent = self.reagent or "Unassigned Reagent"
        lot = self.lot or "Unassigned Lot"
        return f"{reagent} - {lot}"

    # TODO: Move to shared along with PydTipsLot
    @field_validator("expiry", mode="before")
    @classmethod
    def enforce_expiry(cls, value):
        return parse_expiry(value)

    @computed_field
    @property
    def name(self) -> str:
        """
        Constructs a name for the reagent lot by combining the reagent name and lot number. If the reagent is a PydReagent object, its name is used; otherwise, the reagent string is used. If the lot number is not provided, "Unknown Lot" is used.

        :return: A string representing the constructed name of the reagent lot.
        :rtype: str
        """
        match self.reagent:
            case PydReagent():
                reagent = self.reagent.name
            case _:
                reagent = self.reagent
        try:
            return f"{reagent} - {self.lot}"
        except AttributeError:
            return f"{reagent} - Unknown Lot"

    def to_sql(self, update: bool = True) -> Tuple[Any, None]:
        """
        Converts the PydReagentLot instance to a SQL model instance. If the update flag is set to True, the active status of the SQL instance is updated to match the active status of the PydReagentLot instance.

        :param update: A boolean flag indicating whether to update the active status of the SQL instance. Defaults to True.
        :type update: bool
        :return: The SQL model instance corresponding to the PydReagentLot instance.
        :rtype: Tuple[ReagentLot, None]
        """
        output = super().to_sql(update)
        logger.debug(f"Initial SQL.active = {output.active}, PYD.active = {int(self.active)} for {self.constructed_name}")
        if update:
            logger.debug(f"Setting {type(output)}.active = {self.active} for {self.constructed_name}.")
            output.active = self.active
        assert output.active == int(self.active), f"SQL.active = {output.active}, PYD.active = {int(self.active)}"
        return output


class PydDiscount(PydConcrete):

    description: str = Field(default="NA", description="Brief description of this discount.")
    proceduretype: Annotated[str | None, RelationshipField(uselist=False)] = Field(default="NA", description="ProcedureType this discount applies to.", repr=False)
    clientlab: Annotated[str | None, RelationshipField(uselist=False)] = Field(default="NA", description="ClientLab this discount applies to.", repr=False)
    amount: float = Field(default=0.0, description="Amount (dollars) of discount to apply.")


class PydSample(PydConcrete):

    # NOTE: Set while building the procedure form / plate map; derived, so never stored (see PydBaseClass.stored_extras).
    transient_extras: ClassVar[frozenset] = frozenset({"tooltip", "control_type", "run", "submission_rank"})

    model_config = ConfigDict(
        json_schema_extra = {"excluded": ['excluded', 'id', 'misc_info', 'rank', 'enabled', 'results', 'comment',
                                          'sampleclientsubmissionassociation', 'sampleprocedureassociation']},
    )

    sample_id: str
    rank: int | List[int] | None = Field(default=0, validate_default=True)
    enabled: bool = Field(default=True, repr=False)
    row: int = Field(default=0)
    column: int = Field(default=0)
    results: List[PydResults] | PydResults = Field(default_factory=list, repr=False)
    is_control: int = Field(default=0)

    @field_validator("sample_id", mode="before")
    @classmethod
    def int_to_str(cls, value):
        return str(value)

    @model_validator(mode="before")
    @classmethod
    def pre_populate_control_status(cls, data: Any) -> Any:
        # If input data isn't a dictionary (e.g. object instantiation edge cases), pass through
        if not isinstance(data, dict):
            return data
        # Extract and convert sample_id to string early, mirroring 'int_to_str' behavior
        raw_sample_id = data.get("sample_id", "")
        sample_id_str = str(raw_sample_id) if raw_sample_id is not None else ""
        # Compute the intended status based on the sample_id template
        inferred_status = cls.get_self_control_status(sample_id_str, to_str=False)
        # Safely unwrap current explicit 'is_control' value if provided
        value = data.get("is_control", 0)
        if hasattr(value, 'value'): 
            value = value.value
        elif isinstance(value, dict):
            value = value.get('value', 0)
        # Apply fallback interpolation logic directly to the raw payload
        match value:
            case int():
                if value == 0 and inferred_status != 0:
                    validated_int = inferred_status
                else:
                    validated_int = value
            case str():
                try:
                    validated_int = int(value)
                    if validated_int == 0 and inferred_status != 0:
                        validated_int = inferred_status
                except ValueError:
                    validated_int = inferred_status
            case _:
                validated_int = inferred_status
        # Enforce range limits [-1, 0, 1]
        if validated_int >= 1:
            data["is_control"] = 1
        elif validated_int <= -1:
            data["is_control"] = -1
        else:
            data["is_control"] = 0
        return data

    @classmethod
    def get_self_control_status(cls, sample_id: str, to_str: bool = False) -> Union[int, str]:
        """
        Determines the control status of a sample based on its sample_id. If the sample_id starts with "en", "neg", "negative", or "nc", it is considered a negative control (-1). If it starts with "pos", "positive", or "pc", it is considered a positive control (1). Otherwise, it is considered neither (0).

        :param sample_id: The sample ID to evaluate.
        :type sample_id: str
        :param to_str: If True, returns the control status as a string; otherwise, returns it as an integer.
        :type to_str: bool
        :return: The control status of the sample as an integer (-1, 0, 1) or string ("-1", "0", "1").
        :rtype: Union[int, str]
        """
        if not sample_id or not isinstance(sample_id, str):
            return "0" if to_str else 0
        clean_id = sample_id.strip().lower()
        if clean_id.startswith(("en", "neg", "negative", "nc")):
            return "-1" if to_str else -1
        if clean_id.startswith(("pos", "positive", "pc")):
            return "1" if to_str else 1
        return "0" if to_str else 0

    @field_validator("sample_id")
    @classmethod
    def strip_sub_id(cls, value):
        match value:
            case dict():
                value['value'] = value['value'].strip().upper()
            case str():
                value = value.strip().upper()
            case _:
                pass
        return value

    @field_validator("row", mode="before")
    @classmethod
    def row_str_to_int(cls, value):
        if value in [None, ""]:
            value = 0
        if isinstance(value, str):
            try:
                value, _ = convert_well_to_row_column(value)
            except KeyError:
                try:
                    value = int(value)
                except ValueError:
                    value = 0
        return value

    @field_validator("column", mode="before")
    @classmethod
    def column_str_to_int(cls, value):
        if value in [None, ""]:
            value = 0
        if isinstance(value, str):
            try:
                value = int(value)
            except ValueError:
                value = 0
        return value

    @computed_field
    @property
    def name(self) -> str:
        """
        Gets the name of the sample, which is derived from the sample_id. If the sample_id is not provided, it returns an empty string.

        :return: The name of the sample.
        :rtype: str
        """
        return self.sample_id

    @computed_field
    @property
    def sample_type(self) -> str:
        """
        Determines the control status of the sample based on its sample_id and returns it as a string. The control status can be one of three values: "-1" for negative controls, "0" for neither, and "1" for positive controls.
        
        :return: The control status of the sample as a string.
        :rtype: str
        """
        return self.translate_control(self.is_control, to_str=True)
    
    @property
    def improved_dict(self) -> dict:
        """
        Creates an improved dictionary representation of the PydSample instance, including the sample's name and control status. The control status is translated to a string representation using the translate_control method.

        :return: A dictionary containing the sample's name and control status.
        :rtype: dict
        """
        output = super().improved_dict
        output['name'] = self.name
        output['is_control'] = self.translate_control(self.is_control)
        return output

    def to_sql(self, update: bool=True) -> Tuple[Any, None]:
        """
        Converts the PydSample instance to a SQL model instance. If the update flag is set to True, it attempts to resolve an existing SQL Sample by sample_id. If an existing Sample is found, it updates its control status and returns it. If no existing Sample is found, it ensures that the blank sql_instance has the sample_id set and returns it.

        :param update: A boolean flag indicating whether to update the SQL instance or not. Defaults to True.
        :type update: bool
        :return: A tuple containing the SQL model instance and None (for compatibility with the base class).
        :rtype: Tuple[Sample, None]
        """
        # Ensure we return a SQL Sample instance that has a valid sample_id
        # When update=False callers expect a resolved SQL instance but we
        # shouldn't blindly return a blank sql_instance (which has no
        # sample_id set). Try to resolve an existing Sample by sample_id
        # first. If none exists, populate the sql_instance.sample_id so
        # that downstream association objects don't try to insert NULL.
        if not self.is_sample_id_valid(self.sample_id):
            # Only set the SQL sample_id when the pydantic sample_id is valid.
            # Blank/NA/placeholder IDs (e.g. "", "NA", "None") are not valid
            # and would violate the UNIQUE constraint if multiple blank sample
            # rows are created. Use the helper validator to decide.
            logger.warning(f"Sample id {self.sample_id} is not valid. Skipping")
            return None, None
        self.sql_instance = super().to_sql(update=update)
        if not update:
            # Try to use an existing SQL Sample if present in DB
            try:
                from backend.db.models import Sample
                existing = Sample.query(sample_id=self.sample_id, limit=1) if self.sample_id else None
            except Exception:
                existing = None
            if existing:
                try:
                    existing.is_control = self.is_control
                except Exception:
                    logger.exception(f"Failed to set is_control={self.is_control} on existing {existing}")
                return existing, None
            # If no existing object, ensure the blank sql_instance has sample_id set
            try:
                # set control flag on the transient sql_instance so callers that
                # immediately attach it will see the correct value
                self.sql_instance.is_control = self.is_control
            except Exception:
                logger.exception(f"Failed to set is_control={self.is_control} on transient {self.sql_instance}")
            return self.sql_instance, None
        self.sql_instance.clientsubmission = getattr(self, "clientsubmission", [])
        self.sql_instance.run = getattr(self, "run", [])
        self.sql_instance.procedure = getattr(self, "procedure", [])
        self.sql_instance.rank = self.rank
        # Ensure SQL model receives control flag. Sample SQL model exposes
        # `is_control` as a hybrid_property backed by `_is_control`; the
        # base-class to_sql skips hybrid properties, so set it explicitly.
        try:
            self.sql_instance.is_control = self.is_control
        except Exception:
            # Be defensive: if assignment fails, log and continue without
            # crashing the import flow.
            logger.exception(f"Failed to set is_control={self.is_control} on {self.sql_instance}")
        return self.sql_instance, None

    @staticmethod
    def is_sample_id_valid(sample) -> bool:
        """
        Determines if the provided sample ID is valid. A valid sample ID is one that does not start with "blank" (case-insensitive) and is not in the list of invalid identifiers such as "", "na", "none", or "void".

        :param sample: The sample ID to validate. It can be of type PydSample, dict, str, PydProcedureSampleAssociation, or PydClientSubmissionSampleAssociation.
        :type sample: PydSample | dict | str | PydProcedureSampleAssociation | PydClientSubmissionSampleAssociation
        :return: True if the sample ID is valid, False otherwise.
        :rtype: bool
        """
        match sample:
            case PydSample():
                sample = sample.sample_id
            case dict():
                sample = sample.get('sample_id', '')
            case str():
                sample = sample
            case PydProcedureSampleAssociation() | PydClientSubmissionSampleAssociation():
                if hasattr(sample, "sample_id"):
                    sample = sample.sample_id
                else:
                    if isinstance(sample.sample, str):
                        sample = sample.sample
                    else:
                        sample = sample.sample.sample_id
            case _:
                logger.warning(f"{type(sample)} is not a valid type")
                return False
        if isinstance(sample, PydSample):
            sample = sample.sample_id
        if sample.strip().lower().startswith("blank"):
            return False
        if sample.strip().lower() in ["", "na", "none", "void"]:
            return False
        return True

    @classmethod
    def translate_control(cls, value: int, to_str:bool = False) -> Union[int, str]:
        """
        Converts the control status value to an integer or string representation. 
        If the value is -1, it represents a negative control; if it is 1, 
        it represents a positive control; otherwise, it represents neither.

        :param value: The control status value to translate. It can be an integer (-1, 0, 1) or a string representation of the control status.
        :type value: int
        :param to_str: If True, returns the control status as a string; otherwise, returns it as an integer.
        :type to_str: bool
        :return: The translated control status as an integer (-1, 0, 1) or string ("Negative", "Sample", "Positive").
        :rtype: Union[int, str]
        """
        return cls._sql_class.translate_control(value, to_str=to_str)

    @property
    def abbreviation_name(self, obj=None):
        """
        Returns a string abbreviation for this object, if applicable.

        :param obj: An optional object to get the abbreviation name for. If not provided, the method will use the current instance.
        :type obj: Any
        :return: A string representing the abbreviation name of the object, or None if not applicable
        :rtype: str | None
        """
        if issubclass(type(obj), PydConcrete):
            obj = obj._sql_instance
        try:
            return self._sql_instance.abbreviation_name(obj)
        except AttributeError:
            logger.error(f"Object {self} has no abbreviation_name property.")
            return None

    def _body_html(self, is_child: bool = False, *args, **kwargs) -> h.Element:
        """
        Generic details page for types without their own htpy _body_html yet: a heading and the object's fields.
        NOTE: Always a <body> (or a <div> for a child), so DetailsApi can put its toolbar in and the page isn't blank.

        :param is_child: A boolean flag indicating whether the HTML should be rendered as a child element (div) or as a body element. Defaults to False.
        :type is_child: bool
        :return: An HTML element representing the details page for the object, including a heading and the object's fields.
        :rtype: h.Element
        """
        from tools import handle_results, handle_keys
        from webui.components import _tab
        dict_ = self.info_dict()
        # excluded = list(dict_.get("excluded") or []) + ["excluded"]
        element = h.div if is_child else h.body
        kind = self.__class__.__name__.replace("Pyd", "")
        return element[
            h.h2[h.u[f"{self.handle_keys(kind)} Details for {Markup(self.handle_results(dict_.get('name')))}"]],
            h.p[([_tab(4), h.b[f"{handle_keys(key)}:  "], Markup(self.handle_results(value) or ""), h.br]
                for key, value in dict_.items())],
            h.div(class_="info_results")[
                            h.button(type="button")[h.h3[h.u["Results:"]]],
                            (
                                (   
                                    h.u[h.h4[f"{result.name}:"]],
                                    h.div(class_="info_result_container", style="border: 1px double black;")[
                                        h.br,
                                        (h.p[_tab(4), h.b[f"{self.handle_keys(k)}:"], " ", Markup(self.handle_results(v))] for k, v in result.result.items())
                                    ],
                                    h.br,
                                ) for result in getattr(self, "results", [])
                            )    
                        ] if getattr(self, "results") else ""
        ]

    def info_exclude(self, *args, **kwargs) -> List[str]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.sql_instance.info_exclude()

    def info_order(self, *args, **kwargs) -> List[str]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.sql_instance.info_order()


class PydEquipment(PydConcrete):

    asset_number: str = Field(default="NA", description="Asset number of this equipment.")
    name: str = Field(default="NA", description="Name of this equipment.")
    nickname: str = Field(default="NA", description="Nickname of this equipment.", validate_default=True)
    manufacturer: str | None = Field(default="NA", description="Company that makes this equipment")
    ref: str = Field(default="NA", description="Manufacturer's reference number")
    serial_number: str = Field(default="NA", description="Manufacturer's serial number")
    procedure: Annotated[List[str], RelationshipField(uselist=True)] = Field(default_factory=list, repr=False)
    equipmentrole: Annotated[List[str | dict], RelationshipField(uselist=True)] = Field(default_factory=list, description="Roles this equipment can fill.", repr=False)
    calibration_date: datetime = Field(default = datetime.combine(date=datetime(year=2000, month=1, day=1), time=datetime.min.time()), 
                                       description="Date of last calibration.", validate_default=True, repr=False)
    
    _validate_na = field_validator("manufacturer", "ref")(coerce_none_to_na)

    @field_validator('nickname')
    @classmethod
    def set_nickname_to_name(cls, value, values):
        if not value or value == "NA":
            value = values.data['name']
        return value

    
class PydContact(PydConcrete):

    name: str = Field(default="NA", description="Name of this contact.")
    tel: str = Field(default="000-000-0000", description="Phone number of this contact.")
    email: str = Field(default="NA", description="Email address of this contact.")
    clientlab: Annotated[List[str], RelationshipField(uselist=True)] = Field(default_factory=list)

    @field_validator("tel")
    @classmethod
    def enforce_phone_number(cls, value):
        area_regex = rcompile(r"^\(?(\d{3})\)?(-| )?")
        if len(value) > 8:
            match = area_regex.match(value)
            value = area_regex.sub(f"({match.group(1).strip()}) ", value)
        return value


class PydClientLab(PydConcrete):

    name: str = Field(default="NA", description="Name of this Client Lab.")
    cost_centre: str = Field(default="NA", description="Default cost centre for this Client Lab.", repr=False)
    contact: Annotated[List[str], RelationshipField(uselist=True)] = Field(default_factory=list, description="Contacts for this Client Lab.", repr=False)

    
class PydProcessVersion(PydConcrete, extra="allow", arbitrary_types_allowed=True):
    
    version: float = Field(default=1.0, description="Version number of this process.")
    date_verified: datetime = Field(default_factory=datetime.now, description="Date this version was verified.", validate_default=True)
    project: str = Field(default="NA", description="Project this process version is for.")
    active: bool = Field(default=True, description="Is this the active version?")
    process: Annotated[str, RelationshipField(uselist=False)] = Field(default="NA", description="Process this is a version of.")

    @field_validator("date_verified", mode="before")
    @classmethod
    def parse_date_verified(cls, value):
        return parse_optional_datetime(value)
    
    _validate_na = field_validator("active", mode="before")(booleanize)

    @property
    def name(self) -> str:
        """
        Creates a name for the process version by combining the process name and version number. If the process is not provided, it defaults to "Unassigned". The version number is converted to a string and prefixed with "v".

        :return: A string representing the name of the process version.
        :rtype: str
        """
        process = self.process or "Unassigned"
        return f"{process} - v{str(self.version)}"

    @property
    def improved_dict(self) -> dict:
        """
        Converts the PydProcessVersion instance to an improved dictionary representation, excluding certain fields that are not relevant for display or export.

        :return: A dictionary representation of the PydProcessVersion instance, excluding specified fields.
        :rtype: dict
        """
        return {k: v for k, v in super().improved_dict.items() if k not in ["procedure", "procedureequipmentassociation"]}
    
    def to_sql(self, update: bool = True) -> Tuple[Any, None]:
        """
        Converts the PydProcessVersion instance to a SQL model instance. If the update flag is set to True, the active status of the SQL instance is updated to match the active status of the PydProcessVersion instance.

        :param update: A boolean flag indicating whether to update the active status of the SQL instance. Defaults to True.
        :type update: bool
        :return: The SQL model instance corresponding to the PydProcessVersion instance.
        :rtype: Tuple[ProcessVersion, None]
        """
        output = super().to_sql(update)
        if update:
            output.active = self.active
        assert output.active == int(self.active), f"SQL.active = {output.active}, PYD.active = {int(self.active)}"
        return output


class PydProcedure(PydConcrete, arbitrary_types_allowed=True):
    
    proceduretype: Annotated[str | PydProcedureType | None, RelationshipField(uselist=False)] = Field(default=None)
    run: Annotated[str | PydRun | None, RelationshipField(uselist=False)] = Field(default=None)
    technician: SourcedField[str] = Field(default_factory=lambda: SourcedField(value=None, missing=True), repr=False)
    repeat: bool = Field(default=False, repr=False)
    repeat_of: Annotated[str | PydProcedure | None, RelationshipField(uselist=False)] = Field(default=None, repr=False)
    platemap: str | None = Field(default=None, repr=False)
    reagentlot: Annotated[List[str | PydProcedureReagentLotAssociation], RelationshipField(uselist=True)] = Field(default_factory=list, repr=False)
    sample: Annotated[List[str | PydSample | PydProcedureSampleAssociation], RelationshipField(uselist=True)] = Field(default_factory=list, repr=False)
    equipment: Annotated[List[str | PydProcedureEquipmentAssociation], RelationshipField(uselist=True)] = Field(default_factory=list, repr=False)
    results: Annotated[List[dict | PydResults], RelationshipField(uselist=True)] = Field(default_factory=list, repr=False)
    started_date: datetime = Field(default_factory=datetime.now, repr=False)
    completed_date: datetime | None = Field(default_factory=datetime.now, repr=False)
    comment: list | None = Field(default_factory=list, repr=False, validate_default=True)

    model_config = ConfigDict(
        json_schema_extra = {"excluded": ['control', 'equipment', 'excluded', 'id', 'misc_info', 'plate_map', 'possible_kits', 'comment',
               'procedureequipmentassociation', 'procedurereagentassociation', 'proceduresampleassociation', 'proceduretipsassociation', 'reagent',
               'reagentrole', 'results', 'sample', 'tips', 'reagentlot', 'platemap', "procedurereagentlotassociation", "result", "sample_results", "info_results",
               "active_reagentroles", "active_equipmentroles", "used_tips", "column_count", "row_count", "creation"]},
    )

    @field_validator("technician", mode="before")
    @classmethod
    def convert_to_dict(cls, value):
        if not value:
            value = dict(value="NA", missing=True)
        if isinstance(value, str):
            value = dict(value=value, missing=False)
        return value

    @field_validator("proceduretype", mode="before")
    @classmethod
    def lookup_proceduretype(cls, value):
        from backend.db.models import ProcedureType
        match value:
            case dict():
                q = value.get("name", None) or value.get("value", None)
                value = ProcedureType.query(name=q).to_pydantic()
            case str():
                value = ProcedureType.query(name=value).to_pydantic()
            case ProcedureType():
                value = value.to_pydantic()
            case PydProcedureType():
                value = value
            case _:
                pass
        return value

    @field_validator("run", mode="before")
    @classmethod
    def lookup_run(cls, value):
        if isinstance(value, dict):
            value = value.get("value", None) or value.get("name", None)
        # When converting a Run -> PydRun the procedure dicts include the run
        # as a simple name string. Converting that string back into a full
        # PydRun here would cause a recursive conversion: Run.to_pydantic ->
        # PydProcedure -> lookup_run -> Run.to_pydantic -> ... leading to
        # infinite recursion. Instead, keep the run as the simple string name
        # (or the found SQL Run) and let higher-level code handle converting
        # to a PydRun only when it's safe to do so.
        # If a Run SQL instance was supplied directly, leave it as-is (don't
        # convert to pydantic here).
        return value

    _validate_na = field_validator("repeat", mode="before")(booleanize)

    @field_validator("repeat_of")
    @classmethod
    def drop_empty_string(cls, value):
        if value == "":
            value = None
        return value
    
    @field_validator("equipment", mode="before")
    @classmethod
    def validate_equipment(cls, value):
        output = []
        for item in value:
            match item:
                case dict():
                    # output.append(item['name'])
                    output.append(PydProcedureEquipmentAssociation(**item))
                case str() | PydProcedureEquipmentAssociation():
                    output.append(item)
                case _:
                    continue
        return output

    @property
    def name(self) -> SourcedField:
        """
        Constructs a name for the procedure by combining the run identifier, procedure type name, and started date. 
        If any of these components are missing, it uses default values to indicate that they are unassigned.

        :return: A SourcedField containing the constructed name of the procedure.
        :rtype: SourcedField
        """
        pt_name = getattr(self.proceduretype, "name", str(self.proceduretype)) if self.proceduretype else "Unassigned ProcedureType"
        if isinstance(pt_name, dict):
            pt_name = pt_name.get("value", "Unassigned ProcedureType")
        elif isinstance(pt_name, SourcedField):
            pt_name = pt_name.get("value", "Unassigned ProcedureType")
        # 2. Resolve Run
        run_id = getattr(self.run, "name", "Unassigned Run") if self.run else "Unassigned Run"
        if isinstance(run_id, dict):
            run_id = run_id.get("value", "Unassigned Run")
        elif isinstance(run_id, SourcedField):
            run_id = run_id.get("value", "Unassigned Run")
        # Update the instance directly
        try:
            started_date = self.started_date.replace(tzinfo=None).isoformat(timespec="minutes")
        except AttributeError:
            started_date = "NA"
        name = f'{run_id} - {pt_name} - {started_date}'
        return SourcedField(value=name, missing=True)
        
    @field_validator("started_date", mode="before")
    @classmethod
    def create_started_date(cls, value):
        return parse_optional_datetime(value)
    
    @field_validator("completed_date", mode="before")
    @classmethod
    def create_completed_date(cls, value):
        return parse_optional_datetime(value)

    @field_validator("sample", mode="before")
    @classmethod
    def convert_association(cls, value):
        output = None
        if isinstance(value, list):
            output = []
            for sample in value:
                match sample:
                    case PydProcedureSampleAssociation() | PydSample() | str():
                        output.append(sample)
                    case dict():
                        output.append(PydSample(**sample))
                    case _:
                        logger.error(f"Unmatched type {type(sample)} for sample")
                        continue
        return output

    @property
    def rows_columns_count(self) -> Tuple[int, int]:
        """
        Gets the number of rows and columns for the procedure's plate based on its associated ProcedureType. If the ProcedureType is not available, it logs an exception and returns (0, 0).

        :return: A tuple containing the number of rows and columns for the procedure's plate.
        :rtype: Tuple[int, int]
        """
        from backend.db.models import ProcedureType
        try:
            proc: ProcedureType = self.sql_instance.proceduretype
        except AttributeError as e:
            logger.exception(f"Can't get rows, columns due to {e}")
            return 0, 0
        return proc.plate_rows, proc.plate_columns

    @property
    def max_sample_rank(self) -> int:
        """
        Gets the maximum sample rank for the procedure based on its associated ProcedureType and samples. 
        If the ProcedureType is not available, it logs an exception and returns the maximum rank from 
        the samples or the length of the sample list.

        :return: The maximum sample rank for the procedure.
        :rtype: int
        """
        rows, columns = self.rows_columns_count
        output = rows * columns
        if output > 0:
            return output
        else:
            try:
                return max([item.procedure_rank for item in self.sample])
            except TypeError:
                return len(self.sample)

    def pick_sample_association(self, sample_id: str):
        """
        Gets a sample association from the procedure's sample list based on the provided sample_id. 
        If a matching sample association is found, it is returned; otherwise, 
        a StopIteration exception is raised.

        :param sample_id: The sample ID to search for in the procedure's sample list.
        :type sample_id: str
        :return: The matching sample association.
        :rtype: PydProcedureSampleAssociation
        :raises StopIteration: If no matching sample association is found for the provided sample_id.
        """
        for assoc in self.sample:
            match assoc.sample:
                case PydSample():
                    if assoc.sample.sample_id == sample_id:
                        return assoc
                    else:
                        continue
                case str():
                    if assoc.sample == sample_id:
                        return assoc
                    else:
                        continue
                case _:
                    continue
        raise StopIteration(f"Could not find {sample_id} in {self.name} samples")

    @property
    def ranked_plate(self) -> Dict[int, Tuple[int, int]]:
        """
        Gets the ranks of the wells in the parent proceduretype as a
        {rank: (row, column)} dictionary.

        :returns: self.proceduretype.make_ranked_plate()
        :rtype: Dict[int, Tuple[int, int]]:
        """
        return self.proceduretype.make_ranked_plate()

    def get_rank(self, index: int) -> Tuple[int, int]:
        """
        Gets the row, column of an rank in the ranked plate.

        :returns: self.ranked_plate.get(index, (0, 0))
        :rtype: Tuple[int, int] 
        """
        return self.ranked_plate.get(index, (0, 0))

    def update_samples(self, sample_list: List[dict]):
        """
        Rearranges sample order.

        :param sample_list: Input order of samples.
        :type sample_list: List[dict]
        """
        # Coming into this method, samples are dicts and 'is_control' is intact.
        # Build a new ordered list of samples matching the sample_list order.
        new_samples: List[PydProcedureSampleAssociation] = []
        for iii, sample_dict in enumerate(sample_list, start=1):
            sample_id = sample_dict.get('sample_id', '')
            if isinstance(sample_id, str) and sample_id.startswith("blank_"):
                sample_id = ""
            row = sample_dict.get("row", self.get_rank(sample_dict["index"])[0])
            column = sample_dict.get("column", self.get_rank(sample_dict["index"])[1])
            try:
                sample = self.pick_sample_association(sample_id=sample_id)
            except StopIteration:
                sample = PydProcedureSampleAssociation(sample=PydSample(sample_id=sample_id), procedure=self)
            # Do NOT change the sample_id (we want to preserve the existing sample's identity).
            # Update position/rank/control/classification metadata.
            sample.row = row
            sample.column = column
            sample.procedure_rank = int(getattr(sample_dict, "index", iii))
            new_samples.append(sample)
        # Replace the sample list with the reordered list. Preserve any samples not present in
        # sample_list by appending them after the ordered ones (so they are not lost).
        remaining = []#[s for s in self.sample if s not in new_samples]
        self.sample = sorted(new_samples + remaining, key=lambda x: (x.column, x.row))
        
    def get_last_used(self, reagentrole: str):
        """
        Gets the last lot used for a reagent role.

        :param reagentrole: Name of the reagentrole.
        :type reagentrole: str
        :returns: Reference to the last used lot in this reagentrole.
        :rtype: ReagentLot
        """
        from backend.db.models import ProcedureTypeReagentRoleAssociation
        q = ProcedureTypeReagentRoleAssociation.query(proceduretype=self.proceduretype, reagentrole=reagentrole, limit=1)
        return q._last_used

    def update_equipment(self, equipmentrole: str, equipment: str, processversion: str, tips: str, checked: bool=True):
        """
        Updates the equipment used in this procedure.

        :param equipmentrole: Name of the role to update.
        :type equipmentrole: str
        :param equipment: Name of the equipment filling equipmentrole.
        :type equipment: str
        :param processversion: Name of the process version used in the equipmentrole.
        :type processversion: str
        :param tips: Name of the tipslot used in the equipmentrole.
        :type tips: str
        :param checked: Whether the equipmentrole is checked (i.e. active) in the ui.
        :type checked: bool
        """
        from backend.db.models import Equipment, ProcessVersion, TipsLot
        equipment_of_interest: PydProcedureEquipmentAssociation = next((item for item in self.equipment if item.equipmentrole == equipmentrole), None)
        equipment_name = equipment
        equipment = Equipment.query(name=equipment_name)
        if equipment is None:
            logger.warning(f"No equipment named {equipment_name!r} for {equipmentrole}; ignoring.")
            return
        if equipment_of_interest:
            eoi = self.equipment.pop(self.equipment.index(equipment_of_interest))
            eoi.equipment = equipment.to_pydantic()
        else:
            eoi = PydProcedureEquipmentAssociation(equipment=equipment.to_pydantic(), equipmentrole=equipmentrole, procedure=self)
        found = ProcessVersion.query(name=processversion, limit=1) if processversion else None
        if found is None:
            # NOTE: Happens when the equipment has no process versions, or before the process list has loaded.
            logger.warning(f"No process version named {processversion!r} for {equipmentrole}; leaving it unset.")
        eoi.processversion = found.to_pydantic() if found is not None else None
        out_tips = []
        for tipslot in ([tips] if isinstance(tips, str) else tips or []):
            if not tipslot:
                continue
            found_tips = TipsLot.query(name=tipslot, limit=1)
            if found_tips is None:
                logger.warning(f"No tips lot named {tipslot!r}; skipping.")
                continue
            out_tips.append(found_tips.to_pydantic())
        eoi.tipslot = out_tips
        if checked:
            self.equipment.append(eoi)
        
    def to_sql(self, update: bool = True) -> Tuple[Any, None]:
        """
        Converts this procedure to its sql object equivalent for storage.

        :param update: This is an existing procedure being altered if true. Defaults to True
        :type update: bool
        :returns: A tuple of the new SQL object and whether it is new.
        :rtype: Tuple[Procedure, None]
        """
        def normalize_dict_field(field_name, value):
            if isinstance(value, SourcedField):
                return value.value
            if not isinstance(value, dict):
                return value
            if field_name in ["technician", "started_date", "completed_date"]:
                return value.get("value")
            if field_name in ["proceduretype", "run", "repeat_of"]:
                if set(value.keys()) <= {"value", "missing"}:
                    return value["value"]
                if set(value.keys()) <= {"name", "missing"}:
                    return value["name"]
            return value
        from backend.db.models import Procedure
        # Filter invalid samples up front so the base relationship handler wires only valid ones.
        self.sample = [s for s in self.sample if PydSample.is_sample_id_valid(s)]
        if self.new and isinstance(self.sql_instance, Procedure) and self.sql_instance.id is None:
            # NOTE: A procedure being added is always a new row. The base to_sql would look it up by name
            # (run - type - start date), find any existing procedure of the same type started at the same minute and
            # save over it, or, with a new start date, create a row with no procedure type (improved_dict then fails).
            self.sql_instance.run = getattr(self.run, "sql_instance", None) or self.sql_instance.run
            self.sql_instance.proceduretype = getattr(self.proceduretype, "sql_instance", None) or self.sql_instance.proceduretype
            self.sql_instance.misc_info = self.stored_extras()
            object.__setattr__(self, "new", False)   # resolved: skip the base class's name lookup
        self.sql_instance: Procedure = super().to_sql(update=update)  # sets sample/reagentlot/equipment once
        assert self.run is not None
        if not update:
            return self.sql_instance, None
        # keep your bespoke column normalizations (technician, dates, proceduretype, run, repeat_of)
        self.sql_instance.technician      = normalize_dict_field("technician", self.technician)
        self.sql_instance.started_date    = normalize_dict_field("started_date", self.started_date)
        self.sql_instance.completed_date  = normalize_dict_field("completed_date", self.completed_date)
        self.sql_instance.proceduretype   = normalize_dict_field("proceduretype", self.proceduretype)
        self.sql_instance.run             = normalize_dict_field("run", self.run)
        self.sql_instance.repeat_of       = normalize_dict_field("repeat_of", self.repeat_of)
        if self.sql_instance.id is None:
            self.sql_instance.results = self.results
        return self.sql_instance, None
    
    def check_reagent_expiries(self, exempt: List[str] = []) -> Report:
        """
        Determines which reagents in a run are expired. Should be moved to Procedure.

        :param exempt: List of reagents that won't be checked.
        :type exempt: List[PydReagent]
        :returns: A Report instance.
        :rtype: Report
        """
        from backend.db.models import ProcedureReagentLotAssociation
        report = Report()
        expired = []
        for procedurereagentlotassociation in self.reagentlot:
            if isinstance(procedurereagentlotassociation, str):
                assoc = ProcedureReagentLotAssociation.query(reagentlot=procedurereagentlotassociation, procedure=self.name['value'], limit=1)
            else:
                assoc = procedurereagentlotassociation.sql_instance
            if assoc.reagentlot.reagent.name in exempt:
                continue
            reagentlot = assoc.reagentlot
            role_eol = reagentlot.reagent.eol_ext
            if datetime.now() > reagentlot.expiry + role_eol:
                expired.append(f"{reagentlot.lot}: {reagentlot.expiry.date()} + {role_eol.days}")
        if expired:
            output = '\n'.join(expired)
            result = Alert(status=AlertStatus.WARNING.value,
                            msg=f"The following reagents are expired:\n\n{output}"
                            )
            report.add_result(result)
        return report
    
    @property
    def improved_dict(self) -> dict:
        """
        Creates a dictionary of relevant fields for this procedure.

        :returns: Dictionary including a platemap and sorted reagentroles.
        :rtype: dict
        """
        output = super().improved_dict
        try:
            del output['results']
        except KeyError:
            pass
        if isinstance(output['proceduretype'], PydProcedureType):
            output['proceduretype'] = output['proceduretype'].name
        if isinstance(output['run'], PydRun):
            output['run'] = output['run'].name
        creation = True
        output['platemap'] = self.make_procedure_platemap(creation=creation)
        try:
            output['info_results'] = {k: [item.improved_dict.get("result", {}) for item in v] for k, v in self.info_results.items()}
        except AttributeError:
            pass
        try:
            output['reagent'] = sort_by_attr_or_key(output['reagent'], "reagentrole")
        except KeyError as e:
            pass
        return output

    def details_info_results(self, info_results: dict | None) -> dict:
        """
        The details page's Results section: {results type: [result fields]}, each with that type's info list applied
        for the details page (Procedure.results_info_exclude / _order with caller "details").
        NOTE: Was read from improved_dict['results'], which improved_dict deletes, so the section never showed.

        :param info_results: Raw results info section.
        :type info_results: dict | None
        :returns: Filtered and sorted results info sections.
        """
        sql = getattr(self, "sql_instance", None)
        output = {}
        for name, rows in (info_results or {}).items():
            exclude = sql.results_info_exclude(name, "details") if sql is not None else []
            order = sql.results_info_order(name, "details") if sql is not None else []
            output[name] = [PydResults.arrange(row, exclude=exclude, order=order) for row in rows if isinstance(row, dict)]
        return output

    def sample_tooltip_lines(self) -> Dict[str, Dict[str, List[str]]]:
        """
        Each sample's plate map tooltip lines: {sample id: {results type: [lines]}}. Only fields in a results type's
        saved sample list with details ticked are shown (Procedure.results_sample_order(type, "details")); a type with
        none shows nothing. Replaces detail_kwargs["tooltip_results_fields"].

        :returns: Nested dictionary containing constructed tooltips.
        :rtype: Dict[str, Dict[str, List[str]]]
        """
        sql = getattr(self, "sql_instance", None)
        if sql is None:
            return {}
        output = {}
        for name, results in (sql.sample_results or {}).items():
            fields = sql.results_sample_order(name, "details")
            if not fields:
                continue
            by_sample = {}
            for result in results:
                by_sample.setdefault(result.export_sample_id, []).append(result)
            for sample_id, sample_results in by_sample.items():
                lines = PydResults.tooltip_lines(sample_results, fields)
                if lines:
                    output.setdefault(sample_id, {})[name] = lines
        return output

    def make_procedure_platemap(self, creation: bool = False) -> h.Element:
        """
        Make a platemap for this procedure.

        :param creation: If True this is being used in procedure_creation, else it's used for details.
        :type creation: bool
        :return: An html string of the plate map.
        :rtype: str
        """
        from backend.excel.parsers import ClientSubmissionSampleParser as Parser
        sample_dicts = []
        tooltips = self.sample_tooltip_lines()
        for iii, sample in enumerate(self.sample):
            match sample:
                case PydProcedureSampleAssociation():
                    sample_dicts.append(sample)
                case PydSample():
                    output = PydProcedureSampleAssociation(
                        sample=sample,
                        procedure=self,
                        procedure_rank = iii,
                        row = getattr(sample, "row", 0),
                        column = getattr(sample, "column", 0),
                        is_control=getattr(sample, "is_control", Parser.check_sample_id(sample_id=sample.sample_id))
                    )
                    sample_dicts.append(output)
                case _:
                    logger.error(f"Unparsable sample: {sample}")
                    continue
            # NOTE: On the well's association (sample_dicts[-1]): a PydSample was wrapped above and got no tooltip.
            try:
                sample_dicts[-1].construct_tooltip(tooltips.get(sample_dicts[-1].sample_id, {}))
            except Exception as e:
                logger.exception(f"Error occurred while constructing tooltip for sample {sample}: {e}")
        assert all([isinstance(s, PydProcedureSampleAssociation) for s in sample_dicts])
        html = self.proceduretype.construct_plate_map(sample_dicts=sample_dicts, creation=creation, vw_modifier=1.15)
        if isinstance(html, h.VoidElement) and not creation:
            html = _render_dataframe(self.sample_table(caller="details"))
        return html

    def load_resultstype_settings(self, resultstype: str | PydResultsType | None = None, mode: ResultsMode = ResultsMode.PARSE) -> dict:
        """
        Loads settings for proceduretyperesultstypeassocation. Currently only handles parsing as details, write have been 
        moved to the exclude_order paradigm.

        :param resultstype: The association's resultstype. Defaults to None
        :type resultstype: str | PydResultsType | None
        :param mode: The mod eto get settings for. Currently only PARSE will have any effect. Defaults to ResultsMode.PARSE
        :type mode: ResultsMode
        :returns: A dictionary of kwargs to pass to downstream methods.
        :rtype: dict
        """
        resultstype = resultstype.name if isinstance(resultstype, PydResultsType) else resultstype
        if self.sql_instance:
            return self.sql_instance.load_results_settings(resultstype=resultstype, mode=mode)
        else:
            return {}

    def repeat_candidates(self) -> List[str]:
        """
        Names of the procedures this one could be a repeat of: the run's other procedures of the same type that aren't
        repeats themselves (names ending in R<digit>). Was 'previous' in reorder_proceduretype_by_procedure.

        :returns: List of procedure names this one could be a repeat of.
        :rtype: List[str]
        """
        run = getattr(self.run, "sql_instance", None)
        proceduretype = getattr(self.proceduretype, "name", self.proceduretype)
        if run is None:
            return []
        # NOTE: Excluded by id: this procedure's name changes as its fields are edited (it's built from them).
        own_id = getattr(getattr(self, "sql_instance", None), "id", None)
        repeat_regex = rcompile(r".*R\d$")
        return [item.name for item in run.procedure
                if item.proceduretype.name == proceduretype and item.id != own_id and not repeat_regex.match(item.name)]

    def info_exclude(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.sql_instance.info_exclude(caller=caller)

    def info_order(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.sql_instance.info_order(caller = caller)

    def sample_exclude(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.sql_instance.sample_exclude(caller = caller)

    def sample_order(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.sql_instance.sample_order(caller = caller)

    def reagent_exclude(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.sql_instance.reagent_exclude(caller = caller)

    def reagent_order(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.sql_instance.reagent_order(caller = caller)

    def equipment_exclude(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.sql_instance.equipment_exclude(caller = caller)

    def equipment_order(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.sql_instance.equipment_order(caller = caller)

    def export_info(self, caller: Literal["details", "writer"] = "details") -> dict:
        """
        The export's info block: info_dict plus the comments as plain lines (comment is one of the model's excluded
        fields, but the export has always listed it last).
        """
        output = self.info_dict(caller=caller)
        output['comment'] = self.comment_text(self.comment)
        return output

    def results_info_exclude(self, resultstype_name: str, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.sql_instance.resultstype_info_exclude(caller=caller).get(resultstype_name, [])

    def results_info_order(self, resultstype_name: str) -> List[str]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.sql_instance.resultstype_info_order.get(resultstype_name, [])

    def results_sample_exclude(self, resultstype_name: str, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.sql_instance.resultstype_sample_exclude(caller=caller).get(resultstype_name, [])
    
    def results_sample_order(self, resultstype_name: str, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.sql_instance.resultstype_sample_order(caller=caller).get(resultstype_name, [])

    def reagentlot_table(self, caller: Literal["details", "writer"] = "details") -> DataFrame:
        """
        Constructs a dataframe using PydProcedure._table and the exluce/order lists for this association.

        :param caller: Which output is asking for this table. Defaulst to "details.
        :type caller: Literal["details", "writer"] = "details"
        :returns: Dataframe with ordered columns not excluded.
        :rtype: DataFrame
        """
        return self._table(self.reagentlot, exclude=self.reagent_exclude(caller=caller), order=self.reagent_order(caller=caller))

    def equipment_table(self, caller: Literal["details", "writer"] = "details") -> DataFrame:
        """
        Constructs a dataframe using PydProcedure._table and the exluce/order lists for this association.

        :param caller: Which output is asking for this table. Defaulst to "details.
        :type caller: Literal["details", "writer"] = "details"
        :returns: Dataframe with ordered columns not excluded.
        :rtype: DataFrame
        """
        return self._table(self.equipment, exclude=self.equipment_exclude(caller=caller), order=self.equipment_order(caller=caller))

    def sample_table(self, caller: Literal["details", "writer"] = "details") -> DataFrame:
        """
        The procedure's samples only (the details page uses this when there's no plate map). See padded_sample_table.
        
        :param caller: Which output is asking for this table. Defaulst to "details.
        :type caller: Literal["details", "writer"] = "details"
        :returns: Dataframe with ordered columns not excluded.
        :rtype: DataFrame
        """
        return self._table(self.sample, exclude=self.sample_exclude(caller=caller), order=self.sample_order(caller=caller))

    def padded_sample_table(self, caller: Literal["details", "writer"] = "details") -> DataFrame:
        """
        One row per well of the plate (or per rank, for a procedure type without a plate), empty ones blank: the
        export's sample table.

        :param caller: Which output is asking for this table. Defaulst to "details.
        :type caller: Literal["details", "writer"] = "details"
        :returns: Dataframe with ordered columns not excluded.
        :rtype: DataFrame
        """
        return self._table(self.padded_samples, exclude=self.sample_exclude(caller=caller), order=self.sample_order(caller=caller))

    @property
    def padded_samples(self) -> List[PydProcedureSampleAssociation]:
        """
        The procedure's sample associations, with blank ones filling the empty wells (or ranks).
        Port of ProcedureSampleWriter.pad_procedure_samples_to_length.

        :returns: A list of associations including blanks.
        :rtype: List[PydProcedureSampleAssociation]
        """
        def as_association(item, rank: int) -> PydProcedureSampleAssociation:
            # NOTE: self.sample normally holds associations already; the writer wrapped them again as if they were
            #  PydSamples, which fails validation.
            if isinstance(item, PydProcedureSampleAssociation):
                return item
            return PydProcedureSampleAssociation(sample=item, procedure=self, procedure_rank=rank, row=item.row, column=item.column)
        output_samples = []
        rows = self.proceduretype.plate_rows
        columns = self.proceduretype.plate_columns
        stored = self.sql_instance.proceduresampleassociation
        if rows == 0 or columns == 0:
            for iii in range(1, self.max_sample_rank + 1):
                try:
                    sample = next(item.to_pydantic() for item in stored if item.procedure_rank == iii)
                except StopIteration:
                    try:
                        # NOTE: The writer used procedure=self.procedure here, which doesn't exist (AttributeError).
                        sample = as_association(next(item for item in self.sample
                                                        if (getattr(item, "procedure_rank", None) or getattr(item, "rank", None)) == iii), iii)
                    except StopIteration:
                        sample = PydProcedureSampleAssociation(sample="", procedure=self, procedure_rank=iii, row=0, column=0)
                output_samples.append(sample)
            return sorted(output_samples, key=lambda x: x.procedure_rank)
        iii = 1
        for ccc in range(1, columns + 1):
            for rrr in range(1, rows + 1):
                try:
                    sample = next(item.to_pydantic() for item in stored if item.column == ccc and item.row == rrr)
                except StopIteration:
                    try:
                        sample = as_association(next(item for item in self.sample if item.column == ccc and item.row == rrr), iii)
                    except StopIteration:
                        sample = PydProcedureSampleAssociation(sample="", procedure=self, procedure_rank=iii, row=rrr, column=ccc)
                output_samples.append(sample)
                iii += 1
        return sorted(output_samples, key=lambda x: (x.column, x.row))

    def _body_html(self, is_child: bool = False):
        """
        Details html body
        
        :param is_child: Whether this is to be inserted in another object's details pane. Defaults to False
        :type is_child: bool
        """
        dict_ = self.improved_dict
        
        main_body = h.fragment[
            
            h.p[([_tab(4), h.b[f"{ self.handle_keys(key) }:  "], Markup(self.handle_results(value)), h.br ] for key, value in self.info_dict(caller="details").items())],
            h.details(open=True, id=f"{dict_['name']}_comments")[
                h.summary[h.button(type="button")[h.h3[h.u["Comments:"]]]],
                (h.p[_tab(4), h.b[f"{ comment['user'] } ({ comment['time'] }):"], comment['text'] ] for comment in dict_.get('comments', []))
            ]  if dict_.get("comments") else "", h.br,
            h.details(open=True, id=f"{dict_['name']}_reagents")[
                h.summary[h.button(type="button")[h.h3[h.u["Reagents:"]]]],
                _render_dataframe(self.reagentlot_table(caller="details"))
            ] if dict_.get("reagentlot") else "", h.br,
            h.details(open=True, id=f"{dict_['name']}_equipment")[
                h.summary[h.button(type="button")[h.h3[h.u["Equipment:"]]]],
                _render_dataframe(self.equipment_table(caller="details"))
            ] if dict_.get("equipment") else "", h.br,
            h.details(open=True, class_="info_results")[
                h.summary[h.button(type="button")[h.h3[h.u["Results:"]]]],
                (
                    [
                        h.u[h.h4[f"{self.handle_keys(key)}:"]],
                        h.div(class_="info_result_container", style="border: 1px double black;")[
                            h.br,
                            (
                                [
                                    [[_tab(4), h.b[f"{handle_keys(k)}:"], " ", Markup(self.handle_results(v)), h.br] for k, v in result.items()],
                                    h.br,
                                ]
                                for result in value
                            ),
                        ],
                        h.br,
                    ]
                    for key, value in self.details_info_results(dict_.get("info_results")).items()
                ),
            ] if dict_.get("info_results") else "", h.br,
            h.details(open=True, id=f"{dict_['name']}_samples")[
                h.summary[h.button(type="button")[h.h3[h.u["Samples:"]]]],
                self.make_procedure_platemap(creation=False)
                ] if dict_.get('sample') else "", 
            h.br
        ]
        
        if is_child:
            body = h.details(open=True, id=f"{dict_['name']}_details")[
                h.summary[h.button(type="button")[h.h3[h.u[f"Procedure Details for { self.handle_results(dict_['name']) }:"]]]],
                main_body
            ]
        else:
            body = h.body[
                h.h2[h.u[f"Procedure Details for { self.handle_results(dict_['name']) }:"]],
                main_body
            ]
        return body

    def procedure_creation_form(self, edit: bool = False):
        """
        The html form for entering procedure information.

        :param edit: Whether this is an existing procedure to be altered. Defaults to False.
        :type edit: bool
        """
        from webui.components import default_head
        verb = f"Edit {self.name}" if edit else f"New {self.proceduretype.name if isinstance(self.proceduretype, PydProcedureType) else self.proceduretype}"
        title = f"{verb} for {self.handle_results(self.run.rsl_plate_number)}"
        self.proceduretype.expand_field("proceduretypereagentroleassociation")
        platemap = self.make_procedure_platemap(creation = True)
        page = h.html[
            default_head(title=title),
            h.body[
                h.h1[title], h.br, h.br,
                h.div(class_="procedure_creation_leftright")[
                    h.div(class_="left")[
                        h.form[
                            h.label(for_="technician")["Technician"], h.br,
                            h.input(type="text", class_="form_text full", id="technician", name="technician", width="100%", value=self.handle_results(self.technician)), h.br, h.br,
                            h.label(for_="repeat")["Repeat:"], h.br,
                            h.input(type="checkbox", id="repeat", name="repeat", checked=bool(self.repeat)), h.br,
                            h.select(class_="dropdown hidden_input", id="repeat_of")[
                                h.option(value="")[""],
                                (h.option(value=name, selected=name == getattr(self.repeat_of, "name", self.repeat_of))[name]
                                   for name in self.repeat_candidates())
                            ], h.br, h.br,
                            h.label(for_="started_dated")["Started Date:"], h.br,
                            h.input(type="datetime-local", id="started_date", class_="form_text", value=self.handle_results(self.started_date, keep_iso=True)), h.br,
                            h.label(for_="completed_dated")["Completed Date:"], h.br,
                            h.input(type="datetime-local", id="completed_date", class_="form_text", value=self.handle_results(self.completed_date, keep_iso=True), disabled=not edit), h.br,
                            h.h1[h.u["Reagents"]], h.br,
                            (h.div(class_="reagentrole_container", id=f"{assoc.reagentrole}_container", data_role=assoc.reagentrole)[
                                h.input(type="checkbox", class_="procedure_checkbox", id=f"{assoc.reagentrole}_check", checked=assoc.always_used), h.label(for_=assoc.reagentrole)[assoc.reagentrole],
                                h.select(class_="reagentrole dropdown", id=assoc.reagentrole, name=assoc.reagentrole, multiple=assoc.multiselect),
                                h.div(class_="new_reagent", id=f"new_{assoc.reagentrole}"), h.br
                            ] for assoc in self.proceduretype.proceduretypereagentroleassociation)
                        ]
                    ],
                    h.div(class_="right", data_plate=self.handle_results(self.run.rsl_plate_number))[
                        h.h1["Plate Map:"] if platemap else "",
                        platemap if platemap else ""
                    ]
                ],
                h.h1[h.u["Equipment"]],
                (h.div(class_="grid-container equipmentrole_container", id=f"{equipmentrole}_container", data_role=equipmentrole)[
                    h.div[
                        h.input(type="checkbox", class_="procedure_checkbox", id=f"{equipmentrole}_check", name=equipmentrole), h.label(for_=equipmentrole)[f"{equipmentrole}:"], h.br,
                        h.select(class_="equipmentrole dropdown", id=equipmentrole, name=equipmentrole)
                    ],
                    h.div[
                        h.label(for_ = f"{equipmentrole}_process")[f"Process:"], h.br,
                        h.select(class_="process dropdown", id=f"{equipmentrole}_process", name=f"{equipmentrole}_process")
                    ],
                    h.div[
                        h.label(for_ = f"{equipmentrole}_tips")[f"Tips:"], h.br,
                        h.select(class_="tips dropdown", id=f"{equipmentrole}_tips", name=f"{equipmentrole}_tips", multiple=True)
                    ], h.br
                ] for equipmentrole in self.proceduretype.equipmentrole),
                h.nav(class_="flexDiv context-menu", id="context-menu")[
                    h.h4(id="menu-header"),
                    h.ul(class_="context-menu__items no-bullets")[
                        h.li(class_="context-menu__item")[
                            h.a(href="#", class_="context-menu__link", data_action="InsertSample")[
                                h.i(class_="fa fa-eye")["Insert Sample"]
                            ]
                        ],
                        h.li(class_="context-menu__item")[
                            h.a(href="#", class_="context-menu__link", data_action="InsertEN")[
                                h.i(class_="fa fa-edit")["Insert EN"]
                            ]
                        ],
                        h.li(class_="context-menu__item")[
                            h.a(href="#", class_="context-menu__link", data_action="InsertPositive")[
                                h.i(class_="fa fa-edit")["Insert Positive"]
                            ]
                        ],
                        h.li(class_="context-menu__item")[
                            h.a(href="#", class_="context-menu__link", data_action="InsertNegative")[
                                h.i(class_="fa fa-edit")["Insert Negative Control"]
                            ]
                        ],    
                        h.li(class_="context-menu__item")[
                            h.a(href="#", class_="context-menu__link", data_action="RemoveSample")[
                                h.i(class_="fa fa-times")["Remove Sample"]
                            ]
                        ],    
                    ]
                ],
                h.script[Markup(PROCEDURE_FORM_JS)],
                h.script[Markup(PLATE_MAP_JS)],
                h.script[Markup(RICH_TOOLTIP_JS)]
            ]
        ]
        return page

    
class PydClientSubmission(PydConcrete):

    filepath: Path | None = Field(default=None)
    submissiontype: Annotated[SourcedField[str], RelationshipField(uselist=False)] = Field(default_factory=lambda: SourcedField(value=None, missing=True))
    submitted_date:    SourcedField[datetime] = Field(default_factory=lambda: SourcedField(value=datetime.now(), missing=True))
    clientlab: Annotated[SourcedField[str], RelationshipField(uselist=False)]      = Field(default_factory=lambda: SourcedField(value=None, missing=True))
    sample_count: SourcedField[int] = Field(default_factory=lambda: SourcedField(value=0, missing=True))
    submission_category: SourcedField[str] = Field(default_factory=lambda: SourcedField(value=None, missing=True))
    comment: list | None = Field(default_factory=list, repr=False, validate_default=True)
    cost_centre: SourcedField[str]      = Field(default_factory=lambda: SourcedField(value=None, missing=True))
    contact: SourcedField[str]      = Field(default_factory=lambda: SourcedField(value=None, missing=True))
    submitter_plate_id: SourcedField[str]      = Field(default_factory=lambda: SourcedField(value=None, missing=True))
    sample: Annotated[List[str | PydSample | PydClientSubmissionSampleAssociation], RelationshipField(uselist=True)] = Field(default_factory=list, repr=False)
    run: Annotated[List[str | PydRun | dict ], RelationshipField(uselist=True)] = Field(default_factory=list, repr=False)

    model_config = ConfigDict(
        json_schema_extra = {
            "excluded": ['excluded', 'filepath', 'comment', 'comments',
                         'sample', 
                         'run', 
                         'clientsubmissionsampleassociation',
                         'endrow', 
                         "abbreviation",
                         "full_batch_size", "name", "sql_instance", "new", "max_sample_rank", "file"
                         ],
            "recover": ['filepath', 'sample', 'csv', 'comment', 'equipment', 'run'],
            "key_value_order": ["submitter_plate_id",
                       "submitted_date",
                       "clientlab",
                       "contact",
                       "contact_email",
                       "cost_centre",
                       "submissiontype",
                       "sample_count",
                       "submission_category"],
            "write_sheet": "Client Info"
        }
    )
    
    validate_submissiontype = field_validator("submissiontype", mode="before")(_coerce_str_field)
    validate_submitted_date = field_validator("submitted_date", mode="before")(_coerce_datetime_field)
    validate_clientlab = field_validator("clientlab", mode="before")(_coerce_str_field)
    validate_sample_count = field_validator("sample_count", mode="before")(_coerce_int_field)
    validate_submission_category = field_validator("submission_category", mode="before")(_coerce_str_field)
    validate_cost_centre = field_validator("cost_centre", mode="before")(_coerce_str_field)
    validate_contact = field_validator("contact", mode="before")(_coerce_str_field)
    validate_submitter_plate_id = field_validator("submitter_plate_id", mode="before")(_coerce_str_field)

    @field_validator("comment", mode="before")
    @classmethod
    def enforce_list(cls, value):
        if value is None:
            return cls.model_fields['comment'].default
        if not isinstance(value, list):
            value = [value]
        return value

    @field_validator("run", mode="before")
    @classmethod
    def enforce_run_list(cls, value):
        if isinstance(value, list):
            output = []
            for item in value:
                match item:
                    case str() | PydRun() | dict():
                        output.append(item)
                    case _:
                        logger.warning(f"Unmatched type {type(item)} in run list")
            return output
        else:
            match value:
                case str():
                    if value.upper() not in ["", "NA"]:
                        return [value]
                    else:                        
                        return []
                case PydRun() | dict():
                    return [value]
                case _:
                    logger.warning(f"Unmatched type {type(value)} for run field")
                    return []
                
    @field_validator("submission_category")
    @classmethod
    def enforce_typing(cls, value, values):
        if isinstance(value, dict):
            if not value['value'] in ["Research", "Diagnostic", "Surveillance", "Validation"]:
                try:
                    value['value'] = values.data['submissiontype']['value']
                except (AttributeError, KeyError):
                    value['value'] = "NA"
        elif isinstance(value, SourcedField):
            if not value.value in ["Research", "Diagnostic", "Surveillance", "Validation"]:
                try:
                    value.value = values.data['submissiontype'].value
                except (AttributeError, KeyError):
                    value.value = "NA"
        return value

    @model_validator(mode="before")
    @classmethod
    def coerce_sourced_fields(cls, data: dict) -> dict:
        """
        Normalise all SourcedField inputs before Pydantic processes them.
 
        Runs once, replacing 7 individual field validators that each did
        a fragment of the same job: wrapping a raw scalar / string / None
        into a {value, missing} dict.
        """
        if not isinstance(data, dict):
            return data
         # Plain string fields — submissiontype, clientlab, contact, cost_centre,
        # submission_category, submitter_plate_id
        for field in ("submissiontype", "clientlab", "contact",
                      "cost_centre", "submission_category", "submitter_plate_id"):
            if field in data:
                data[field] = _coerce_str_field(data[field])
        # Datetime field — submitted_date
        if "submitted_date" in data:
            data["submitted_date"] = _coerce_datetime_field(
                data["submitted_date"],
                fallback=datetime.now()
            )
        # Integer field — sample_count
        if "sample_count" in data:
            data["sample_count"] = _coerce_int_field(data["sample_count"])
        return data
 
    # ── Step 2: business-logic validators that depend on other fields
    #   now access sibling values via  values.data["field"].value
    #   instead of  values.data["field"]["value"]
    # ────────────────────────────────────────────────────────────────────────
 
    @model_validator(mode="after")
    def _validate_submission_category(self) -> "PydClientSubmission":
        valid = {"Research", "Diagnostic", "Surveillance", "Validation"}
        if self.submission_category.value not in valid:
            fallback = self.submissiontype.value or "NA"
            # Use object.__setattr__ to bypass validate_assignment
            object.__setattr__(
                self, "submission_category",
                SourcedField(value=fallback, missing=True)
            )
        return self


    @model_validator(mode="after")
    def _generate_plate_id(self) -> "PydClientSubmission":
        if self.submitter_plate_id.value not in (None, "None", "NA"):
            object.__setattr__(
                self, "submitter_plate_id",
                SourcedField(value=self.submitter_plate_id.value.strip(), missing=False)
            )
            return self
        from backend.db.models import ClientSubmission
        submitted = self.submitted_date.value
        submitted_str = submitted.strftime("%Y-%m-%d") if submitted else datetime.now().strftime("%Y-%m-%d")
        cli_lab  = self.clientlab.value or ""
        category = self.submission_category.value or "NA"
        number   = ClientSubmission.get_lab_submissions_by_day(clientlab=cli_lab) + 1
        object.__setattr__(
            self, "submitter_plate_id",
            SourcedField(
                value=f"{cli_lab}-{category}-{submitted_str}-{number}",
                missing=True
            )
        )
        return self

    @property
    def name(self) -> str:
        """
        Constructs the name field for this object.

        :returns: self.submitter_plate_id.value
        :rtype: str 
        """
        return self.submitter_plate_id.value

    def to_sql(self, update: bool = True) -> Tuple[Any, None]:
        """
        Converts this object to its sql object equivalent for storage.

        :param update: This is an existing procedure being altered if true. Defaults to True
        :type update: bool
        :returns: A tuple of the new SQL object and whether it is new.
        :rtype: Tuple[ClientSubmission, bool]
        """
        from backend.db.models import ClientSubmission
        self.sql_instance: ClientSubmission = super().to_sql(update)
         # Relationship fields that expect a name-string or {name} dict
        for field_name in ("clientlab", "contact", "submissiontype"):
            sf: SourcedField = getattr(self, field_name)
            if sf.value is not None:
                setattr(self.sql_instance, field_name, {"name": sf.value})
        # Scalar fields that map directly to a column
        for field_name in ("submission_category", "cost_centre", "submitted_date"):
            sf: SourcedField = getattr(self, field_name)
            setattr(self.sql_instance, field_name, sf.value)
        # submitter_plate_id is stored as a plain string on the SQL model
        self.sql_instance.submitter_plate_id = self.submitter_plate_id.value
        self.sql_instance.run    = self.run
        return self.sql_instance, None
    
    @property
    def improved_dict(self) -> dict:
        
        """
        Creates a dictionary of relevant fields for this submission.

        :returns: Dictionary including a contact email.
        :rtype: dict
        """
        
        output = {k: v for k, v in super().improved_dict.items()}
        output['run'] = [item.to_pydantic().improved_dict for item in self.sql_instance.run]
        try:
            output['contact_email'] = output['contact']['email']
        except TypeError:
            pass
        return output

    @property
    def filename_template(self) -> str:
        """
        Gets the saved Jinja2 filename template.

        :returns: self.sql_instance.submissiontype.file_name_template
        :rtype: str 
        """
        return self.sql_instance.submissiontype.file_name_template
    
    def add_run_comments(self, run: PydRun):
        """
        Add a child run's comments to this object for output purposes.

        :param run: The child run.
        :type run: PydRun
        """
        if isinstance(run.comment, SourcedField):
            value = run.comment.value
        for comment in value:
            if isinstance(comment, tuple): comment = comment[0]
            if any([comment.get('time') == c.get('time') for c in self.comment]):
                continue
            self.comment.append(comment)

    def info_exclude(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.sql_instance.info_exclude(caller = caller)

    def info_order(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.sql_instance.info_order(caller = caller)

    def sample_exclude(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.sql_instance.sample_exclude(caller = caller)

    def sample_order(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.sql_instance.sample_order(caller = caller)

    def info_dict(self, caller: Literal["details", "writer"] = "details") -> dict:
        """
        The export's info block: info_dict plus the comments as plain lines (comment is one of the model's excluded
        fields, but the export has always listed it last).
        """
        output = super().info_dict()
        output['comment'] = self.comment_text(self.comment)
        return output

    def sample_table(self, caller: Literal["details", "writer"] = "details") -> DataFrame:
        """
        Constructs a dataframe using PydProcedure._table and the exluce/order lists for this association.

        :param caller: Which output is asking for this table. Defaulst to "details.
        :type caller: Literal["details", "writer"] = "details"
        :returns: Dataframe with ordered columns not excluded.
        :rtype: DataFrame
        """
        samples = sorted(self.get_expanded_field(fieldname="clientsubmissionsampleassociation"), key=lambda x: x.submission_rank)
        return self._table(samples, exclude=self.sample_exclude(caller = caller), order=self.sample_order(caller = caller))
   
    def export_info(self, caller: Literal["details", "writer"] = "details") -> dict:
        """
        The export's info block: info_dict plus the comments as plain lines (comment is one of the model's excluded
        fields, but the export has always listed it last).

        :param caller: Which output is asking for this table. Defaulst to "details.
        :type caller: Literal["details", "writer"] = "details"
        :returns: Dictionary with ordered columns not excluded.
        :rtype: dict
        """
        output = self.info_dict(caller = caller)
        # NOTE: Unless unticked in the type's info list (PydSubmissionType.form_dictionary offers it).
        if "comment" not in self.info_exclude(caller=caller):
            output['comment'] = self.comment_text(self.comment)
        return output

    def padded_sample_table(self, caller: Literal["details", "writer"] = "details") -> DataFrame:
        """
        One row per rank from 1 to max_sample_rank, empty ones blank: the export's sample table.

        :param caller: Which output is asking for this table. Defaulst to "details.
        :type caller: Literal["details", "writer"] = "details"
        :returns: Dataframe with ordered columns not excluded.
        :rtype: DataFrame
        """
        return self._table(self.padded_samples, exclude=self.sample_exclude(caller=caller), order=self.sample_order(caller=caller))

    @property
    def padded_samples(self) -> List[PydClientSubmissionSampleAssociation]:
        """
        The submission's sample associations by rank, with blank ones for the empty ranks (submissions can leave rows
        empty so they line up with the plate map). Port of ClientSubmissionSampleWriter.pad_submission_samples_to_length.
        """
        output_samples = []
        stored = self.sql_instance.clientsubmissionsampleassociation
        for iii in range(1, self.max_sample_rank + 1):
            try:
                sample = next(item.to_pydantic() for item in stored if item.submission_rank == iii)
            except StopIteration:
                sample = PydClientSubmissionSampleAssociation(sample="", clientsubmission=self.name, submission_rank=iii)
            output_samples.append(sample)
        return sorted(output_samples, key=lambda x: x.submission_rank)
   
    def _body_html(self, is_child: bool = False):
        """
        Details html body
        
        :param is_child: Whether this is to be inserted in another object's details pane. Defaults to False
        :type is_child: bool
        """
        dict_ = self.improved_dict
        if is_child:
            element = h.div
        else:
            element = h.body
        match self.submitter_plate_id:
            case dict():
                submitter_plate_id = self.submitter_plate_id.get('value', "Unnamed Submission")
            case SourcedField():
                submitter_plate_id = self.submitter_plate_id.value
            case str():
                submitter_plate_id = submitter_plate_id
            case _:
                submitter_plate_id = "Unnamed Submission"
        body = element[
            h.h2[h.u[f"Submission Details for { submitter_plate_id }"]],
            h.p[([_tab(4), h.b[f"{ self.handle_keys(key) }:  "], Markup(self.handle_results(value)), h.br ] for key, value in self.export_info(caller = "details").items())],
            h.div(id="clientsubmission_comments")[
                h.h4[_tab(4), h.b["Comments:"]],
                (h.p[_tab(4), h.b[f"{ comment['user'] } ({ comment['time'] }):"], comment['text'] ] for comment in dict_.get('comments', []))
            ]  if dict_.get("comments") else "",
            h.details(id="clientsubmission_samples")[
                h.summary[h.button(type="button")[h.h3[h.u["Client Submitted Samples:"]]]],
                h.p[(h.span[_tab(4), h.a(class_="data-link sample", id=sample)[sample], h.br] for sample in dict_.get("sample", []))]
            ] if dict_.get("sample") else "",
            (run.to_pydantic()._body_html(is_child=True) for run in self.sql_instance.run)
        ]
        return body


class PydRun(PydConcrete):

    clientsubmission: Annotated[PydClientSubmission | str | None, RelationshipField(uselist=False)] = Field(default=None, repr=False)
    rsl_plate_number:  SourcedField[str]      = Field(default_factory=lambda: SourcedField(value=None, missing=True))
    started_date:      SourcedField[datetime] = Field(default_factory=lambda: SourcedField(value=datetime.now(), missing=True))
    completed_date:    SourcedField[datetime] = Field(default_factory=lambda: SourcedField(value=None, missing=True))
    comment: SourcedField[list] = Field(default_factory=lambda: SourcedField(value=[], missing=True))
    sample: Annotated[List[PydSample] | Generator, AfterValidator(iterable_enforcer), RelationshipField(uselist=True)] = Field(default_factory=list, repr=False)
    run_cost:          SourcedField[float]    = Field(default_factory=lambda: SourcedField(value=0.0, missing=True))
    signed_by:         SourcedField[str]      = Field(default_factory=lambda: SourcedField(value="", missing=True))
    procedure: Annotated[List[PydProcedure] | Generator, RelationshipField(uselist=True)] = Field(default=[], repr=False)

    model_config = ConfigDict(
        json_schema_extra = {
            "excluded": ["excluded", "sample", "procedure", "runsampleassociation", "permission", "namer", "filepath", "uploaded_by", "comment", "name", "plate_number"],
            "recover": ['sample', 'comment']
        }
    )

    @property
    def sample_count(self) -> int:
        """
        Gets the number of samples used in this run.

        :returns: len(list(self.sample)) 
        """
        v = list(self.sample)
        return len(v)

    @model_validator(mode="before")
    @classmethod
    def coerce_sourced_fields(cls, data: dict) -> dict:
        """
        Replaces: rescue_start_date, rescue_completed_date,
                  strip_started_datetime_string, strip_completed_datetime_string,
                  rescue_run_cost, rescue_signed_by, rescue_rsl_number.
        """
        if not isinstance(data, dict):
            return data
        for field in ("started_date", "completed_date"):
            if field in data:
                data[field] = _coerce_datetime_field(data[field])
        for field in ("rsl_plate_number", "signed_by"):
            if field in data:
                data[field] = _coerce_str_field(data[field])
        if "run_cost" in data:
            raw = data["run_cost"]
            # run_cost is SourcedField[float], not int — handle separately
            if isinstance(raw, SourcedField):
                pass
            elif isinstance(raw, dict) and "value" in raw:
                data["run_cost"] = SourcedField(value=float(raw["value"] or 0.0),
                                                missing=raw.get("missing", True))
            else:
                data["run_cost"] = SourcedField(value=float(raw or 0.0), missing=raw is None)
        if "comment" in data:
            raw = data['comment']
        return data

    @field_validator("rsl_plate_number", mode="after")
    @classmethod
    def rsl_from_file(cls, value: SourcedField[str], values) -> SourcedField[str]:
        """
        If the RSL plate number was not parsed from the source file,
        generate it via RSLNamer.
 
        Before: value['value'], value['value'].strip()
        After:  value.value,    value.value.strip()
        """
        from tools import check_not_nan
        sub_type = values.data.get("clientsubmission", None)
        if sub_type is None:
            raise KeyError(f"'clientsubmission' missing from data")
        if check_not_nan(value.value):
            # Value was present — just normalise whitespace
            return SourcedField(value=value.value.strip(), missing=False)
        else:
            # Generate from filename
            from backend.validators import RSLNamer
            generated = RSLNamer(
                filename=sub_type.filepath.__str__(),
                submission_type=sub_type.submissiontype,
                data=values.data
            ).parsed_name
            return SourcedField(value=generated, missing=True)

    @field_validator("sample", mode="before")
    @classmethod
    def expand_samples(cls, value):
        if isinstance(value, Generator):
            return [PydSample(**sample) for sample in value]
        elif isinstance(value, list):
            return [PydSample(**sample) if isinstance(sample, dict) else sample for sample in value]
        return value

        # ── Step 1: a single mode="before" model_validator normalises every
    
    # ── to_sql: normalize_dict_field is gone ────────────────────────────────

    @cached_property
    def namer(self) -> RSLNamer:
        """
        Assigns a namer to this run.

        :returns: The RSLNamer object with submission_type set.
        """
        try:
            submission_type = self.sql_instance.clientsubmission.submissiontype
        except AttributeError:
            submission_type = "Default SubmissionType"
        return RSLNamer(submission_type=submission_type)

    @property
    def _sql_lookup_kwargs(self) -> dict:
        plate = self.rsl_plate_number
        if isinstance(plate, SourcedField):
            plate = plate.value
        if plate:
            return {"name": plate}
        # Fall back to id if available on the sql_instance
        if self.sql_instance is not None and self.sql_instance.id is not None:
            return {"id": self.sql_instance.id}
        return {}

    def to_sql(self, update: bool = True):
        from backend.db.models import Run
        self.sql_instance: Run = super().to_sql(update=update)
        if not update:
            return self.sql_instance, None
        self.sql_instance.rsl_plate_number = self.rsl_plate_number.value
        self.sql_instance.clientsubmission = self.clientsubmission
        self.sql_instance.procedure        = self.procedure
        # .value is the unwrapped datetime — no normalize_dict_field needed
        self.sql_instance.started_date   = self.started_date.value
        self.sql_instance.completed_date = self.completed_date.value
        self.sql_instance.signed_by      = self.signed_by.value
        if not self.run_cost.missing:
              self.sql_instance._run_cost = self.run_cost.value
        samples = [s for s in self.sample if PydSample.is_sample_id_valid(s)]
        # As of here, there, samples == []
        self.sql_instance.sample = samples
        return self.sql_instance, None

    @property
    def export_filename(self) -> str:
        """
        Creates filename for this instance

        :returns: Output filename
        :rtype: str
        """
        try:
            template = self.sql_instance.clientsubmission.submissiontype.file_name_template
        except KeyError as e:
            logger.exception(f"Could not fetch template, using fallback.")
            template = "{{ rsl_plate_number }}{% if clientsubmission %}_{{ clientsubmission }}{% endif %}{% if completed_date %}_{{ completed_date }}{% endif %}"
        render = self.namer.construct_export_name(template=template, **self.improved_dict).replace("/", "")
        return render

    @property
    def improved_dict(self) -> dict:
        """
        Creates a dictionary of relevant fields for this run.

        :returns: Dictionary including procedures and sample_count.
        :rtype: dict
        """
        output = super().improved_dict
        output['procedure'] = [item.to_pydantic().improved_dict for item in self.sql_instance.procedure]
        output['sample_count'] = self.sample_count
        return output

    def add_samples(self, samples: List[str | PydSample | PydProcedureSampleAssociation]):
        """
        Add samples into this run. Used when creating runs for scraped procedures.

        :param samples: Incoming samples from a procedure.
        :type samples: List[str | PydSample | PydProcedureSampleAssociation]
        """
        # if not isinstance(samples, list):
        #     samples = [samples]
        samples = iterable_enforcer(samples)
        for sample in samples:
            if sample not in self.sample:
                self.sample.append(sample)

    def _body_html(self, is_child: bool = False):
        """
        Details html body
        
        :param is_child: Whether this is to be inserted in another object's details pane. Defaults to False
        :type is_child: bool
        """
        dict_ = self.improved_dict
        permission = is_power_user()
        approved = self.model_extra.get("approved", False)
        approved = approved.get("value", False) if isinstance(approved, dict) else approved
        
        if permission and not approved:
            hidden = False
        else:
            hidden = True
        main_body = h.fragment[
            h.p[([_tab(4), h.b[f"{ handle_keys(key) }:  "], Markup(self.handle_results(value)), h.br ] for key, value in self.info_dict(caller="details").items())],
            h.div(id=f"{dict_['name']}_comments")[
                h.h4[_tab(4), h.b["Comments:"]],
                (h.p[_tab(4), h.b[f"{ comment['user'] } ({ comment['time'] }):"], comment['text'] ] for comment in dict_.get('comments', []))
            ]  if dict_.get("comments") else "",
            h.details(id=f"{dict_['name']}_samples")[
                h.summary[h.button(type="button")[h.h3[h.u["Run Samples:"]]]],
                h.p[(h.span[_tab(4), h.a(class_="data-link sample", id=sample.sample_id)[sample.sample_id], h.br] for sample in dict_.get("sample", []))]
            ] if dict_.get("sample") else "",
            [procedure.to_pydantic()._body_html(is_child=True) for procedure in self.sql_instance.procedure],
            h.br,
            h.button(type="button", id=f"{dict_['name']}_sign", class_="sign-off", data_run=dict_['name'], hidden=hidden)["Sign Off"]
        ]
        if is_child:
            body = h.details(open=True, id=f"{dict_['name']}_details")[
                h.summary[h.button(type="button")[h.h3[h.u[f"{dict_['name']}:"]]]],
                main_body
            ]
        else:
            body = h.body[
                h.h2[h.u[f"Run Details for { dict_['name'] }"]],
                main_body
            ]
        return body


class PydTipsLot(PydConcrete):
    
    lot: str = Field(default="NA", description="Lot number of the tips")
    expiry: datetime = Field(default_factory=lambda: datetime.now() + timedelta(3650), description="Expiry date of the tips", validate_default=True)
    active: bool = Field(default=True, description="Is this tips lot active?", validate_default=True)
    tips: Annotated[str, RelationshipField(uselist=False)] = Field(default="NA", description="The Tips this lot belongs to.", repr=True)

    @field_validator("tips", mode="before")
    @classmethod
    def make_default_tips(cls, value):
        if value is None:
            value = ""
        return value

    # TODO: Move to shared along with PydReagentLot
    @field_validator("expiry", mode="before")
    @classmethod
    def tipslot_enforce_expiry(cls, value):
        return parse_expiry(value, days=3650)
    
    _validate_bool = field_validator("active", mode="before")(booleanize)

    @property
    def name(self) -> str:
        """
        Constructs the name for this object.

        :returns: "{self.sql_instance.tips.manufacturer} - {self.sql_instance.tips.ref} - {self.lot}"
        :rtype: str
        """
        try:
            manufacturer = self.sql_instance.tips.manufacturer
        except AttributeError:
            manufacturer = "Unassigned manufacturer"
        try:
            ref = self.sql_instance.tips.ref
        except AttributeError:
            ref = "Unassigned manufacturer"
        return f"{manufacturer} - {ref} - {self.lot}"

    def to_sql(self, update: bool = True) -> Tuple[Any, None]:
        """
        Converts this object to its sql object equivalent for storage.

        :param update: This is an existing tipslot being altered if true. Defaults to True
        :type update: bool
        :returns: A tuple of the new SQL object and whether it is new.
        :rtype: Tuple[TipsLot, None]
        """
        output = super().to_sql(update)
        if update:
            output.active = self.active
        assert output.active == int(self.active), f"SQL.active = {output.active}, PYD.active = {int(self.active)}"
        return output


class PydProcedureSampleAssociation(PydConcrete):

    # NOTE: Set while building the procedure form / plate map; derived, so never stored (see PydBaseClass.stored_extras).
    transient_extras: ClassVar[frozenset] = frozenset({"tooltip", "control_type", "run", "submission_rank"})

    export_link: ClassVar[tuple[str, str] | None] = ('sample', 'Sample')

    row: int = Field(default=0)
    column: int = Field(default=0)
    procedure_rank: int = Field(default=0)  #: Location in sample list
    procedure: Annotated[str | PydProcedure, RelationshipField(uselist=False)] = Field(default="NA")
    sample: Annotated[str | PydSample, RelationshipField(uselist=False)] = Field(default="NA")
    results: Annotated[List[dict | PydResults], RelationshipField(uselist=True)] = Field(default_factory=list, repr=False)
    enabled: bool = Field(default=True)
    is_control: int = Field(default=0, repr=False)

    model_config = ConfigDict(
        json_schema_extra = {
            'excluded': ['excluded', 'results', 'sample', 'name', 'is_control', 'sampleclientsubmissionassociation', 'clientsubmission', 'run', 'comment', "sampletype"
                               'samplerunassociation', 'sampleprocedureassociation', "background_color", 'control_type', 'rank', 'enabled', "submitted_date", "well_id", "procedure",
                               "samplerunassociation", "abbreviation_name", "tooltip"],
            "key_value_order": ["procedure_rank", "sample_id", 'sample_type', "column", "row", "well"],
            "renderclass": "sample"
        }
    )

    @field_validator("row", mode="before")
    @classmethod
    def row_str_to_int(cls, value):
        if value is None:
            value = 0
        if isinstance(value, str):
            try:
                value, _ = convert_well_to_row_column(value)
            except KeyError:
                value = 0
        return value

    @field_validator("column", mode="before")
    @classmethod
    def column_str_to_int(cls, value):
        if value is None:
            value = 0
        if isinstance(value, str):
            value = 0
        return value

    @field_validator("is_control", mode="before")
    @classmethod
    def enforce_control(cls, value):
        return cls.translate_control(value)

    def to_sql(self, update: bool = True):
        from backend.db.models import ProcedureSampleAssociation
        self.sql_instance: ProcedureSampleAssociation = super().to_sql(update=update)
        if not update:
            return self.sql_instance, None
        self.sql_instance.procedure = self.procedure
        self.sql_instance.sample = self.sample
        self.sql_instance.results = self.results
        return self.sql_instance, None
    
    @property
    def improved_dict(self) -> dict:
        """
        Creates a dictionary of relevant fields for this ProcedureSampleAssociation.

        :returns: Dictionary including a sample_id, procedure, is_control and well.
        :rtype: dict
        """
        output = super().improved_dict
        output['sample_id'] = self.sample.sample_id if isinstance(self.sample, PydSample) else self.sample
        output['procedure'] = self.procedure.name if isinstance(self.procedure, PydProcedure) else self.procedure
        output['is_control'] = self.translate_control(output['is_control'], to_str=True)
        output['well'] = self.well
        return output

    @property
    def well(self) -> str:
        """
        Constructs a well location (alphanumeric)

        :returns: Well location of sample in this procedure
        :rtype: str
        """
        return convert_row_column_to_well(self.row, self.column)
    
    @staticmethod
    def translate_control(value: int, to_str:bool = False) -> Union[str | int]:
        """
        Converts the control status value to an integer or string representation. 
        If the value is -1, it represents a negative control; if it is 1, 
        it represents a positive control; otherwise, it represents neither.

        :param value: The control status value to translate. It can be an integer (-1, 0, 1) or a string representation of the control status.
        :type value: int
        :param to_str: If True, returns the control status as a string; otherwise, returns it as an integer.
        :type to_str: bool
        :return: The translated control status as an integer (-1, 0, 1) or string ("Negative", "Sample", "Positive").
        :rtype: Union[int, str]
        """
        from backend.db import Sample
        return Sample.translate_control(value, to_str=to_str)

    @property
    def sample_id(self) -> str:
        """
        Gets the sample id from the associated sample.

        :returns: self.sample.sample_id if isinstance(self.sample, PydSample) else self.sample
        :rtype: str
        """
        return self.sample.sample_id if isinstance(self.sample, PydSample) else self.sample

    @property
    def abbreviation_name(self):
        """
        Gets the abbreviated name of the sample associated with this procedure, which is based on the client submission abbreviation.

        :returns:  f"RSL-{procedure.run.clientsubmission.abbreviation}-{sample.sample_id}"
        :rtype: str
        """
        return self.sql_instance.abbreviation_name

    def construct_tooltip(self, lines_by_type: Dict[str, List[str]] | None = None) -> str:
        """
        Sets this well's tooltip: the sample, then a heading and the lines for each results type (from
        PydProcedure.sample_tooltip_lines: the types' sample lists, details ticked).

        :param lines_by_type: Input information. Defaults to None.
        :type lines_by_type: Dict[str, List[str]] | None
        """
        if isinstance(self.sample, PydSample):
            sample_txt = self.sample.sample_id
        else:
            sample_txt = self.sample
        # NOTE: An HTML string: it goes in the plate map well's title, which details_page_js shows as a rich tooltip.
        self.tooltip = Markup(h.fragment[
            h.b["Sample:"], f" {sample_txt}", h.br,
            ([h.br, h.b[name], h.br, ([_tab(2), line, h.br] for line in lines)]
            for name, lines in (lines_by_type or {}).items()),
        ])

        
class PydProcedureEquipmentAssociation(PydConcrete):

    export_link: ClassVar[tuple[str, str] | None] = ('equipment', 'Equipment')

    start_time: datetime = Field(default_factory=datetime.now, description="Start time of equipment use", validate_default=True)
    end_time: datetime = Field(default_factory=datetime.now, description="End time of equipment use", validate_default=True)
    procedure: Annotated[str | dict | PydProcedure, RelationshipField(uselist=False)] = Field(default="NA")
    equipment: Annotated[str | dict | PydEquipment, RelationshipField(uselist=False)] = Field(default="NA")
    equipmentrole: Annotated[str | dict | PydEquipmentRole, RelationshipField(uselist=False)] = Field(default="NA")
    processversion: Annotated[str | dict |  PydProcessVersion | None, RelationshipField(uselist=False)] = Field(default=None)
    tipslot: Annotated[List[str | dict | PydTipsLot], RelationshipField(uselist=True)] = Field(default_factory=list)
    calibration_date: datetime = Field(default = datetime.combine(date=datetime(year=2000, month=1, day=1), time=datetime.min.time()), 
                                       description="Calibration date previous to use.", repr=False)
    
    model_config = ConfigDict(
        json_schema_extra = {
            'excluded': ['excluded', 'asset_number', 'calibration_date', 'end_time', 'equipmentequipmentroleassociation', 'equipmentprocedureassociation', 
                         'manufacturer', 'name', 'procedure', 'procedureequipmenttipslotassociation', 'process', 'ref', 'serial_number', 'start_time', "nickname"],
            "renderclass": "equipment"
            
        }
    )

    @field_validator("start_time", "end_time", mode="before")
    @classmethod
    def set_starttime(cls, value):
        if not value:
            value = datetime.now()
        return value
    
    @field_validator("tipslot", mode="before")
    @classmethod
    def set_tipslot(cls, value):
        if value is None:
            return []
        if isinstance(value, str) or isinstance(value, dict) or isinstance(value, dict):
            return [value]
        return value

    @property
    def constructed_name(self) -> str:
        """
        Creates a name for this association.

        :returns: f"{procedure}->{equipment}"
        :rtype: str
        """
        match self.procedure:
            case str():
                procedure = self.procedure
            case dict():
                procedure = self.procedure.get('name', "Unassigned Procedure")
            case PydProcedure():
                procedure = self.procedure.name
            case _:
                procedure = "Unassigned Procedure"
        match self.equipment:
            case str():
                equipment = self.equipment
            case dict():
                equipment = self.equipment.get('name', "Unassigned Equipment")
            case PydProcedure():
                equipment = self.equipment.name
            case _:
                equipment = "Unassigned Equipment"
        return f"{procedure}->{equipment}"

    def to_sql(self, update: bool = True) -> Tuple[Any, None]:
        """
        Converts this object to its sql object equivalent for storage.

        :param update: This is an existing procedure being altered if true. Defaults to True
        :type update: bool
        :returns: A tuple of the new SQL object and whether it is new.
        :rtype: Tuple[ProcedureEquipmentAssociation, None]
        """
        from backend.db.models import ProcedureEquipmentAssociation
        self.sql_instance: ProcedureEquipmentAssociation = super().to_sql(update=update)
        if not update:
            return self.sql_instance
        # super() already wired procedure/equipment/equipmentrole/processversion/tipslot
        # through the *guarded* relationship loop. Re-doing that here (the old behaviour)
        # was both redundant and the unguarded throw surface that emptied the list.
        # The only thing the base loop deliberately skips is empty/None relationships
        # (its "don't clobber existing associations" guard), so force just those clears:
        if not self.processversion:
            self.sql_instance.processversion = None
        if not self.tipslot:
            self.sql_instance.tipslot = []
        return self.sql_instance        # single instance — symmetric with the reagentlot child


class PydProcedureReagentLotAssociation(PydConcrete):

    export_link: ClassVar[tuple[str, str] | None] = ('reagentlot', 'ReagentLot')

    procedure: Annotated[str | dict | PydProcedure, RelationshipField(uselist=False)] = Field(default="NA")
    reagentlot: Annotated[str | dict |  PydReagentLot, RelationshipField(uselist=False)] = Field(default="NA")
    reagentrole: Annotated[str | dict | PydReagentRole, RelationshipField(uselist=False)] = Field(default="NA", repr=False)

    model_config = ConfigDict(
        json_schema_extra = {
            'excluded': ['excluded', 'active', 'missing', 'name', 'procedure', 'reagent_name', "lot"],
            'key_value_order': ["reagentrole", "reagent", "reagentlot", "expiry"],
            "renderclass": "reagent"
            
        }
    )
    
    def __repr__(self) -> str:
        return f"<PydProcedureReagentLotAssociation({self.constructed_name})>"

    @property
    def constructed_name(self) -> str:
        """
        Creates a name for this association.

        :returns: f"{procedure}->{reagentlot}"
        :rtype: str
        """
        match self.procedure:
            case str():
                procedure = self.procedure
            case dict():
                procedure = self.procedure.get('name', "Unassigned Procedure")
            case PydProcedure():
                procedure = self.procedure.name
            case _:
                procedure = "Unassigned Procedure"
        if isinstance(procedure, dict):
            procedure = procedure.get("value", "Unassigned Procedure")
        match self.reagentlot:
            case str():
                reagentlot = self.reagentlot
            case dict():
                reagentlot = self.reagentlot.get('name', "Unassigned ReagentLot")
            case PydReagentLot():
                reagentlot = self.reagentlot.name
            case _:
                reagentlot = "Unassigned ReagentLot"
        return f"{procedure} -> {reagentlot}"

    
class PydClientSubmissionSampleAssociation(PydConcrete):

    row: int = Field(default=0)
    column: int = Field(default=0)
    submission_rank: int = Field(default=0)  #: Location in sample list
    clientsubmission: Annotated[str | dict |  PydProcedure, RelationshipField(uselist=False)] = Field(default="NA")
    sample: Annotated[str | dict | PydSample, RelationshipField(uselist=False)] = Field(default="NA")
    enabled: bool = Field(default=True)
    comment: list | None = Field(default_factory=list, repr=False)
    is_control: int = Field(default=0, repr=False)

    model_config = ConfigDict(
        json_schema_extra = {
            "excluded": ['excluded', 'clientsubmission', "name", "run", 'enabled', "is_control", "procedure", "sample",
                         "rank", 'results', 'sampleclientsubmissionassociation', 'samplerunassociation', 'sampleprocedureassociation', 'comment',
                         "abbreviation_name"
                         ],
            "key_value_order": ["submission_rank", "sample_id"],
            "renderclass": "sample"
        }
    )

    @staticmethod
    def translate_control(value: int, to_str:bool = True) -> str:
        """
        Converts the control status value to an integer or string representation. 
        If the value is -1, it represents a negative control; if it is 1, 
        it represents a positive control; otherwise, it represents neither.

        :param value: The control status value to translate. It can be an integer (-1, 0, 1) or a string representation of the control status.
        :type value: int
        :param to_str: If True, returns the control status as a string; otherwise, returns it as an integer.
        :type to_str: bool
        :return: The translated control status as an integer (-1, 0, 1) or string ("Negative", "Sample", "Positive").
        :rtype: Union[int, str]
        """
        from backend.db import Sample
        return Sample.translate_control(value, to_str=to_str)

    @property
    def abbreviation_name(self):
        """
        Gets the abbreviated name of the sample associated with this procedure, which is based on the client submission abbreviation.

        :returns:  f"RSL-{clientsubmission.abbreviation}-{sample.sample_id}"
        :rtype: str
        """
        return self.sql_instance.abbreviation_name


__all__ = ["PydResults", "PydReagentLot", "PydDiscount", "PydSample", "PydEquipment", "PydContact", "PydClientLab", 
           "PydProcessVersion", "PydClientSubmission", "PydProcedure", "PydRun", "PydTipsLot", "PydProcedureSampleAssociation",
            "PydProcedureEquipmentAssociation", "PydProcedureReagentLotAssociation", "PydClientSubmissionSampleAssociation"]
