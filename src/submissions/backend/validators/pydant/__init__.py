"""
Contains pydantic models and accompanying validators
"""
from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
from markupsafe import Markup
from webui.components import _plain
from re import sub as rsub
from json import dumps as jdumps
from inspect import signature, getmembers, getattr_static
from string import ascii_lowercase
from pydantic import BaseModel, Field, ValidationError, ValidationInfo, model_validator, ConfigDict, field_validator
from pydantic_core import core_schema
from pydantic.fields import FieldInfo
from datetime import date, datetime
from getpass import getuser
from typing import Any, Callable, Generator, List, Generic, Literal, TypeVar, Annotated, get_args, get_origin, ClassVar
from types import UnionType
from tools import classproperty, DotDict, convert_well_to_row_column, handle_keys, sort_dict_by_list
from backend.db import models
# NOTE: Below is necessary for test environment
from backend.db.models import BaseClass
from dateutil.parser import ParserError, parse
from sqlalchemy.orm import DeclarativeMeta
from sqlalchemy.orm.attributes import InstrumentedAttribute
from sqlalchemy.orm.collections import InstrumentedList
from sqlalchemy.ext.associationproxy import _AssociationList
from numpy import nan as npnan
from pandas import DataFrame, isna
import htpy as h
from webui.p_scripts.rich_tooltip_js import RICH_TOOLTIP_JS
from webui.p_scripts.details_page_js import DETAILS_PAGE_JS

T = TypeVar("T")

def _no_submissiontype_chooser(message: str):
    logger.error(f"No way to ask for a submission type ({message}); set one with set_submissiontype_chooser.")
    return None

# NOTE: How ClientSubmissionNamer asks for a submission type it couldn't work out.
# The web UI sets it via set_submissiontype_chooser (webui.submission_form).
submissiontype_chooser = _no_submissiontype_chooser  

class SourcedField(BaseModel, Generic[T]):
    """
    Wraps a field value with a flag recording whether the value was
    parsed from the source document (missing=False) or generated as a
    fallback default (missing=True).
 
    Replaces the ad-hoc  {value: ..., missing: bool}  dict pattern
    used throughout PydClientSubmission and PydRun.
 
    Usage
    -----
    # Construct directly
    sf = SourcedField(value="RSL-WW-20240101-1", missing=False)
 
    # Coerce from any raw input (str, scalar, existing dict, or None)
    sf = SourcedField.from_raw("RSL-WW-20240101-1")    # missing=False
    sf = SourcedField.from_raw(None)                   # missing=True
    sf = SourcedField.from_raw({"value": "x", "missing": False})
 
    # Unwrap
    sf.value     # "RSL-WW-20240101-1"
    sf.missing   # False
    """
 
    value: T | None = None
    missing: bool = True
 
    @classmethod
    def from_raw(cls, raw: Any, missing_if_none: bool = True) -> "SourcedField[T]":
        """
        Coerce a raw value into a SourcedField.
 
        Handles every input shape that currently exists in the codebase:
          - Already a SourcedField  → returned as-is
          - A {value, missing} dict → unpacked
          - None                    → SourcedField(value=None, missing=True)
          - Any scalar              → SourcedField(value=raw, missing=False)
        """
        if isinstance(raw, SourcedField):
            return raw
        if isinstance(raw, dict) and "value" in raw:
            return cls(value=raw.get("value"), missing=raw.get("missing", True))
        if raw is None:
            return cls(value=None, missing=missing_if_none)
        return cls(value=raw, missing=False)
    
    def get(self, attribute_name:str, default: Any | None=  None):
        """
        Gets the attribute value if it exists, otherwise returns the default value.

        :param attribute_name (str): The name of the attribute to retrieve.
        :type attribute_name: str
        :param default (Any | None): The default value to return if the attribute does not exist. Defaults to None.
        :type default: Any | None
        :returns: The value of the attribute if it exists, otherwise the default value.
        :rtype: Any
        """
        try:
            value = self.__getattribute__(attribute_name)
        except AttributeError:
            value = default
        return value
 
    def __repr__(self) -> str:
        flag = "~" if self.missing else ""
        return f"SourcedField({flag}{self.value!r})"
 
# ─────────────────────────────────────────────────────────────────────────────
# Shared coercion helpers used by both PydClientSubmission and PydRun.
# These go at module level in pydant/__init__.py, just below SourcedField.
#
# Each helper takes a raw input and returns a SourcedField with the
# value coerced to the expected Python type.
# ─────────────────────────────────────────────────────────────────────────────
 
def _coerce_str_field(raw: Any) -> SourcedField[str]:
    """
    Coerce a raw value to SourcedField[str].
 
    Replaces:
      enforce_value()            on submissiontype / clientlab / contact
      enforce_submitter_plate_id() on submitter_plate_id
      enforce_submission_category_id() on submission_category
      str_to_dict()              on cost_centre
      rescue_rsl_number()        on rsl_plate_number
      rescue_signed_by()         on signed_by
    """
    if isinstance(raw, SourcedField):
        return raw
    if isinstance(raw, dict) and "value" in raw:
        return SourcedField(value=str(raw["value"]) if raw["value"] is not None else None,
                            missing=raw.get("missing", True))
    if raw is None:
        return SourcedField(value=None, missing=True)
    return SourcedField(value=str(raw), missing=False)
 
 
def _coerce_datetime_field(raw: Any, fallback: datetime | None = None) -> SourcedField[datetime]:
    """
    Coerce a raw value to SourcedField[datetime].
 
    Replaces:
      enforce_submitted_date()          (mode="before")
      rescue_date()                     (mode="after")  — both on submitted_date
      rescue_start_date()               (mode="before") — on started_date
      rescue_completed_date()           (mode="before") — on completed_date
      strip_started_datetime_string()   (mode="after")  — on started_date
      strip_completed_datetime_string() (mode="after")  — on completed_date
 
    The RSL-plate-number suffix stripping (r"(_|-)\\d(R\\d)?$") that lives
    inside strip_started_datetime_string is preserved here via the regex
    pre-clean step.
    """
    if isinstance(raw, SourcedField):
        # If already a SourcedField, just ensure the inner value is a datetime.
        raw = SourcedField.from_raw(raw)
        raw_value = raw.value
        was_missing = raw.missing
    elif isinstance(raw, dict) and "value" in raw:
        raw_value = raw["value"]
        was_missing = raw.get("missing", True)
    else:
        raw_value = raw
        was_missing = raw is None
 
    coerced: datetime | None = None
 
    match raw_value:
        case datetime():
            coerced = raw_value
        case date():
            coerced = datetime.combine(raw_value, datetime.now().time())
        case int():
            # Excel ordinal date
            coerced = datetime.fromordinal(datetime(1900, 1, 1).toordinal() + raw_value - 2)
        case str():
            # Strip RSL plate suffix before parsing (e.g. "2024-01-01-1" → "2024-01-01")
            cleaned = rsub(r"(_|-)\d(R\d)?$", "", raw_value)
            for attempt in (cleaned, cleaned.replace("-", "")):
                try:
                    coerced = parse(attempt)
                    was_missing = True   # derived from string, treat as generated
                    break
                except (ParserError, ValueError):
                    continue
        case None:
            pass
        case _:
            logger.warning(f"_coerce_datetime_field: unmatched type {type(raw_value)!r}")
 
    if coerced is None:
        coerced = fallback
        was_missing = True
 
    return SourcedField(value=coerced, missing=was_missing)
 
 
def _coerce_int_field(raw: Any) -> SourcedField[int]:
    """
    Coerce a raw value to SourcedField[int].
 
    Replaces:
      enforce_sample_count()  (mode="before") — wraps into dict
      enforce_integer()       (mode="after")  — coerces value to int
      rescue_run_cost()                       — on run_cost (float variant)
    """
    if isinstance(raw, SourcedField):
        inner = raw.value
        missing = raw.missing
    elif isinstance(raw, dict) and "value" in raw:
        inner = raw["value"]
        missing = raw.get("missing", True)
    elif raw is None:
        return SourcedField(value=0, missing=True)
    else:
        inner = raw
        missing = False
    if not inner:
        inner = 0
    try:
        inner = int(inner)
    except (ValueError, TypeError) as e:
        raise TypeError(f"Expected integer, got {inner!r}: {e}") from e 
    return SourcedField(value=inner, missing=missing)


