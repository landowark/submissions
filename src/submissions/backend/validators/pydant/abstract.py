"""
All abstract pyd models and associations between abstracts.
"""
from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
from numpy import array as nparray, ndenumerate
from datetime import timedelta, date
from typing import Generator, List, TYPE_CHECKING, Literal, Annotated, Dict
from pydantic import field_validator, Field
from backend.validators.pydant import PydAbstract, RelationshipField, OrderInputField, is_backref_key
from backend.validators.shared import coerce_none_to_na, booleanize
from tools import convert_well_to_row_column, IndexDirection, flatten_list, ResultsMode, iterable_enforcer
import htpy as h
if TYPE_CHECKING:
    from .concrete import PydSample, PydProcedureSampleAssociation


class PydReagent(PydAbstract):

    reagentrole: Annotated[List[str | dict], RelationshipField(uselist=True)] = Field(default_factory=list, description="Roles this reagent can fill.", repr=False)
    eol_ext: int = Field(default=0, description="Extension of Life (days)")
    name: str = Field(default="NA", validate_default=True, description="Name of this reagent.")
    manufacturer: str | None = Field(default="NA", description="Company that makes this reagent.")
    ref: str | None = Field(default="NA", description="Manufacturer's reference number")
    comment: str = Field(default="", validate_default=True)
    cost_per_ml: float = Field(default=0.00, description="Cost of a millilitre of this reagent.")
    reagentlot: Annotated[List[str | dict], RelationshipField(uselist=True)] = Field(default_factory=list, description="Lot numbers of this reagent.", repr=False)

    _validate_na = field_validator("manufacturer", "ref")(coerce_none_to_na)
    
    @field_validator("eol_ext", mode="before")
    @classmethod
    def timedelta_to_int(cls, value):
        if isinstance(value, timedelta):
            return value.days
        return value
    

class PydTips(PydAbstract):

    tipslot: Annotated[List[str | dict], RelationshipField(uselist=True)] = Field(default_factory=list, description="Lots of this tip archetype", repr=False)
    manufacturer: str = Field(default="NA", description="Company that makes these tips")
    capacity: int = Field(default=1000, description="Maximum volume (uL).")
    ref: str = Field(default="NA", description="Reference number from manufacturer.")
    process: Annotated[List[str | dict], RelationshipField(uselist=True)] = Field(default_factory=list, description="List of processes using these tips.", repr=False)
    cost_per_tip: float = Field(default=0.00, description="Cost of a single tip.")
    name: str = Field(default="NA", description="Name of this tip archetype.", validate_default=True)

    @field_validator("name", mode="before")
    @classmethod
    def _validate_name(cls, value, values):
        if value and value != "NA":
            return value
        manufacturer = values.data.get("manufacturer") or "Unknown"
        ref = values.data.get("ref") or "NA"
        capacity = values.data.get("capacity") or 0
        return f"{manufacturer} - {ref}({capacity}uL)"

    @classmethod
    def determine_field_type(cls, field: str, is_new: bool = False) -> str | None:
        """
        Determines the field type for a given field name.
        
        :param field: The name of the field to determine the type for.
        :type field: str
        :param is_new: Whether the field is new or existing. Defaults to False.
        :type is_new: bool
        """
        if field == "name":
            return "SKIPPED"
        else:
            return super().determine_field_type(field, is_new)

    
class PydReagentRole(PydAbstract):

    name: str = Field(default="NA", description="Name of this reagent role.")
    reagent: Annotated[List[str | dict], RelationshipField(uselist=True)] = Field(default_factory=list, description="Reagents filling this role.", repr=False)
    proceduretype: Annotated[List[str | dict], RelationshipField(uselist=True)] = Field(default_factory=list, description="ProcedureTypes using this role", repr=False)


class PydEquipmentRole(PydAbstract):

    name: str = Field(default="NA", description="Name of this equipment role.")
    equipment: Annotated[List[str | dict], RelationshipField(uselist=True)] = Field(default_factory=list, description="Equipment this role can use.", repr=False)
    proceduretype: Annotated[List[str | dict], RelationshipField(uselist=True)] = Field(default_factory=list, description="ProcedureTypes using this role", repr=False)