def _field_annotation_accepts_sourcedfield(field_info: FieldInfo) -> bool:
    """
    Determine whether a Pydantic FieldInfo's annotation allows SourcedField.
    This is used to decide whether to unwrap a SourcedField before passing it
    to the field's validators.

    :param field_info (FieldInfo): The Pydantic FieldInfo to check.
    :type field_info: FieldInfo
    :returns: True if the field's annotation allows SourcedField, False otherwise.
    :rtype: bool
    """
    annotation = field_info.annotation
    if isinstance(annotation, type) and issubclass(annotation, SourcedField):
        return True
    origin = get_origin(annotation)
    if origin is Annotated:
        annotation = get_args(annotation)[0]
        origin = get_origin(annotation)
    if annotation is SourcedField or origin is SourcedField:
        return True
    if isinstance(annotation, type) and issubclass(annotation, SourcedField):
        return True
    return False


class RelationshipField:
    """
    Marker placed in Annotated[..., RelationshipField()] to tag a Pydantic
    field as representing a SQLAlchemy relationship rather than a column.
 
    Optional `uselist` mirrors the SQLAlchemy relationship parameter:
      uselist=True  → one-to-many  (the field is a list)
      uselist=False → many-to-one / one-to-one  (the field is a scalar)
 
    Usage
    -----
    from typing import Annotated
    from pydantic import Field
 
    class PydReagent(PydAbstract):
        reagentrole: Annotated[PydReagentRole | None, RelationshipField(uselist=False)] = Field(default=None)
        reagentlot:  Annotated[List[PydReagentLot], RelationshipField(uselist=True)]    = Field(default_factory=list)
    """
 
    def __init__(self, uselist: bool = True):
        self.uselist = uselist
 
    def __repr__(self) -> str:
        return f"RelationshipField(uselist={self.uselist})"


class ComputedInputField:
    """
    Marker placed in Annotated[..., ComputedInputField()] to tag a Pydantic
    field as computed for input.
 
    Usage
    -----
    from typing import Annotated
    from pydantic import Field
 
    class PydReagent(PydAbstract):
        reagentrole: Annotated[PydReagentRole | None, ComputedInputField()] = Field(default=None)
    """
 
    def __init__(self, computed: bool = True):
        self.computed = computed

    def __repr__(self) -> str:
        return f"ComputedInputField(computed={self.computed})"


class OrderInputField:
    """
    Marker placed in Annotated[..., OrderInputField()] to tag a Pydantic
    field as an ordering dictionary (not to be confused with an OrderedDict)
    """

    def __init__(self, ordered: bool = True):
        self.ordered = ordered

    def __repr__(self) -> str:
        return f"OrderInputField(ordered={self.ordered})"


def _get_relationship_marker(field_info: FieldInfo) -> RelationshipField | None:
    """
    Return the RelationshipField marker from a FieldInfo's Annotated metadata,
    or None if the field is not tagged as a relationship.
 
    Works with both forms:
      Annotated[SomeType, RelationshipField()]
      Annotated[SomeType | None, RelationshipField()]
    """
    annotation = field_info.annotation
    # Unwrap Optional / Union to find the Annotated layer
    if get_origin(annotation) is Annotated:
        for meta in get_args(annotation)[1:]:
            if isinstance(meta, RelationshipField):
                return meta
    # Also check metadata stored directly on the FieldInfo (Pydantic v2
    # moves Annotated extras into field_info.metadata)
    for meta in (*get_args(annotation)[1:], *field_info.metadata):
        if isinstance(meta, RelationshipField):
            return meta
        if meta is RelationshipField:                 # someone forgot the ()
            logger.warning("RelationshipField used as a bare class; treating as RelationshipField(). Add the parentheses.")
            return RelationshipField()
    return None

def is_backref_key(name: str) -> bool:
    """
    True for relationship back-reference names (e.g. procedurereagentlotassociation, sampleclientsubmissionassociation).
    They hold other objects, never data, so they're never a table column or an order-list choice. (Some reached a
    table through old misc_info and couldn't be unticked: the manager only offered recent keys.)
    """
    return isinstance(name, str) and name.lower().endswith("association")

def _get_order_marker(field_info: FieldInfo) -> OrderInputField | None:
    """
    Return the OrderInputField marker from a FieldInfo's Annotated metadata, or None if the field isn't tagged.
    Pydantic v2 moves Annotated extras into field_info.metadata.
    """
    annotation = field_info.annotation
    annotated = get_args(annotation)[1:] if get_origin(annotation) is Annotated else ()
    for meta in (*annotated, *field_info.metadata):
        if isinstance(meta, OrderInputField):
            return meta
        if meta is OrderInputField:                 # someone forgot the ()
            logger.warning("OrderInputField used as a bare class; treating as OrderInputField(). Add the parentheses.")
            return OrderInputField()
    return None