class PydProcess(PydAbstract):
    
    name: str = Field(default="NA", description="Name of this process.")
    tips: Annotated[List[str | dict], RelationshipField(uselist=True)] = Field(default_factory=list, description="Tips used by this process.", repr=False)
    processversion: Annotated[List[str | dict], RelationshipField(uselist=True)] = Field(default_factory=list, description="Versions of this process.", repr=False)
    equipmentroleequipmentassociation: Annotated[List[str | dict], RelationshipField(uselist=True)] = Field(default_factory=list, description="Equipment role-equipment associations used by this process.", repr=False)

def _without_backrefs(d: dict) -> dict:
    """
    An order list (form_dictionary item) without relationship back-references (is_backref_key), index renumbered.

    :param d: The dictionary to process.
    :type d: dict
    :return: The processed dictionary without back-references.
    :rtype: dict
    """
    if d.get('type') == "ORDERINPUTSCALAR" and isinstance(d.get('value'), list):
        d['value'] = [item for item in d['value'] if not is_backref_key(item.get('name'))]
        for ii, value in enumerate(d['value']):
            value['index'] = ii
    return d

class PydResultsType(PydAbstract):

    name: str = Field(default="NA")
    results: Annotated[List[str | dict], RelationshipField(uselist=True)] = Field(default_factory=list, repr=False)
    proceduretype: Annotated[List[str | dict], RelationshipField(uselist=True)] = Field(default_factory=list, repr=False)

    @property
    def sample_key_order(self):
        logger.warning("sample_key_order returns empty list.")
        return []

    @property
    def info_key_order(self):
        logger.warning("info_key_order returns empty list.")
        return []

        