class PydBaseClass(BaseModel):

    model_config = ConfigDict(
        extra="allow",
        arbitrary_types_allowed=True,
        validate_assignment=True,
        json_schema_extra= {
            "key_value_order": [],
            "excluded": ["excluded", "sql_instance", "_sql_instance", "new"],
            "renderclass": "details"
        }
    )

    @field_validator("sql_instance", mode="before")
    @classmethod
    def validate_sql_instance(cls, value):
        # Accept an existing instance; do not create one speculatively.
        if value is not None and not isinstance(value, BaseClass):
            logger.warning(f"sql_instance for {cls.__name__} is not a BaseClass; ignoring.")
            return None
        return value

    def __repr_args__(self) -> core_schema.ReprArgs:
        # Get the default repr arguments first
        # This iterates over defined fields and computed fields
        args = super().__repr_args__()
        # Filter out any arguments that correspond to extra fields
        # The 'name' attribute of ReprArgsElement is the field name
        extra_fields = getattr(self, '__pydantic_extra__', {})
        return [arg for arg in args if arg[0] not in extra_fields]

    sql_instance: BaseClass | None = Field(default=None, validate_default=True, repr=False)
    new: bool = Field(default=True, repr=False, validate_default=True)
    
    def __str__(self) -> str:
        return self.__repr__()

    @classproperty
    def aliases(cls) -> List[str]:
        """
        Gets other names this class may be known by, for lookup purposes.
        """
        return [cls.__name__.replace("Pyd", "").lower()]

    @classproperty
    def _sql_name(cls) -> str:
        """
        Gets the name of the corresponding SQLAlchemy class, for lookup purposes.
        """
        return cls.__name__.replace("Pyd", "")

    @classproperty
    def _sql_class(cls) -> models.BaseClass:
        # Lazy import here to reduce the chance of circular-import issues
        # (models may import pydant elsewhere during package import).
        try:
            return getattr(models, cls._sql_name)
        except AttributeError as e:
            # Provide a clearer error message listing available top-level
            # model names to help debugging name mismatches / import order.
            available = [n for n in dir(models) if not n.startswith("_")]
            raise AttributeError(
                f"SQL model '{cls._sql_name}' not found on backend.db.models. "
                f"Available top-level attributes: {available}") from e
        
    @field_validator("sql_instance", mode="before")
    @classmethod
    def generate_blank_sql_instance(cls, value):
        if value is None:
            value = cls._sql_class()
        return value
    
    @field_validator('*', mode="before")
    @classmethod
    def use_default_if_none(cls, v, info: ValidationInfo):
        # If the incoming value is a SourcedField and the target field does not
        # itself expect a SourcedField, unwrap it before any further validators.
        if isinstance(v, SourcedField):
            field = cls.model_fields.get(info.field_name)
            if field and not _field_annotation_accepts_sourcedfield(field):
                return v.value

        # Skip validation for specific fields
        if info.field_name in {"sql_instance"}:
            return v
        if v is None:
            # Dynamically fetch the default value for the field being validated
            field = cls.model_fields.get(info.field_name)
            if field and field.default is not ...: # Check if a default exists
                return field.get_default()
        return v

    @model_validator(mode="before")
    @classmethod
    def _drop_orm_internal_keys(cls, data):
        """Keep declared fields and legitimate extras; drop SQLAlchemy/private internals
        (association-proxy caches, instance state) so they never enter model_extra."""
        if not isinstance(data, dict):
            return data
        fields = cls.model_fields
        cleaned = {}
        for k, v in data.items():
            if k in fields:                       # never drop a real field
                cleaned[k] = v
            elif isinstance(k, str) and (
                k.startswith("_")                 # dunder / SQLAlchemy private
                or "AssociationProxy" in k
                or "sa_instance_state" in k
            ):
                continue
            else:
                cleaned[k] = v
        return cleaned

    @model_validator(mode="before")
    @classmethod
    def prevalidate(cls, data: dict) -> dict:
        """Strip leading underscores from keys that correspond to SQLAlchemy attributes."""
        if not isinstance(data, dict):
            return data
        # Use sql_inspect to include inherited attributes
        try:
            from sqlalchemy import inspect as sql_inspect
            mapper = sql_inspect(cls._sql_class)
            sql_field_names = {attr.key for attr in mapper.column_attrs} | \
                            {rel.key for rel in mapper.relationships}
        except Exception:
            sql_field_names = set()
        output = {}
        for key, value in data.items():
            stripped = key.lstrip("_")   # strip leading underscores only
            if stripped in sql_field_names and key != stripped:
                output[stripped] = value
            else:
                output[key] = value
        return output

    @model_validator(mode='after')
    def validate_model(self):
        for key, value in self.model_extra.items():
            if key in self._sql_class.timestamps:
                if isinstance(value, str):
                    # Before: self.__setattr__(key, ...)
                    object.__setattr__(self, key, datetime.strptime(value, "%Y-%m-%d"))
            if key == "row" and isinstance(value, str):
                if value.lower() in ascii_lowercase[0:8]:
                    try:
                        value, _ = convert_well_to_row_column(value)
                    except KeyError:
                        pass
                object.__setattr__(self, key, value)
        return self
    
    @model_validator(mode="after")
    def _mark_existing(self):
        inst = self.sql_instance
        if inst is not None and getattr(inst, "id", None) is not None and self.new:
            object.__setattr__(self, "new", False)   # bypass validate_assignment to avoid recursion
        return self

    @classmethod
    def parse_sourcefield_or_dict(cls, value):
        if isinstance(value, SourcedField):
            return value.value
        elif isinstance(value, dict):
            return value.get("value", value)
        return value

    def filter_field(self, key: str | None, value: Any | None = None) -> Any:
        """
        Attempts to get value from field dictionary

        :param key: name of the field of interest.
        :param value: Pre-found value waiting to be parsed.
        :returns: Value found.
        """
        if value is None and key is not None:
            value = getattr(self, key)
        value = self.parse_sourcefield_or_dict(value)
        return value

    @staticmethod
    def _is_procedure_ref_key(key: str) -> bool:
        """
        True for keys that carry Procedure objects or procedure-side association
        objects (e.g. ``procedure``, ``equipmentprocedureassociation``,
        ``procedurereagentlotassociation``). ProcedureType-side associations
        (``proceduretype…association``) are deliberately kept.
        """
        kl = key.lower()
        if kl in ("procedure", "procedures"):
            return True
        return ("procedure" in kl and "association" in kl
                and not kl.startswith("proceduretype"))

    @classmethod
    def _strip_procedure_refs(cls, obj):
        """Recursively drop procedure / procedure-association keys from a dict tree."""
        if isinstance(obj, dict):
            return {k: cls._strip_procedure_refs(v)
                    for k, v in obj.items() if not cls._is_procedure_ref_key(k)}
        if isinstance(obj, list):
            return [cls._strip_procedure_refs(item) for item in obj]
        return obj

    # def raw_dict_expand_fields(self, fields: List[str | dict] | dict | str, include_procedures: bool = False, **kwargs) -> dict:
    #     """
    #     Expands fields in the improved dict for use in forms.

    #     Args:
    #         fields (List[str] | List[dict]): List[str] is a flat expansion, List[dict] expands recursively.

    #     Returns:
    #         dict: Expanded dictionary.
    #     """
    #     # Allow callers to pass a single dict or string instead of a list
    #     if isinstance(fields, dict):
    #         fields = [fields]
    #     elif isinstance(fields, str):
    #         fields = [fields]
    #     if len(fields) == 0:
    #         fields = self.raw_pydantic_dict.keys()
    #     dict_ = self.raw_pydantic_dict
    #     for field in fields:
    #         match field:
    #             case str():
    #                 key = field
    #                 try:
    #                     value = getattr(self.sql_instance, key)
    #                 except AttributeError as e:
    #                     logger.exception(f"Skipping {key} in {self.sql_instance} due to {e}")
    #                     continue
    #                 match value:
    #                     case InstrumentedAttribute():
    #                         output = self.filter_field(key)   # or self.filter_field(key)
    #                     case _AssociationList():
    #                         output = []
    #                         for item in value.col:
    #                             dicto: dict = item.to_pydantic().improved_dict
    #                             target = getattr(item, key)
    #                             new = target.to_pydantic().improved_dict
    #                             new.update({k:v for k, v in dicto.items() if k !="name"})
    #                             if new['name'] not in [thing['name'] for thing in output]:
    #                                 output.append(new)
    #                     case InstrumentedList():
    #                         output = [item.to_pydantic().improved_dict for item in value]
    #                     case _ if issubclass(value.__class__, models.BaseClass):
    #                         output = value.to_pydantic().improved_dict
    #                     case _:
    #                         logger.warning(f"Got unmatched type for {field} during expand_fields: {value.__class__.__name__}")
    #                         continue
    #             case dict():
    #                 key = list(field.keys())[0]
    #                 new_fields = list(field.values())[0]
    #                 value = getattr(self.sql_instance, key)
    #                 match value:
    #                     case _AssociationList():
    #                         output = [item.to_pydantic().raw_dict_expand_fields(new_fields, **kwargs) for item in value]
    #                     case InstrumentedList():
    #                         output = [item.to_pydantic().raw_dict_expand_fields(new_fields, **kwargs) for item in value]
    #                     case _ if issubclass(value.__class__, models.BaseClass):
    #                         output = value.to_pydantic().raw_dict_expand_fields(new_fields, **kwargs)
    #                     case _:
    #                         logger.warning(f"Got unmatched type during expand_fields: {value.__class__.__name__}")
    #                         continue
    #             case _:
    #                 continue
    #         dict_[key] = output
    #     if not include_procedures:
    #         return self._strip_procedure_refs(dict_)
    #     # return sort_dict_by_list(dict_, self.class_config.key_value_order)
    #     return get_prioritized_dict_prefix(dict_, self.class_config.key_value_order)

    @property
    def raw_pydantic_dict(self) -> dict:
        """
        Adds model_extra to fields.

        :returns: This instance as a dictionary with extras added.
        :rtype: dict
        """
        fields = list(self.__class__.model_fields.keys()) + list(self.model_extra.keys())
        # NOTE: filter_field Gets values from this object directly.
        output = {k: self.filter_field(k) for k in fields}
        if "misc_info" in output.keys():
            iterator = output['misc_info'] or {}
            for k, v in iterator.items():
                if "sql_instance" in k:
                    continue
                if k.count("_") > 4:
                    continue
                if k not in output.keys():
                    output[k] = v
            del output['misc_info']
        if "name" not in output.keys():
            try:
                output['name'] = self.sql_instance.name
            except AttributeError:
                logger.error(f"Cannot set name for {self.__class__.__name__}")
        return output

    def info_fields(self) -> dict:
        """
        Every field this object can show, raw keys and values: raw_pydantic_dict plus the linked object's fields
        (export_link), less the model's `excluded` list, bookkeeping and back-references. The type's lists are NOT
        applied here, so the manager's order lists can offer every field, ticked or not.
        """
        model_excluded = set(self.model_config.get('json_schema_extra', {}).get('excluded', []))
        skip = model_excluded | {"sql_instance", "new", "excluded"}
        record = {k: v for k, v in self.raw_pydantic_dict.items() if k not in skip and not is_backref_key(k)}
        if hasattr(self, "_linked_object"):
            linked = self._linked_object(self.raw_pydantic_dict)
            if linked is not None:
                missing = [k for k in linked.pydantic_model().model_fields if k not in record and k not in skip]
                if missing:
                    linked_pyd = linked.to_pydantic()
                    for k in missing:
                        record[k] = linked_pyd.filter_field(k)
                for k, v in (linked.misc_info or {}).items():
                    if k not in record and k not in skip and not k.startswith("_") and "sql_instance" not in k:
                        record[k] = v
        return record

    def _stored_list(self, name: str, caller: Literal["details", "writer"] = "details") -> list:
        try:
            func: Callable = getattr(self, name)
            if func:
                return func(caller)
            else:
                return []
        except AttributeError:
            return []

    def info_dict(self, caller: Literal["details", "writer"] = "details",
                    exclude: List[str] | None = None, order: List[str] | None = None) -> dict:
        """
        This object's output, finished: info_fields less the type's info_exclude and `exclude`, in `order` (else
        the type's info_order, else class_config.key_value_order), keys through handle_keys and values through
        handle_results for caller. "details": Markup / htpy-safe. "writer": plain values for Excel.
        exclude / order are the PARENT's lists when this object is a table row (e.g. Procedure.reagent_exclude).
        """
        excluded = set(self._stored_list('info_exclude', caller)) | set(exclude or [])
        order = list(order or []) or self._stored_list('info_order', caller) \
            or list(getattr(self.class_config, "key_value_order", []) or [])
        kept = {k: v for k, v in self.info_fields().items() if k not in excluded}
        return {self.handle_keys(k, caller=caller): self.handle_results(v, caller=caller)
                for k, v in sort_dict_by_list(kept, order).items()}

    @staticmethod
    def comment_text(comments) -> str:
        """
        Comments as plain lines, "user (time): text", for the export (the details page lays them out itself).
        """
        if isinstance(comments, SourcedField):
            comments = comments.value
        lines = []
        for comment in comments or []:
            if isinstance(comment, dict):
                if "missing" in comment.keys():
                    if comment.get('value', None) is None:
                        continue
                    comment['text'] = comment.get('value', "")
                    comment['time'] = datetime.now()
                    comment['user'] = getuser()
                time = comment.get("time")
                if isinstance(time, str):
                    # NOTE: Stored as an ISO string with microseconds; parsed so it's shown to the minute.
                    try:
                        time = datetime.fromisoformat(time)
                    except ValueError:
                        pass
                # NOTE: Not handle_results: with html=False it drops the time of day.
                time = time.strftime("%Y-%m-%d %H:%M") if isinstance(time, datetime) else str(time or "")
                lines.append(f"{comment.get('user', '')} ({time}): {comment.get('text', '')}")
            else:
                lines.append(str(comment))
        return "\n".join(lines)

    @property
    def _sql_lookup_kwargs(self) -> dict:
        """
        Scalar kwargs used to find-or-create this object's SQL row.

        Two rules keep the lookup safe:

        1. Only values usable as a scalar equality filter survive. Unresolved
        relationship values (PydBaseClass instances), collections (uselist
        relationships) and dicts are dropped. A `query` override that does
        `cls.<relationship> == <value>` raises "Mapped instance expected for
        relationship comparison" the moment <value> is a raw Pydantic object /
        str / dict instead of a mapped instance. Relationships are wired
        separately by to_sql()'s relationship loop, so they never need to take
        part in the lookup. SourcedField values are unwrapped first.

        2. Junction / association tables identify a row by their composite FK tuple,
        not by any scalar. There is no meaningful scalar lookup for them, so we
        return {} and let query_or_create create a fresh row whose FK tuple is
        then populated by relationship wiring. This prevents a partial match
        (e.g. role-name only) from silently re-binding an existing association
        onto a different parent.
        """
        sig = signature(self._sql_class.query).parameters
        candidates = {
            name for name in sig
            if not name.startswith("_")
            and name not in ("limit", "kwargs")
            and name in dir(self)
        }

        result = {}
        for name in candidates:
            value = getattr(self, name)
            if isinstance(value, SourcedField):
                value = value.value                      # unwrap before inspecting
            if value is None:
                continue
            if isinstance(value, PydBaseClass):
                continue                                 # unresolved relationship object
            if isinstance(value, (list, tuple, set, dict)):
                continue                                 # uselist relationship / serialized blob
            result[name] = value
        # Composite-key (junction) tables have no scalar identity → always create.
        try:
            if len(self._sql_class.__table__.primary_key.columns) > 1:
                return {}
        except AttributeError:
            pass

        return result
    # NOTE: model_extra keys that are display or derived values set while building pages and forms (e.g. a plate-map
    #  well's tooltip), not data. They're never written to misc_info: stored there, improved_dict brought them back as
    #  fields, the manager's order lists offered them, and saving a procedure wrote one into every sample association.
    transient_extras: ClassVar[frozenset] = frozenset({"tooltip"})

    def stored_extras(self) -> dict:
        """
        model_extra less transient_extras: what to_sql stores as misc_info.
        """
        return {key: value for key, value in (self.model_extra or {}).items() if key not in self.transient_extras}
    
    def to_sql(self, update: bool = True):
        # Only resolve sql_instance once. If this instance was already resolved
        # by a prior to_sql() call (self.new=False), reuse it instead of
        # re-running query_or_create, which would overwrite sql_instance and
        # break callers that are mid-execution (e.g. circular PRLA -> Procedure refs).
        from sqlalchemy.ext.hybrid import hybrid_property
        from sqlalchemy.orm.properties import ColumnProperty
        if self.new:
            instance, _ = self._sql_class.query_or_create(**self._sql_lookup_kwargs)
            self.sql_instance = instance
            self.new = False          # mark as resolved
            self.sql_instance.misc_info = self.stored_extras()
        if not update:
            return self.sql_instance
        rel_fields   = self.__class__._relationship_fields   # {name: RelationshipField}
        # As of here, sql_instance.run is None, but the pydantic run is correct
        col_fields   = self.__class__._column_fields         # [name, ...]
        improved     = self.raw_pydantic_dict
         # ── Column fields ────────────────────────────────────────────────────
        for k in col_fields:
            v = improved.get(k)
            class_attr = getattr_static(self._sql_class, k, None)
            if class_attr is None:
                continue
            if isinstance(class_attr, hybrid_property):
                # NOTE: Ordering fields (OrderInputField) are stored through a hybrid's setter, so write those;
                # skip every other hybrid as before. The list's position is the order, so renumber index from it.
                if _get_order_marker(self.__class__.model_fields[k]) is not None and class_attr.fset is not None:
                    # NOTE: Read the field itself, not improved_dict: filter_field turns any dict without a 'value'
                    #  key into None, which dropped the per-results-type lists ({results type: [items]}).
                    v = getattr(self, k, None)
                    if v is None:
                        continue
                    if isinstance(v, dict):
                        v = {key: [dict(item, index=ii) for ii, item in enumerate(items or [])] for key, items in v.items()}
                    else:
                        v = [dict(item, index=ii) for ii, item in enumerate(v)]
                    if getattr(self.sql_instance, k) != v:
                        setattr(self.sql_instance, k, v)
                continue
            if v is None:
                continue
            if hasattr(class_attr, "property"):
                class_attr = class_attr.property
            match class_attr:
                case ColumnProperty():
                    if getattr(self.sql_instance, k) != v:
                        try:
                            setattr(self.sql_instance, k, v)
                        except AttributeError as e:
                            logger.exception(f"Could not set {k} on {self.sql_instance}: {e}")
                case _:
                    pass
        # ── Relationship fields ───────────────────────────────────────────────
        # Subclasses previously overrode to_sql() solely to add these lines.
        # With the tag, the base class handles them, and overrides are only
        # needed for genuinely bespoke logic.
        for k, marker in rel_fields.items():
            v = getattr(self, k, None)
            if v is None:
                continue
            if marker.uselist and isinstance(v, list) and len(v) == 0:
                # Preserve the "don't clear existing associations" guard
                continue
            try:
                setattr(self.sql_instance, k, v)
            except Exception as e:
                logger.exception(f"Could not set relationship {k} on {self.sql_instance}: {e}")
        return self.sql_instance
 
 
# ─────────────────────────────────────────────────────────────────────────────

    
    @property
    def fields(self) -> list:
        """
        Retrieves list of field names.

        :returns: List of field names.
        """
        output = []
        for k, v in self.raw_pydantic_dict.items():
            match v:
                case str() | int() | float() | datetime() | date():
                    pass
                case dict():
                    pass
                case list():
                    pass
                case _ if issubclass(v.__class__, PydBaseClass):
                    pass
                case _:
                    continue
            output.append(k)
        return list(set(output))
    
    @classproperty
    def described_fields(cls) -> List[str]:
        """
        Gets all fields that have a description.

        :returns: List of field names.
        :rtype: List[str]
        """
        return [k for k, v in cls.model_fields.items() if v.description]
    
    @classproperty
    def sql_classes(cls) -> List[str]:
        """
        Gets all fields associated with sqlalchemy objects.

        :returns: List of lowercase object names.
        :rtype: List[str]
        """
        return [class_[0].lower() for class_ in getmembers(models) if isinstance(class_[1], DeclarativeMeta) and issubclass(class_[1], models.BaseClass)]
    
    @classmethod
    def determine_field_type(cls, field: str, is_new: bool = False) -> str | None:
        """
        Determines which type of field to use in the form.

        :param field: Field name
        :type field: str
        :param is_new: Whether the field is new
        :type is_new: bool
        :returns: Type name
        :rtype: str | None
        """        
        # NOTE: Dict-valued ordering fields ({key: [items]}, e.g. ProcedureType.resultstype_info_exclude_order) aren't
        #  drawn in the generic form: they're edited per key (ManagerForm.get_results_order_form). Skip them before
        #  touching the SQL class: reading their hybrid there runs its instance getter on the class, which raises
        #  NotImplementedError (and was logged as an error on every form).
        field_info = cls.model_fields.get(field)
        if field_info is not None and _get_order_marker(field_info) is not None \
                and get_origin(field_info.annotation) is dict:
            return None
        try:
            type_ = getattr(cls._sql_class, field.lower().strip("_"))
        except AttributeError:
            return
        except NotImplementedError as e:
            logger.exception(f"Not implemented error getting {field} from {cls.__name__}: {e}")
            return
        type_name = type_.__class__.__name__
        match type_name:
            case "hybrid_propertyProxy":
                # NOTE: A hybrid whose class-level expression is a plain column has .property; one with a custom
                # @expression (e.g. Tips.cost_per_tip, which returns a CASE) doesn't, so use its backing column.
                key = getattr(getattr(type_, "property", None), "key", None)
                found = None
                for candidate in ([key] if key else []) + [f"_{field}"]:
                    found = getattr(cls._sql_class, candidate, None)
                    if found is not None:
                        break
                if found is None:
                    logger.warning(f"No backing column for hybrid {field} on {cls._sql_class.__name__}; using the hybrid itself.")
                    found = type_
                type_ = found
                type_name = type_.__class__.__name__
                if type_name == "InstrumentedAttribute":
                    try:
                        field_info = cls.model_fields[field]
                    except KeyError:
                        return "Skipped"
                    if field_info.metadata:
                        type_name = field_info.metadata[0].__class__.__name__.replace("Field", "")
                        if getattr(field_info.metadata[0], "uselist", False):
                            type_name = type_name + "List"
                        else:
                            type_name = type_name + "Scalar"
                        return type_name
                    annotation = field_info.annotation
                    if isinstance(annotation, UnionType):
                        type_name = annotation.__args__[0].__name__
                    else:
                        # Try to get any field annotations as custom field type
                        try:
                            type_name = annotation.__name__
                        except AttributeError:
                            logger.error(f"Could not determine type name for field {field} on {cls.__name__} {cls.model_fields[field].annotation}")
                            type_name = "Skipped"
                        except KeyError:
                            type_name = "Skipped"
                if type_name == "ObjectAssociationProxyInstance":
                    if is_new:
                        logger.warning(f"AssociationProxyInstance field {field} on {cls.__name__} is being treated as Skipped for new instance.")
                        type_name = "Skipped"
            case "ObjectAssociationProxyInstance":
                if is_new:
                    logger.warning(f"AssociationProxyInstance field {field} on {cls.__name__} is being treated as Skipped for new instance.")
                    type_name = "Skipped"
            case "InstrumentedAttribute":
                try:
                    IA = cls.model_fields[field].annotation
                except KeyError:
                    return "Skipped"
                if isinstance(IA, UnionType):
                    IA = IA.__args__[0]
                try:
                    type_name = IA.__name__
                except AttributeError:
                    logger.warning(f"Could not determine type name for field {field} on {cls.__name__} with annotation {cls.model_fields[field].annotation}")
                    type_name = "Skipped"
            case _:
                logger.warning(f"Got unmatched type: {type_name} for field {field}.")
        return type_name
    
    # This should remain before the form_dictionary
    def _compute_excluded_items(self, field: str) -> List[str]:
        """
        Determines which sub-items are to be excluded from a form dictionary.

        :param field: Name of field to be considered.
        :type field: str
        :returns: List of sub-items.
        :rtype: List[str]

        """
        model: models.BaseClass = models.BaseClass.find_subclasses(class_alias=field.lower().strip("_"))
        data = self.model_dump()
        excluded = []
        try:
            rel_attr = self.__class__.__name__.lower().replace("pyd", "")
            raw_field_values = data.get(field, [])
            if isinstance(raw_field_values, list):
                data_names = {v.get("name") if isinstance(v, dict) and "name" in v else v for v in raw_field_values}
            else:
                data_names = {raw_field_values}
            for item in model.query():
                try:
                    related = getattr(item, rel_attr)
                except AttributeError:
                    logger.error(f"Item {item} has no attribute {rel_attr}; skipping")
                    continue
                related_iter = related if isinstance(related, list) else [related]
                related_names = set()
                for r in related_iter:
                    if hasattr(r, "name"):
                        related_names.add(r.name)
                    elif isinstance(r, dict) and "name" in r:
                        related_names.add(r["name"])
                # Some PydBaseClass instances may not have a 'name' attribute
                # Use getattr to safely retrieve self's name, and only consider
                # the relationship check if a name exists on self. If self has
                # no name, rely solely on whether the item is present in the
                # provided data_names when deciding exclusion.
                self_name = getattr(self, "name", None)
                already_related_to_self = (self_name is not None and self_name in related_names)
                if (not already_related_to_self) and (item.name not in data_names):
                    excluded.append(item.name)
        except AttributeError as e:
            logger.exception(f"Could not get excluded items for field {field} due to {e}. Trying sql based.")
        return excluded

    @property
    def form_dictionary(self) -> Generator[dict, None, None]:
        """
        Generates dictionaries to be used to fill jinja2 html form.

        :returns: Generator of Dict[field name, type name, value, tooltip text, excluded fields, sql object type name]
        :rtype: Generator[dict, None, None]
        """
        if self.__class__.__name__ == "PydBaseClass":
            raise NotImplementedError("Must be used in subclass only")
        data = self.model_dump()
        for field in self.described_fields:
            is_new = getattr(self, "new", False)
            type_name = self.determine_field_type(field, is_new=is_new)
            if not isinstance(type_name, str):
                continue
            if field.lower().strip("_") in self.sql_classes:
                excluded = self._compute_excluded_items(field=field)
            else:
                excluded = None
            tooltip = self.__class__.model_fields[field].description
            value = data.get(field, None)
            if isinstance(value, list) and type_name.upper() != "ORDERINPUTSCALAR":
                value = [value['name'] if isinstance(value, dict) and 'name' in value.keys() else value for value in value]
            if type_name is not None:
                yield dict(field=field, type=type_name.upper(), value=value, tooltip=tooltip, excluded=excluded, object_type=self._sql_name.lower())
            else:
                continue

    @classmethod
    def get_association_class(cls, field: str) -> PydBaseClass | None:
        """
        Gets Pydantic model class associated with a field.

        :param field: Name of field to be considered.
        :type field: str
        :returns: Class of interest.
        :rtype: PydBaseClass | None
        """
        lookup_name = cls.__name__.replace("Pyd", "").lower()
        merged = f"{lookup_name}{field.lower().strip('_')}association"
        subclass = next((class_ for class_ in PydBaseClass.subclasses if merged in class_.aliases), None)
        if subclass is None:
            logger.error(f"Could not find association class for merged alias: {merged}")
        return subclass
        
    @classproperty
    def subclasses(cls) -> Generator[type[PydBaseClass], None, None]:
        def _walk(class_):
            for sub in class_.__subclasses__():
                yield sub
                yield from _walk(sub)
        yield from _walk(PydBaseClass)   

    def add_relationship(self, field: str, value: str, data: dict | None = None):
        """
        Adds a relationship to a list field.

        :param field: Field name
        :type field: str
        :param value: Value to add to the relationship.
        :type value: str
        :param data: Additional data for the relationship.
        :type data: dict | None
        """
        try:
            current = self.__getattribute__(field)
        except AttributeError:
            current = []
        if data is not None:
            value = dict(name=value, **data)
        if not isinstance(current, list):
            logger.error(f"Field {field} is not a list relationship.")
            return
        if value in current:
            logger.warning(f"Value {value} already in field {field}.")
            return
        current.append(value)
        self.__setattr__(field, current)

    def remove_relationship(self, field: str, value: str):
        """
        Removes a relationship from a list field.

        :param field: Field name
        :type field: str
        :param value: The value to remove from the relationship.
        :type value: str
        """
        try:
            current = self.__getattribute__(field)
        except AttributeError:
            logger.error(f"Couldn't find attribute {field} to remove {value} from.")
            current = []
        if not isinstance(current, list):
            logger.error(f"Field {field} is not a list relationship.")
            return
        new_list = []
        for item in current:
            if isinstance(item, str) and item == value:
                continue  # Skip if it's the target string
            elif isinstance(item, dict) and value in item.values():
                continue  # Skip if dict contains the target value
            new_list.append(item)
        self.__setattr__(field, new_list)

    def update_instrumentedattribute(self, key, value):
        """
        Updates all instrumented attributes to match the current state of the pydantic model.

        :param key: The name of the attribute to update.
        :type key: str
        :param value: The new value to set for the attribute.
        :type value: Any
        """
        from backend.validators.shared import booleanize, Booleanize
        attribute_type = self.determine_field_type(key)
        if attribute_type.upper() in ["INTEGER", "BOOL"]:
            mode = getattr(Booleanize, attribute_type.upper())
            value = booleanize(value, mode)
        logger.debug(f"Attempting to set {key} to {value}")
        self.__setattr__(key, value)
        # NOTE: No equality check here: pydantic coerces what it stores (the page sends '99.5', the field holds 99.5),
        # so `getattr(self, key) == value` failed for every number field. Invalid values already raise in __setattr__.
        logger.debug(f"{key} is now {getattr(self, key)!r}")

    def revalidate(self):
        """
        Revalidates the model.
        """
        try:
            new = self.model_validate(self.__dict__)
            self.__dict__.update(new.__dict__)
        except ValidationError as e:
            raise e
        
    def to_html(self, *args, **kwargs) -> str:
        """
        Renders a details page for this object.
        
        :returns: HTML string for the details page.
        :rtype: str
        """
        from webui import css
        page = h.html[
            h.head[h.meta(charset="utf-8"), h.style[Markup(css)]],
            self._body_html,
            h.script[Markup(DETAILS_PAGE_JS)],
            h.script[Markup(RICH_TOOLTIP_JS)]
        ]
        return _plain(page)

    def _body_html(self, is_child: bool = False, *args, **kwargs) -> h.Element:
        """
        Generic details page for types without their own htpy _body_html yet: a heading and the object's fields.
        NOTE: Always a <body> (or a <div> for a child), so DetailsApi can put its toolbar in and the page isn't blank.

        :param is_child: Whether this is a child element (e.g. a nested association) or the main page.
        :type is_child: bool
        :returns: HTML element for the body of the details page.
        :rtype: h.Element
        """
        from webui.components import _tab
        dict_ = self.info_dict(caller="details")
        element = h.div if is_child else h.body
        kind = self.__class__.__name__.replace("Pyd", "")
        return element[
            h.h2[h.u[f"{self.handle_keys(kind, caller="details")} Details for {self.handle_results(self.name, caller="details")}"]],
            h.p[([_tab(4), h.b[f"{self.handle_keys(key, caller="details")}:  "], self.handle_results(value, caller="details" or ""), h.br]
                for key, value in dict_.items())],
        ]

    def create_manager_form(self) -> str:
        """
        An object's form (manager_form.html / PydBaseClass.html_form). Association forms have no Submit button.

        :returns: HTML string for the form.
        :rtype: str
        """
        from webui.components import _plain, _label, _control
        # Is this an association class?
        association = "association" in self.__class__.__name__.lower()
        # Start with empty line.
        nodes = [h.br]
        order_columns = []
        order_slot = None
        for item in self.form_dictionary:
            if item["type"] == "ORDERINPUTSCALAR":
                # NOTE: Ordering lists go side by side in one row, placed where the first one appeared.
                if order_slot is None:
                    order_slot = len(nodes)
                order_columns.append(h.div(class_="order-column")[_label(item), _control(item)])
                continue
            if item["type"] != "SKIPPED":
                nodes += [_label(item), h.br]
            control = _control(item)
            if control is not None:
                nodes.append(control)
            nodes += [h.br, h.br]
        if order_columns:
            nodes[order_slot:order_slot] = [h.div(class_="order-row")[order_columns], h.br]
        if not association:
            nodes.append(h.button(type="button", id="manager-submit")["Submit"])
        return _plain(h.fragment[nodes])
    
    @classmethod
    def clean_details_for_render(cls, dictionary: dict) -> dict:
        """
        Cleans dictionary for rendering on a template.

        :param dictionary: input dictionary
        :type dictionary: dict
        :returns: cleaned dictionary
        :rtype: dict
        """
        from backend.db.models import BaseClass
        output = {}
        for k, value in dictionary.items():
            match value:
                case SourcedField():
                    # Unwrap directly — no key guessing needed
                    value = value.value
                case bytes():
                    continue
                case dict():
                    if "_results" in k:
                        value = value
                    else:
                        try:
                            value = value['value']
                        except KeyError:
                            try:
                                value = value['name']
                            except KeyError:
                                if k == "_misc_info" or k == "misc_info":
                                    value = value
                                else:
                                    continue
                case _ if issubclass(value.__class__, BaseClass): 
                    try:
                        value = value.name
                    except AttributeError:
                        logger.error(f"Couldn't get name for BaseClass subclase {type(value)}")
                        continue
                case _ if issubclass(value.__class__, PydBaseClass):
                    try:
                        value = value.name
                    except AttributeError:
                        logger.error(f"Couldn't get name for PydBaseClass subclase {type(value)}")
                        continue
                case str() | int() | float() | list() | date() | datetime():
                    pass
                case _:
                    logger.warning(f"Unmatched type for {k}: {type(value)}")
                    try:
                        value = BaseClass.sanitize_obj_for_json(value)
                    except AttributeError:
                        continue
            if value is None:
                continue
            output[k] = value
        return output

    @classproperty
    def class_config(cls) -> DotDict:

        """
        Gets class configuration for use in templates.

        :returns: Class configuration dictionary.
        :rtype: DotDict
        """
        config = cls.model_config.get("json_schema_extra", {})
        config['excluded'] = config.get("excluded", ["excluded"])
        config['key_value_order'] = config.get("key_value_order", [])
        config['write_sheet'] = config.get('write_sheet', cls._sql_name)
        config['recover'] = config.get('recover', [])
        return DotDict(config)

    @classproperty
    def _relationship_fields(cls) -> dict[str, RelationshipField]:
        """
        Return a dict of {field_name: RelationshipField} for every field
        tagged with RelationshipField in this class.
 
        Example
        -------
        PydReagent.relationship_fields
         {'reagentrole': RelationshipField(uselist=False),
          'reagentlot':  RelationshipField(uselist=True)}
        """
        result = {}
        for name, field_info in cls.model_fields.items():
            marker = _get_relationship_marker(field_info)
            if marker is not None:
                result[name] = marker
        return result
 
    @classproperty
    def _column_fields(cls) -> List[str]:
        """
        Return field names that are NOT tagged as relationships.
        Complements relationship_fields.

        :returns: List of field names that are not relationships.
        :rtype: List[str]
        """
        rel = cls._relationship_fields
        return [name for name in cls.model_fields if name not in rel]

    @classmethod
    def has_field(cls, fieldname) -> bool:
        """
        Determines if the class has a field with the given name.

        :param fieldname: Name of the field to check.
        :type fieldname: str
        :returns: True if the field exists, False otherwise.
        :rtype: bool
        """
        return fieldname in cls.model_fields

    def expand_field(self, fieldname):
        """
        Sets the attribute of the given fieldname to its expanded value.

        :param fieldname: Name of the field to expand.
        :type fieldname: str
        """
        setattr(self, fieldname, self.get_expanded_field(fieldname=fieldname))

    def get_expanded_field(self, fieldname) -> Any:
        """
        Retrieves the expanded value of the given fieldname from the SQL instance.

        :param fieldname: Name of the field to retrieve.
        :type fieldname: str
        :returns: The expanded value of the field, or None if not found.
        :rtype: Any
        """
        replacement_value = getattr(self.sql_instance, fieldname, None)
        match replacement_value:
            case _AssociationList() | InstrumentedList():
                output = [r_value.to_pydantic() for r_value in replacement_value if hasattr(r_value, "to_pydantic")]
            case _:
                try:
                    output = replacement_value.to_pydantic()
                except AttributeError:
                    return None
        return output

    @classmethod
    def handle_keys(cls, key:str, caller: Literal["details", "writer"] = "details") -> str:
        """
        Performs custom replacements and formatting for exported and details keys.

        :param key: The input key.
        :type key: str
        :returns: Properly (hopefully) formatted key.
        :rtype: str
        """
        # These will be in lowercase.
        initial_filters = ("type", "role", "version", "lot", "lab")
        for filter in initial_filters:
            key = key.replace(filter, f" {filter}").strip()
        key = key.replace("_", " ")
        key = key.title()
        # Acronyms/Abbreviations that will be improperly formatted 
        post_title_filters = (" Id", "Ww", "Rsl", "Pcr")
        for filter in post_title_filters:
            key = key.replace(filter, filter.upper())
        key = " ".join(key.split())
        if caller == "details":
            key = Markup(key)
        return key

    @classmethod
    def handle_results(cls, value: dict | bool | str | datetime | date | None, caller: Literal["details", "writer"] = "details", keep_iso: bool=False) -> str | None:
        """
        For formating various output types into a more html friendly format.

        :param input_value: The input object.
        :type input_value: dict | bool | str | datetime | date | None
        """
        from backend.validators import SourcedField
        # If input is a dictionary, attempt to get value.
        # If value not found it will be picked up by jsondump below in case _.
        value = cls.parse_sourcefield_or_dict(value)
        if isinstance(value, (h.Element, h.Fragment)): 
            return value
        match value:
            case SourcedField():
                output = cls.handle_results(value=value.value, caller=caller)
            case list():
                # NOTE: html and keep_iso must be passed on: without them, html=False (Excel) still got <br>, <pre> and
                #  escaped text inside list and SourcedField values.
                # output = ("<br>" if html else "\n").join(handle_results(item, html=html, keep_iso=keep_iso) or "" for item in value)
                if caller == "writer":
                    output = "\n".join([cls.handle_results(item, caller=caller) or "" for item in value])
                else:
                    # Each item is automatically escaped when formatted into a Markup object
                    if len(value) > 1:
                        list_items = Markup("").join(Markup("<li>{}</li>").format(cls.handle_results(item, caller="details")) for item in value)
                        output = Markup("<ul>\n  {}\n</ul>").format(list_items)
                    else:
                        output = "".join([cls.handle_results(item, caller=caller) or "" for item in value])
            case bool():
                output = str(value).title()
            case str() | int() | float():
                output = str(value)
                # if html:
                #     output = Markup(output)
            case datetime() | date():
                if isinstance(value, date) and not isinstance(value, datetime):
                    value = datetime.combine(value, datetime.min.time())
                if caller == "writer":
                    output = value
                else:
                    output = value.replace(tzinfo=None).isoformat(timespec='minutes')
            case _ if issubclass(value.__class__, PydBaseClass):
                output = cls.handle_results(getattr(value, "name", "Name not available"))
            case SourcedField():
                output = value.value
            case None:
                output = "NA"
            case _:
                logger.warning(f"\n\nGot unusual input_value: {value} of type {type(value)}\n\n")
                if value is None:
                    return None
                try:
                    output = jdumps(value, indent=4)
                except (TypeError, ValueError):
                    logger.error(f"Could not convert {value} to json for display. Displaying as string instead.")
                    output = str(value)
        output = rsub(r'[{}]|&quot;|,', '', output)
        if caller == "details":
            output = Markup(output)
        return output
 
    def render_nested_dict(self, data: Any, depth: int = 1) -> h.Node:
        """Recursively formats a nested dictionary (or list) into htpy elements."""
        from webui.components import _tab
        if isinstance(data, dict):
            if not data:
                return "{}"
            return h.fragment[
                ([
                    _tab(spaces = depth * 4), h.b[f"{key}: "], h.br if isinstance(value, dict) else '', self.render_nested_dict(value, depth = depth + 1)
                    ]
                    for key, value in data.items()
                )
            ]
        else:
            return h.fragment[self.handle_results(data), h.br]
    