class PydSubmissionType(PydAbstract):
    
    name: str = Field(default="NA", description="Name of this Submission Type.")
    defaults: dict = Field(default_factory=dict, repr=False)
    file_name_template: str = Field(default="", repr=False, validate_default=True)
    turnaround_time: int = Field(default=3, description="Days allowed for processing.", repr=False)
    abbreviation: str = Field(default="CC", description="Shorthand to be used in naming convention (RSL-CC-YYYYMMMDD-1).")
    clientsubmission: Annotated[List[str | dict], RelationshipField(uselist=True)] = Field(default_factory=list, repr=False)
    proceduretype: Annotated[List[str | dict], RelationshipField(uselist=True)] = Field(default_factory=list, description="ProcedureTypes this type uses.", repr=False)
    info_exclude_order: Annotated[List[dict], OrderInputField(ordered=True)] = Field(default_factory=list, description="Info fields to write on export", repr=False)
    sample_exclude_order: Annotated[List[dict], OrderInputField(ordered=True)] = Field(default_factory=list, description="Sample fields to write on export", repr=False)
    

    @field_validator("file_name_template", mode="before")
    @classmethod
    def set_default_template(cls, value):
        if value == None:
            value = "{{rsl_plate_number}}{% if _clientsubmission %}_{{_clientsubmission.submitter_plate_id}}{% endif %}_{{_completed_date}}"
        return value

    @field_validator("file_name_template")
    @classmethod
    def validate_template(cls, value: str) -> str | None:
        if value == "":
            value = "{{rsl_plate_number}}{% if _clientsubmission %}_{{_clientsubmission.submitter_plate_id}}{% endif %}_{{_completed_date}}"
        return value
    
    @field_validator("proceduretype")
    @classmethod
    def validate_proceduretype(cls, value, values) -> List[str]:
        if not value and values.data.get("name", "Default SubmissionType") == "Default SubmissionType":
            from backend.db.models import ProcedureType
            value = [item.name for item in ProcedureType.query()]
        return value
    
    @field_validator("abbreviation", mode="before")
    @classmethod
    def validate_abbreviation(cls, value):
        if not value:
            value = "CC"
        return value

    @field_validator("defaults", mode="before")
    @classmethod
    def enforce_defaults(cls, value):
        match value:
            case dict():
                pass
            case _:
                value = dict()
        return value

    @field_validator("sample_exclude_order")
    @classmethod
    def construct_seo(cls, value):
        """
        sources of weo: sql database (or default PydClientSubmissionSampleAssociation and PydSample Fields), all misc data keys in connected samples, 
        """
        if not value:
            from .concrete import PydSample, PydClientSubmissionSampleAssociation
            keys = list(dict.fromkeys(list(PydSample.model_fields.keys()) + list(PydClientSubmissionSampleAssociation.model_fields.keys())))
            value = [dict(name=k, details=True, writer=True, index=ii) for ii, k in enumerate(keys) if k not in ['sql_instance']]
        return value

    @field_validator("info_exclude_order")
    @classmethod
    def construct_ieo(cls, value):
        """
        sources of weo: sql database (or default PydClientSubmission Fields), all misc data keys in connected samples, 
        """
        if not value:
            from .concrete import PydClientSubmission
            keys = list(dict.fromkeys(list(PydClientSubmission.model_fields.keys())))
            value = [dict(name=k, details=True, writer=True, index=ii) for ii, k in enumerate(keys) if k not in ['sql_instance']]
        return value

    def update_instrumentedattribute(self, key, value):
        """
        Updates all instrumented attributes to match the current state of the pydantic model.

        :param key: The attribute name to update.
        :type key: str
        :param value: The new value to set for the attribute.
        :type value: Any
        """
        if self.name == "Default SubmissionType":
            logger.error("Cannot update Default SubmissionType directly.")
            return
        super().update_instrumentedattribute(key, value)
    
    def remove_relationship(self, field: str, value: str):
        """
        Removes a relationship from a list field. (Overrides PydBaseClass method)
        The override is largely redundant as this is also handled in javascript,
        but this double-checks that the "Default SubmissionType" is not removed.

        :param field: Field name
        :type field: str
        :param value: The value to remove from the relationship.
        :type value: str
        """
        if field == "proceduretype" and self.name == "Default SubmissionType":
            logger.error("Cannot remove proceduretypes from Default SubmissionType.")
            return
        super().remove_relationship(field, value)

    @property
    def form_dictionary(self) -> Generator[dict, None, None]:
        """
        Generates dictionaries to be used to fill jinja2 html form.

        :return: Generator of Dict[field name, type name, value, tooltip text, excluded fields, sql object type name]
        :rtype: Generator[dict, None, None]
        """
        from backend.db.models import ClientSubmission
        from .concrete import PydClientSubmission
        start_ = date.today() - timedelta(days=30)
        submissions = iterable_enforcer(ClientSubmission.query(start_date=start_, submissiontype=self.name))
        # NOTE: The lists offer exactly what the export can write, so every column in it can be unticked or moved:
        #  - added: keys the export computes (info: completed_date, met_turnaround_time; samples: abbreviation_name,
        #    name, run, procedure, from raw_pydantic_dict / export_record), read from the newest few submissions because
        #    to_pydantic is slow;
        #  - left out: bookkeeping, and info fields in PydClientSubmission's `excluded` (info_dict never writes them,
        #    ticked or not). comment is the exception: export_info adds it unless it's unticked.
        recent = sorted(submissions, key=lambda sub: sub.id, reverse=True)[:3]
        bookkeeping = {"sql_instance", "new", "excluded"}
        never_info = (set(PydClientSubmission.model_config.get('json_schema_extra', {}).get('excluded', [])) - {"comment"}) | bookkeeping
        # if not isinstance(submissions, list):
        #     submissions = [submissions] if submissions is not None else []
        def data_keys(objects) -> set[str]:
            # NOTE: Only the free-form data keys (misc_info). The model's own fields come from the validators above;
            # raw_pydantic_dict would also add every relationship (procedure, run, sampleprocedureassociation, ...).
            keys = set()
            for obj in objects:
                for key in (obj.misc_info or {}):
                    if not key.startswith("_") and key.count("_") <= 4:
                                                    keys.add(key)
            return keys
        for d in super().form_dictionary:
            match d['field']:
                case "info_exclude_order":
                    found = data_keys(submissions)
                    for sub in recent:
                        found |= set(sub.to_pydantic().info_fields())
                    never = never_info
                case "sample_exclude_order":
                    assoc = flatten_list([sub.clientsubmissionsampleassociation for sub in submissions])
                    sample = flatten_list([sub.sample for sub in submissions])
                    found = data_keys(assoc) | data_keys(sample)
                    for sub in recent:
                        for item in sub.clientsubmissionsampleassociation[:10]:
                            found |= set(item.to_pydantic().info_fields())
                    never = bookkeeping
                case _:
                    yield d
                    continue
            seen = set()
            # NOTE: Collapse names saved more than once (first one wins, in its stored place), then add new keys.
            d['value'] = [item for item in d['value']
                            if item['name'] not in never and not (item['name'] in seen or seen.add(item['name']))]
            d['value'] += [dict(name=name, details=True, writer=True) for name in sorted(found - seen - never)]
            for ii, value in enumerate(d['value']):
                value['index'] = ii
            yield _without_backrefs(d)