class PydAbstract(PydBaseClass):

    @classmethod
    def get_managables(cls) -> Generator[PydBaseClass, None, None]:
        """
        Generates list of all subclasses that can be managed.

        :yield: Generator of all subclasses with described fields.
        :rtype: Generator[PydBaseClass, None, None]
        """
        for class_ in PydAbstract.__subclasses__():
            if "association" in class_.__name__.lower():
                continue
            if len(class_.described_fields) > 0:
                yield class_

    @property
    def raw_pydantic_dict(self) -> dict:
        """
        Returns a dictionary representation of the object with procedure references stripped.

        :returns: Dictionary representation of the object.
        :rtype: dict
        """
        return self._strip_procedure_refs(super().raw_pydantic_dict)


class PydConcrete(PydBaseClass):

    @classmethod
    def get_managables(cls):
        """
        Generates list of all subclasses that can be managed.

        :returns: Generator of all subclasses with described fields.
        :rtype: Generator[PydBaseClass, None, None]
        """
        for class_ in PydConcrete.__subclasses__():
            if "association" in class_.__name__.lower():
                continue
            if len(class_.described_fields) > 0:
                yield class_

    # NOTE: For association rows: (field, SQL class name) of the object the row links to, e.g. ("reagentlot",
    #  "ReagentLot"). export_record adds that object's own fields (model fields and misc_info) that the row doesn't
    #  already have, so they can be chosen in the type's *_exclude_order lists. Port of DefaultTABLEWriter.linked.
    export_link: ClassVar[tuple[str, str] | None] = None

    def _linked_object(self, record: dict):
        """
        The SQL object this row links to (see export_link): the row's own sql_instance link if it has one, else a
        lookup by the name in the row. None if there's no link or it can't be found.
        Port of DefaultTABLEWriter.linked_object.

        :param record: The record dictionary to use for lookup.
        :type record: dict
        :returns: The linked SQL object or None if not found.
        :rtype: models.BaseClass | None
        """
        if self.export_link is None:
            return None
        key, class_name = self.export_link
        sql_class = getattr(models, class_name)
        found = getattr(getattr(self, "sql_instance", None), key, None)
        if isinstance(found, sql_class):
            return found
        name = record.get(key)
        if not name:
            return None
        try:
            found = sql_class.query(name=name, limit=1)
        except TypeError:
            return None
        return found if isinstance(found, sql_class) else None

    # def export_record(self, caller: Literal["details", "writer"] = "details") -> dict:
    #     """
    #     One table row: improved_dict, plus the linked object's fields it doesn't already have (see export_link).
    #     Port of DefaultTABLEWriter.build_records.

    #     :returns: Dictionary representation of the object with linked object's fields.
    #     :rtype: dict
    #     """
    #     record = {key: value for key, value in self.info_dict(caller=caller).items() if key not in ("sql_instance", "new")}
    #     linked = self._linked_object(record)
    #     if linked is not None:
    #         missing = [key for key in linked.pydantic_model().model_fields
    #                    if key not in record and key not in ("sql_instance", "new")]
    #         if missing:
    #             linked_pyd = linked.to_pydantic()
    #             for key in missing:
    #                 record[key] = linked_pyd.filter_field(key)
    #         for key, value in (linked.misc_info or {}).items():
    #             if key not in record and not key.startswith("_") and "sql_instance" not in key:
    #                 record[key] = value
    #     record = {self.handle_keys(k, caller=caller): self.handle_results(v, caller=caller) for k, v in record.items()}
    #     return record

    @classmethod
    def _table(cls, items: list, exclude: List[str] | None = None, order: List[str] | None = None, 
               caller: Literal["details", "writer"] = "details") -> DataFrame:
        """
        A DataFrame with one row per item (its export_record). Columns: those in `order` first (falling back to the
        items' key_value_order), then the rest A-Z; names in `exclude` are left out. Then format_dataframe drops empty
        and all-zero columns and gives the headers display names.
        Port of DefaultTABLEWriter.sorted_header_row + write_to_workbook's DataFrame steps.

        :param items: List of items to include in the table.
        :type items: list
        :param exclude: List of field names to exclude from the table.
        :type exclude: List[str] | None
        :param order: List of field names to order the columns in the table.
        :type order: List[str] | None
        :returns: Formatted DataFrame with the specified items, excluding specified fields, and ordered columns.
        :rtype: DataFrame
        """
        items = list(items or [])
        records = [item.info_dict(caller=caller, exclude=exclude, order=order) if isinstance(item, PydBaseClass)
                 else dict(item) for item in items]
        headers = list(dict.fromkeys(key for record in records for key in record))
        # NOTE: Columns in `order` first, the leftovers A-Z (as before). The records' keys are display names, so the
        #  order list (raw names) is translated with the same handle_keys first. Done here, over every row's keys, not
        #  in info_dict: rows can have different keys, and the table needs one header for all of them.
        if not order and items:
            order = getattr(getattr(items[0], "class_config", None), "key_value_order", []) or []
        formatter = items[0] if items and isinstance(items[0], PydBaseClass) else cls
        ordered = [key for key in dict.fromkeys(formatter.handle_keys(name, caller=caller) for name in order or [])
                    if key in headers]
        columns = ordered + sorted(key for key in headers if key not in ordered)
        return cls.format_dataframe(DataFrame(records, columns=columns), rename=False)

    @classmethod
    def _render_cell(cls, value) -> str | h.Node:
        """
        One table cell's content for htpy.
        NOTE: _table's cells are already finished by info_dict (str / Markup), so they pass straight through: running
        handle_results on them again would turn Markup into plain str, which htpy then escapes. Raw values still
        arrive from DataFrames built by hand (Diomni's PCR tables), and htpy rejects anything that isn't a string,
        number or element ("Timestamp(...) is not a valid child element"), so those get handle_results.
        """
        if isinstance(value, str):  # Markup is a str subclass
            return value
        try:
            if isna(value) is True:
                return ""
        except (TypeError, ValueError):  # isna on a list/dict returns an array, which can't be tested with `is True`
            pass
        return cls.handle_results(value, caller="details") or ""

    @classmethod
    def _render_dataframe(cls, df: DataFrame, index: bool = False) -> h.Element:
        """
        Convert a pandas dataframe into htpy table
        """
        return h.table(".pandas-table")[
            h.thead[
                h.tr[(h.th(style="border: 1px solid black;")[col] for col in df.columns)]
            ],
            h.tbody[
                (
                    h.tr[
                        (h.td(style="border: 1px solid black;")[cls._render_cell(val)] for val in row)
                    ]
                    for row in df.itertuples(index=index)
                )
            ],
        ]

    @classmethod
    def format_dataframe(cls, df: DataFrame, rename: bool = True) -> DataFrame:
        """
        Formats a DataFrame by replacing empty strings with NaN, serializing list-valued columns, dropping all-zero columns, and renaming columns for display.
        
        :param df: DataFrame to format.
        :type df: DataFrame
        :returns: Formatted DataFrame.
        :rtype: DataFrame
        """
        df.replace("", npnan, inplace=True)
        # Serialize list-valued columns so relationship fields like tipslot are preserved
        for column in df.columns:
            if df[column].apply(lambda value: isinstance(value, list)).any():
                df[column] = df[column].apply(
                    lambda value: "\n".join(str(item) for item in value) if isinstance(value, list) else value
                )
        # Identify columns where ALL values are zero
        is_all_zero = df.isin([0, "0"]).all()
        # Drop columns where the data is empty
        df = df.loc[:, ~is_all_zero]
        df.dropna(axis=1, how='all', inplace=True)
        df.fillna("", inplace=True)
        if rename:
            df.columns = [cls.handle_keys(str(column)) for column in df.columns]
            df = df.rename(columns=handle_keys)
        return df

from .abstract import *
from .concrete import *

__all__ = ["SourcedField", "PydReagent", "PydTips", "PydReagentRole", "PydEquipmentRole", "PydProcess", "PydResultsType", "PydSubmissionType", 
           "PydProcedureType", "PydProcedureTypeReagentRoleAssociation", "PydProcedureTypeEquipmentRoleAssociation", 
           "PydEquipmentRoleEquipmentAssociation", "PydReagentRoleReagentAssociation",
           "PydResults", "PydReagentLot", "PydDiscount", "PydSample", "PydEquipment", "PydContact", "PydClientLab", 
           "PydProcessVersion", "PydProcedure", "PydProcedure", "PydRun", "PydTipsLot", "PydProcedureSampleAssociation",
           "PydProcedureEquipmentAssociation", "PydProcedureReagentLotAssociation", "PydClientSubmissionSampleAssociation"]