class PydProcedureTypeResultsTypeAssociation(PydAbstract):

    proceduretype: Annotated[str, RelationshipField(uselist=False)] = Field(default="NA")
    resultstype: Annotated[str, RelationshipField(uselist=False)] = Field(default="NA")
    parser_name: str = Field(default="DefaultResultsInfoParser", description="Parser class to use for this procedure/result pairing.")
    info_parser_name: str | None = Field(default=None, description="Override parser for the info/results summary block.")
    sample_parser_name: str | None = Field(default=None, description="Override parser for the sample-level results block.")
    writer_name: str = Field(default="DefaultResultsInfoWriter", description="Writer class to use for this procedure/result pairing.")
    info_writer_name: str | None = Field(default=None, description="Override writer for the info/results summary block.")
    sample_writer_name: str | None = Field(default=None, description="Override writer for the sample-level results block.")
    sheet_name: str = Field(default="Results", description="Sheet name used for this results set.")
    start_row: int = Field(default=1, description="Default row to begin writing parsing data.")
    always_used: bool = Field(default=True, description="Whether this results type is required for the procedure type.")
    saved_settings: dict = Field(default_factory=dict)
    parse_kwargs: dict = Field(default_factory=dict, description="Extra keyword args passed when creating the parser.")
    info_exclude_order: dict = Field(default_factory=dict)
    sample_exclude_order: dict = Field(default_factory=dict)
    required_fields: List[str] = Field(default_factory=list, description="Fields required to validate or parse this results type.")
    sort_order: int = Field(default=0, description="Ordering hint for display or processing.")

    _validate_na = field_validator("always_used", mode="before")(booleanize)


class PydProcedureType(PydAbstract):
    
    name: str = Field(default="NA", description="Name of this Procedure Type.")
    plate_columns: int = Field(default=0, description="If this uses a plate, this is the column count.")
    plate_rows: int = Field(default=0, description="If this uses a plate, this is the row count.")
    plate_cost: float = Field(default=0.00, description="Minimum cost of running a plate.")
    preceding_proceduretype: Annotated[str, RelationshipField(uselist=False)] = Field(default="NA", description="The procedure type this one is derived from.", repr=False)
    following_proceduretype: Annotated[List[str | dict], RelationshipField(uselist=True, clearable=True)] = Field(default_factory=list, description="Procedure types that can be derived from this one.", repr=False)
    procedure: Annotated[List[str | dict], RelationshipField(uselist=True)] = Field(default_factory=list, repr=False)
    submissiontype: Annotated[List[str | dict], RelationshipField(uselist=True)] = Field(default_factory=list, description="Submission Types using this type.", repr=False, validate_default=True)
    resultstype: Annotated[List[str | dict], RelationshipField(uselist=True)] = Field(default_factory=list, description="Results Types used by this type.", repr=False)
    equipmentrole: Annotated[List[str | dict], RelationshipField(uselist=True)] = Field(default_factory=list, description="Equipment roles used by this type.", repr=False)
    reagentrole: Annotated[List[str | dict | PydReagentRole], RelationshipField(uselist=True)] = Field(default_factory=list, description="Reagent roles used by this type.", repr=False)
    info_exclude_order: Annotated[List[dict], OrderInputField(ordered=True)] = Field(default_factory=list, description="Info fields to write on export", repr=False)
    sample_exclude_order: Annotated[List[dict], OrderInputField(ordered=True)] = Field(default_factory=list, description="Sample fields to write on export", repr=False)
    reagent_exclude_order: Annotated[List[dict], OrderInputField(ordered=True)] = Field(default_factory=list, description="Reagent fields to write on export", repr=False)
    equipment_exclude_order: Annotated[List[dict], OrderInputField(ordered=True)] = Field(default_factory=list, description="Equipment fields to write on export", repr=False)
    resultstype_info_exclude_order: Annotated[Dict[str, List[Dict]], OrderInputField(ordered=True)] = Field(default_factory=dict, description="Results info fields order to write.", repr=False)
    resultstype_sample_exclude_order: Annotated[Dict[str, List[Dict]], OrderInputField(ordered=True)] = Field(default_factory=dict, description="Results sample fields order to write.", repr=False)

    @field_validator("preceding_proceduretype", mode="before")
    @classmethod
    def validate_preceding(cls, value) -> str:
        if isinstance(value, dict):
            value = value.get("name")
        return value or "NA"

    def relationship_choices(self, field: str) -> List[str] | None:
        """
        Choices for the preceding / following selects: every other procedure type that wouldn't make a loop.
        NOTE: The base lookup finds the related class by field name and checks each candidate's `proceduretype`
        attribute, which works for neither of these fields (a ProcedureType linking to ProcedureTypes).
        """
        if field not in ("preceding_proceduretype", "following_proceduretype"):
            return super().relationship_choices(field)
        from backend.db.models import ProcedureType
        sql = self.sql_instance if not getattr(self, "new", False) else None
        blocked = {self.name}
        if sql is not None:
            blocked |= {pt.name for pt in (sql._downstream() if field == "preceding_proceduretype" else sql._upstream())}
        names = [pt.name for pt in ProcedureType.query() if pt.name not in blocked]
        if field == "preceding_proceduretype":
            return [""] + [name for name in names if name != self.preceding_proceduretype]
        return [name for name in names if name not in self.following_proceduretype]

    @field_validator("submissiontype", "resultstype", "equipmentrole", "reagentrole", mode="before")
    @classmethod
    def validate_lists(cls, value) -> List[str]:
        if value is None:
            return []
        return value

    @field_validator("submissiontype")
    @classmethod
    def validate_submissiontype(cls, value) -> List[str]:
        if not value:
            value = ["Default SubmissionType"]
        return value

    @field_validator("info_exclude_order")
    @classmethod
    def construct_ieo(cls, value):
        """
        sources of weo: sql database (or default PydProcedure Fields), all misc data keys in connected samples, 
        """
        if not value:
            from .concrete import PydProcedure
            keys = list(dict.fromkeys(list(PydProcedure.model_fields.keys())))
            value = [dict(name=k, details=True, writer=True, index=ii) for ii, k in enumerate(keys) if k not in ['sql_instance']]
        return value

    @field_validator("sample_exclude_order")
    @classmethod
    def construct_seo(cls, value):
        """
        sources of weo: sql database (or default PydClientSubmissionSampleAssociation and PydSample Fields), all misc data keys in connected samples, 
        """
        if not value:
            from .concrete import PydSample, PydProcedureSampleAssociation
            keys = list(dict.fromkeys(list(PydSample.model_fields.keys()) + list(PydProcedureSampleAssociation.model_fields.keys())))
            value = [dict(name=k, details=True, writer=True, index=ii) for ii, k in enumerate(keys) if k not in ['sql_instance']]
        return value

    @field_validator("reagent_exclude_order")
    @classmethod
    def construct_reo(cls, value):
        """
        sources of weo: sql database (or default PydProcedureReagentLotAssociation and PydSample Fields), all misc data keys in connected samples, 
        """
        if not value:
            from .concrete import PydReagentLot, PydProcedureReagentLotAssociation
            keys = list(dict.fromkeys(list(PydReagentLot.model_fields.keys()) + list(PydProcedureReagentLotAssociation.model_fields.keys())))
            value = [dict(name=k, details=True, writer=True, index=ii) for ii, k in enumerate(keys) if k not in ['sql_instance']]
        return value

    @field_validator("equipment_exclude_order")
    @classmethod
    def construct_eeo(cls, value):
        """
        sources of weo: sql database (or default PydProcedureReagentLotAssociation and PydSample Fields), all misc data keys in connected samples, 
        """
        if not value:
            from .concrete import PydEquipment, PydProcedureEquipmentAssociation
            keys = list(dict.fromkeys(list(PydEquipment.model_fields.keys()) + list(PydProcedureEquipmentAssociation.model_fields.keys())))
            value = [dict(name=k, details=True, writer=True, index=ii) for ii, k in enumerate(keys) if k not in ['sql_instance']]
        return value

    def remove_relationship(self, field: str, value: str):
        """
        Removes a relationship from a list field. (Overrides PydBaseClass method)
        The override is largely redundant as this is also handled in javascript,
        but this double-checks that the "Default SubmissionType" is not removed.

        :param field: Field name
        :type field: str
        :param value: The value to remove from the relationship.
        :type value: str
        """
        if field == "submissiontype" and value == "Default SubmissionType":
            logger.error("Cannot remove default submission type.")
            return
        super().remove_relationship(field=field, value=value)

    def load_resultstypeassoc_settings(self, resultstype: str | ResultsType, mode: ResultsMode = ResultsMode.PARSE) -> dict:
        """
        Gets the results settings for this procedure type and the given results type.

        :param resultstype: The ResultsType of interest.
        :type resultstype: str | ResultsType
        :param mode: The mode to retrieve settings for. Parse or Write.
        :type mode: ResultsMode.PARSE | ResultsMode.WRITE
        :return: a dictionary of settings keys and values.
        :rtype: dict
        """
        return self.sql_instance.load_resultstypeassoc_settings(resultstype=resultstype, mode=mode)

    def construct_plate_map(self, sample_dicts: List[PydProcedureSampleAssociation], creation:bool=True, vw_modifier:float=1.0) -> h.Element | h.VoidElement:
        """
        Constructs an html based plate map for procedure details.

        :param sample_dicts: List of procedure samples.
        :type sample_dicts: List[PydProcedureSampleAssociation]
        :param creation: Whether to create a new plate map.
        :type creation: bool
        :param vw_modifier: A modifier for the viewport width.
        :type vw_modifier: float
        :return: The constructed plate map.
        :rtype: h.Element | h.VoidElement
        """
        if self.plate_rows == 0 or self.plate_columns == 0:
            return h.br
        draggable = creation
        aspect_ratio = self.plate_columns / self.plate_rows
        sample_dicts = [item for item in self.pad_sample_dicts(sample_dicts=sample_dicts)]
        vw = round((-0.* len(sample_dicts)) + (12.2 * vw_modifier), 1)
        # NOTE: An overly complicated list comprehension create a list of sample locations
        # NOTE: next will return a blank cell if no value found for row/column
        # template = jinja_env.get_template("support/plate_map.html")
        plate = h.div(class_="plate", id="plate-container", data_rows=self.plate_rows, data_columns=self.plate_columns, style=f"grid-template-rows: repeat({self.plate_rows}, 1fr); aspect-ratio: { aspect_ratio };")[
            (h.div(class_=f"well {getattr(sample, "control_type", "")}", draggable="true" if draggable else None, data_sample=sample.sample_id or "")[
                h.a(style="font-size: 0.7em; text-align: center; word-wrap: break-word;", title=getattr(sample, "tooltip", None), class_="data-link sample", id=sample.sample_id)[sample.sample_id]
            ] for sample in sample_dicts)
        ]
        if not creation:
            return plate
        # NOTE: One header per column, above the plate: the arrows move that column one place (plate_map_js
        #  shift_columns), clicking the number selects the whole column (then drag it, or Alt+Left/Right).
        header = h.div(class_="plate-column-header", id="plate-column-header",
                        style=f"grid-template-columns: repeat({self.plate_columns}, 1fr);")[
            (h.div(class_="column-header", data_column=str(column))[
                h.button(type="button", class_="column-move", data_step="-1", title="Move column left",
                        disabled=column == 0)["\u25C0"],
                h.span(class_="column-label", title="Select column")[str(column + 1)],
                h.button(type="button", class_="column-move", data_step="1", title="Move column right",
                        disabled=column == self.plate_columns - 1)["\u25B6"],
            ] for column in range(self.plate_columns))
        ]
        return h.div(class_="plate-wrap")[header, plate]


    def pad_sample_dicts(self, sample_dicts: List[PydSample]) -> Generator[PydSample, None, None]:
        """
        Pads out a list of sample dicts to the length of an associated plate.
        
        :returns: Padded list of sample dicts, with empty samples for missing wells.
        :rtype: List[PydSample]
        """
        from backend.validators.pydant import PydSample
        for row, column in self.make_ranked_plate().values():
            sample = next((sample for sample in sample_dicts if sample.row == row and sample.column == column),
                          PydSample(sample_id="", row=row, column=column, enabled=False, background_color="white"))
            yield sample
        
        # return output
    
    def make_ranked_plate(self, direction: Literal["row", "col"] = "row") -> dict:
        """
        Creates a dictionary of rows and columns for an associated plate.

        :param direction: The direction to fill the plate. "row" fills left-to-right, then top-to-bottom. "col" fills top-to-bottom, then left-to-right.
        :type direction: Literal["row", "col"]
        :returns: Dictionary mapping ranks to (row, column) tuples.
        :rtype: dict
        """
        if direction == "row":
            matrix = nparray([[0 for yyy in range(1, self.plate_rows + 1)] for xxx in range(1, self.plate_columns + 1)])
        else:
            matrix = nparray([[0 for xxx in range(1, self.plate_columns + 1 )] for yyy in range(1, self.plate_rows + 1 )])
        return {iii: (item[0][1] + 1, item[0][0] + 1) for iii, item in enumerate(ndenumerate(matrix), start=1)}

    @property
    def allowed_result_methods(self) -> List[str]:
        """
        Gets the allowed result methods for this procedure type.

        :return: List of allowed result methods.
        :rtype: List[str]
        """
        return self.sql_instance.allowed_result_methods
    
    @property
    def preprocessing_methods(self):
        """
        Gets the preprocessing methods for this procedure type.

        :return: List of preprocessing methods.
        :rtype: List[str]
        """
        return self.sql_instance.preprocessing_methods
    
    def get_well_index(self, cell_id: str | None = None, row: int | None = None, column: int | None = None, direction: IndexDirection = IndexDirection.COL):
        """
        Finds the 1-based index of a cell.
        direction='col': Top-to-bottom, then left-to-right (A1, B1, C1...)
        direction='row': Left-to-right, then top-to-bottom (A1, A2, A3...)

        :param cell_id: The cell identifier (e.g., "A1"). If provided, row and column are ignored.
        :type cell_id: str | None
        :param row: The row index (1-based). Ignored if cell_id is provided.
        :type row: int | None
        :param column: The column index (1-based). Ignored if cell_id is provided.
        :type column: int | None
        :param direction: The direction to calculate the index. "row" for left-to-right, then top-to-bottom. "col" for top-to-bottom, then left-to-right.
        :type direction: IndexDirection
        :return: The 1-based index of the cell.
        :rtype: int
        """
        if row is None or column is None:
            if not cell_id:
                raise ValueError("Either cell_id or both row_idx and col_idx must be provided.")
            
            row, column = convert_well_to_row_column(cell_id)
        else:
            row -= 1
            column -= 1
        # Validation
        if row >= self.plate_rows or column >= self.plate_columns:
            raise IndexError(f"Indices ({row}, {column}) are outside the {self.plate_rows}x{self.plate_columns} grid.")
        if direction == IndexDirection.COL:
            # Vertical: (Columns passed * rows per column) + current row
            return (column * self.plate_rows) + (row + 1)
        else:
            # Horizontal: (Rows passed * columns per row) + current column
            return (row * self.plate_columns) + (column + 1)

    @property
    def form_dictionary(self) -> Generator[dict, None, None]:
        """
        Generates dictionaries to be used to fill jinja2 html form.

        :returns: Generator of Dict[field name, type name, value, tooltip text, excluded fields, sql object type name]
        :rtype: Generator[dict, None, None]
        """
        from backend.db.models import Procedure
        start_ = date.today() - timedelta(days=30)
        procedures = iterable_enforcer(Procedure.query(start_date=start_, proceduretype=self.name))
        # NOTE: query returns None when nothing matches (always, for a new procedure type), or one object.
        # if not isinstance(procedures, list):
        #     procedures = [procedures] if procedures else []
        
        for d in super().form_dictionary:
            match d['field']:
                case "info_exclude_order":
                    names = [item['name'] for item in d['value']]
                    procedures_items = [p for p in set(flatten_list([item.to_pydantic().raw_pydantic_dict.keys() for item in procedures])) if p not in names]
                    d['value'] += [dict(name=item, details=True, writer=True) for item in list(set(procedures_items))]
                    for ii, value in enumerate(d['value']):
                        value['index'] = ii
                case "sample_exclude_order":
                    names = [item['name'] for item in d['value']]
                    assoc = flatten_list([sub.proceduresampleassociation for sub in procedures])
                    procedures_items = [p for p in set(flatten_list([item.to_pydantic().raw_pydantic_dict.keys() for item in assoc])) if p not in names]
                    sample = flatten_list([sub.sample for sub in procedures])
                    procedures_items += [p for p in set(flatten_list([item.to_pydantic().raw_pydantic_dict.keys() for item in sample])) if p not in names]
                    d['value'] += [dict(name=item, details=True, writer=True) for item in list(set(procedures_items))]
                    for ii, value in enumerate(d['value']):
                        value['index'] = ii
                case "reagent_exclude_order":
                    names = [item['name'] for item in d['value']]
                    assoc = flatten_list([sub.procedurereagentlotassociation for sub in procedures])
                    procedures_items = [p for p in set(flatten_list([item.to_pydantic().raw_pydantic_dict.keys() for item in assoc])) if p not in names]
                    reagentlot = flatten_list([sub.reagentlot for sub in procedures])
                    procedures_items += [p for p in set(flatten_list([item.to_pydantic().raw_pydantic_dict.keys() for item in reagentlot])) if p not in names]
                    d['value'] += [dict(name=item, details=True, writer=True) for item in list(set(procedures_items))]
                    for ii, value in enumerate(d['value']):
                        value['index'] = ii
                case "equipment_exclude_order":
                    names = [item['name'] for item in d['value']]
                    assoc = flatten_list([sub.procedureequipmentassociation for sub in procedures])
                    procedures_items = [p for p in set(flatten_list([item.to_pydantic().raw_pydantic_dict.keys() for item in assoc])) if p not in names]
                    equipment = flatten_list([sub.equipment for sub in procedures])
                    procedures_items += [p for p in set(flatten_list([item.to_pydantic().raw_pydantic_dict.keys() for item in equipment])) if p not in names]
                    d['value'] += [dict(name=item, details=True, writer=True) for item in list(set(procedures_items))]
                    for ii, value in enumerate(d['value']):
                        value['index'] = ii
                case _:
                    pass
            yield _without_backrefs(d)


class PydProcedureTypeReagentRoleAssociation(PydAbstract):

    proceduretype: Annotated[str, RelationshipField(uselist=False)] = Field(default="NA")
    reagentrole: Annotated[str, RelationshipField(uselist=False)] = Field(default="NA")
    always_used: bool = Field(default=True, description="If true, this reagent role is always required for the procedure type.")
    last_used: str = Field(default="NA")
    multiselect: bool = Field(default=False, description="If true, multiple lots may be used in this reagent role.")

    @field_validator("last_used", mode="before")
    @classmethod
    def create_last_used(cls, value):
        if value is None:
            return "NA"
        return value
    
    @classproperty
    def aliases(cls) -> List[str]:
        """
        Gets the aliases for this class.

        :return: List of aliases.
        :rtype: List[str]
        """
        return super().aliases + ["reagentroleproceduretypeassociation"]
    

class PydProcedureTypeEquipmentRoleAssociation(PydAbstract):

    proceduretype: Annotated[str, RelationshipField(uselist=False)] = Field(default="NA")
    equipmentrole: Annotated[str, RelationshipField(uselist=False)] = Field(default="NA")
    always_used: bool = Field(default=True, description="If true, this equipment role is always required for the procedure type.")

    _validate_na = field_validator("always_used", mode="before")(booleanize)
    
    @classproperty
    def aliases(cls) -> List[str]:
        """
        Gets the aliases for this class.

        :return: List of aliases.
        :rtype: List[str]
        """
        return super().aliases + ["equipmentroleproceduretypeassociation"]


class PydEquipmentRoleEquipmentAssociation(PydAbstract):

    equipmentrole: Annotated[str, RelationshipField(uselist=False)] = Field(default="NA")
    equipment: Annotated[str, RelationshipField(uselist=False)] = Field(default="NA")
    process: Annotated[List[str | dict], RelationshipField(uselist=True)] = Field(default_factory=list, description="Processes using this equipment role-equipment association.")

    @classproperty
    def aliases(cls) -> List[str]:
        """
        Gets the aliases for this class.

        :return: List of aliases.
        :rtype: List[str]
        """
        return super().aliases + ["equipmentequipmentroleassociation"]


class PydReagentRoleReagentAssociation(PydAbstract):

    reagentrole: Annotated[str, RelationshipField(uselist=False)] = Field(default="NA") 
    reagent: Annotated[str, RelationshipField(uselist=False)] = Field(default="NA")
    ml_used_per_sample: float = Field(default=0.000, description="Amount of this reagent used per sample")

    @field_validator("ml_used_per_sample", mode="before")
    @classmethod
    def set_ml(cls, value):
        if value is None:
            value = 0.000
        return value

    @classproperty
    def aliases(cls) -> List[str]:
        """
        Gets the aliases for this class.

        :return: List of aliases.
        :rtype: List[str]
        """
        return super().aliases + ["reagentreagentroleassociation"]


__all__ = ["PydReagent", "PydTips", "PydReagentRole", "PydEquipmentRole", "PydProcess", "PydResultsType", "PydSubmissionType", 
           "PydProcedureType", "PydProcedureTypeResultsTypeAssociation", "PydProcedureTypeReagentRoleAssociation", "PydProcedureTypeEquipmentRoleAssociation", 
           "PydEquipmentRoleEquipmentAssociation", "PydReagentRoleReagentAssociation"]