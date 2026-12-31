"""
All reagent, procedure, equipment, and process models.

This module defines the SQLAlchemy models used for procedure management, reagent tracking, equipment assignment,
process versions, tips, and related associations. It includes rich association tables and custom property handling
for flexible input types.
"""
from __future__ import annotations
from contextlib import nullcontext
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
from jinja2 import Template
from json import loads as jloads, JSONDecodeError
from numpy import array as nparray, ndenumerate, sum as npsum
from re import compile as rcompile, Pattern, IGNORECASE, VERBOSE, error as rerror
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from inspect import signature
from sqlalchemy import Column, String, TIMESTAMP, JSON, INTEGER, ForeignKey, Interval, Table, FLOAT, cast, func, or_, select, event
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import relationship, Query, object_session
from sqlalchemy.ext.associationproxy import association_proxy
from sqlalchemy.ext.mutable import MutableList
from datetime import date, datetime, timedelta
from tools import TimeFill, check_authorization, iterable_enforcer, list_names, setup_lookup, flatten_list, timezone, ResultsMode
from typing import Any, Dict, Generator, List, TYPE_CHECKING, Literal, Optional, Tuple
from .. import BaseClass, Base, ClientLab
from sqlalchemy.exc import OperationalError as AlcOperationalError, IntegrityError as AlcIntegrityError
from sqlite3 import OperationalError as SQLOperationalError, IntegrityError as SQLIntegrityError
from backend.validators.shared import parse_optional_datetime, vet_comment, booleanize, Booleanize
if TYPE_CHECKING:
    from backend.db.models.submissions import Run, ClientSubmission, Sample, ProcedureSampleAssociation
    from backend.validators.pydant import (
        PydProcedure, PydResults, PydResultsType, PydClientLab, PydProcedureType, PydProcedure,
        PydEquipmentRole, PydProcedureReagentLotAssociation, 
        PydEquipment, PydProcedureEquipmentAssociation, PydSample, PydProcedureSampleAssociation, PydRun
    )
    from backend.validators import SourcedField
    from backend.excel.managers.results import DefaultResultsManager


submissiontype_proceduretype = Table(
    "_submissiontype_proceduretype",
    Base.metadata,
    Column("submissiontype_id", INTEGER, ForeignKey("_submissiontype.id")),
    Column("proceduretype_id", INTEGER, ForeignKey("_proceduretype.id")),
    extend_existing=True
)


class Discount(BaseClass):
    """
    Represents a discount applied to a procedure type for a client lab.

    :ivar id: Primary key identifier for the discount
    :vartype id: int
    :ivar _proceduretype: Related procedure type
    :vartype _proceduretype: ProcedureType
    :ivar proceduretype_id: Foreign key to procedure type
    :vartype proceduretype_id: int
    :ivar _clientlab: Related client lab
    :vartype _clientlab: ClientLab
    :ivar clientlab_id: Foreign key to client lab
    :vartype clientlab_id: int
    :ivar description: Discount description
    :vartype description: str
    :ivar amount: Discount amount
    :vartype amount: float
    """

    id  = Column(INTEGER, primary_key=True)  #: primary key
    _proceduretype = relationship("ProcedureType")  #: joined parent proceduretype
    proceduretype_id = Column(INTEGER, ForeignKey("_proceduretype.id", ondelete='SET NULL',
                                                  name="fk_DIS_procedure_type_id"))  #: id of joined proceduretype
    _clientlab = relationship(ClientLab)  #: joined client lab
    clientlab_id = Column(INTEGER, ForeignKey("_clientlab.id", ondelete='SET NULL',
                                     name="fk_DIS_org_id"))  #: id of joined client
    description = Column(String(128))  #: Short description
    amount = Column(FLOAT(2))  #: Dollar amount of discount

    def __init__(self, *args, **kwargs):
        """
        Resolve shorthand inputs (strings/dicts) for proceduretype and reagentrole
        into actual model instances before setting attributes. This allows callers
        to pass names like 'Omega Bacterial Extraction' and have the association
        properly wired.
        """
        proceduretype = kwargs.pop('proceduretype', None)
        clientlab = kwargs.pop('clientlab', None)
        # Call SQLAlchemy/dataclass init first to avoid missing internal setup
        super().__init__(*args, **kwargs)
        # Resolve proceduretype
        if proceduretype is not None:
            try:
                self.proceduretype = proceduretype
            except Exception:
                logger.error(f"Couldn't set proceduretype to {proceduretype} for {self.__class__.__qualname__} with description {self.description}")
        # Resolve reagentrole
        if clientlab is not None:
            try:
                self.clientlab = clientlab
            except Exception:
                logger.error(f"Couldn't set clientlab to {clientlab} for {self.__class__.__qualname__} with description {self.description}")

    @hybrid_property
    def name(self) -> str:
        """
        Get the discount name composed from the associated client lab,
        procedure type, and amount.

        :return: Discount name in the format "<clientlab>-<proceduretype>-<amount>"
        :rtype: str
        """
        try:
            clientlab = self.clientlab.name
        except AttributeError:
            clientlab = "Unassigned ClientLab"
        try:
            proceduretype = self.proceduretype.name
        except AttributeError:
            proceduretype = "Unassigned ProcedureType"
        return f"{clientlab}-{proceduretype}-{str(self.amount)}"

    @name.setter
    def name(self, value):
        """
        Set the discount name by parsing a composite string.

        The value must be in the format "<clientlab>-<proceduretype>-<amount>"
        and is applied to the related client lab, procedure type, and amount.

        :param value: Discount name to parse.
        :type value: str
        :raises ValueError: If the name value is not in the expected format.
        """
        if not isinstance(value, str):
            raise TypeError("Discount name must be a string.")
        try:
            clientlab_name, proceduretype_name, amount_value = value.rsplit("-", 2)
        except ValueError as exc:
            raise ValueError(
                "Discount name must be in the format '<clientlab>-<proceduretype>-<amount>'."
            ) from exc
        self.clientlab = clientlab_name.strip()
        self.proceduretype = proceduretype_name.strip()
        self.amount = float(amount_value.strip())

    @name.expression
    def name(cls):
        """
        Generate the SQL expression for the discount name.

        This expression concatenates the related client lab name,
        procedure type name, and the discount amount for database-side
        query filtering and ordering.

        :param cls: Discount model class.
        :type cls: type[Discount]
        :return: SQL expression yielding the formatted discount name.
        :rtype: sqlalchemy.sql.elements.ClauseElement
        """
        clientlab_subquery = (
            select(ClientLab.name)
            .where(ClientLab.id==cls.clientlab_id)
            .correlate(cls)
            .scalar_subquery()
        )
        proceduretype_subquery = (
            select(ProcedureType.name)
            .where(ProcedureType.id==cls.proceduretype_id)
            .correlate(cls)
            .scalar_subquery()
        )
        # NOTE: Can't use f strings for this.
        return clientlab_subquery + "-" + proceduretype_subquery + "-" + cast(cls.amount, String)

    @hybrid_property
    def clientlab(self):
        """
        Get the ClientLab object associated with this discount.       
        :return: ClientLab object associated with this submission type.
        :rtype: ClientLab
        """
        return self._clientlab

    @clientlab.setter
    def clientlab(self, value: str | dict | ClientLab | PydClientLab):
        """
        Set the clientlab name by parsing an input value.

        :param value: Client name to parse.
        :type value: str | dict | ClientLab | PydClientLab
        :raises ValueError: If the name value is not in the expected format.
        """
        from backend.validators.pydant import PydClientLab
        match value:
            case str():
                output = ClientLab.query(name=value, limit=1)
            case dict():
                output = ClientLab.query_or_create(**value)
            case PydClientLab():
                output = value.to_sql(update=False)
            case ClientLab():
                output = value
            case _:
                logger.error(f"Unmatched value {value} for .clientlab")
                return
        if isinstance(output, tuple):
            output = output[0]
        if isinstance(output, ClientLab):
            self._clientlab = output
        else:
            logger.error(f"Couldn't set _clientlab to {type(output)}")
    
    @hybrid_property
    def proceduretype(self):
        """
        Get the ProcedureType object associated with this discount.       
        :return: ProcedureType object associated with this discount.
        :rtype: ProcedureType
        """
        return self._proceduretype

    @proceduretype.setter
    def proceduretype(self, value: str | dict | ProcedureType | PydProcedureType):
        """
        Set the proceduretype by parsing an input value.

        :param value: Client name to parse.
        :type value: str | dict | ProcedureType | PydProcedureType
        :raises ValueError: If the name value is not in the expected format.
        """
        from backend.validators.pydant import PydProcedureType
        match value:
            case str():
                output = ProcedureType.query(name=value, limit=1)
            case dict():
                output = ProcedureType.query_or_create(**value)
            case PydProcedureType():
                output = value.to_sql(update=False)
            case ProcedureType():
                output = value
            case _:
                logger.error(f"Unmatched value {value} for .proceduretype")
                return
        if isinstance(output, tuple):
            output = output[0]
        if isinstance(output, ProcedureType):
            self._proceduretype = output
        else:
            logger.error(f"Couldn't set _proceduretype to {type(output)}")

    @classmethod
    @setup_lookup
    def query(cls,
              clientlab: ClientLab | str | int | None = None,
              proceduretype: ProcedureType | str | int | None = None,
              limit: int = 0,
              **kwargs
              ):
        """
        Lookup discount objects by client lab and procedure type.

        :param clientlab: ClientLab receiving discount.
        :type clientlab: ClientLab | str | int | None
        :param proceduretype: Procedure type receiving discount.
        :type proceduretype: ProcedureType | str | int | None
        :return: Discount or list of Discounts matching criteria.
        :rtype: Discount | List[Discount]
        """
        query: Query = cls.__database_session__.query(cls)
        match clientlab:
            case ClientLab():
                query = query.filter(cls.clientlab==clientlab)
            case str():
                query = query.filter(cls.clientlab.name==clientlab)
            case int():
                query = query.filter(cls.clientlab.id==clientlab)
            case _:
                pass
        match proceduretype:
            case ProcedureType():
                query = query.filter(cls.proceduretype==proceduretype)
            case str():
                query = query.filter(cls.proceduretype.name==proceduretype)
            case int():
                query = query.filter(cls.proceduretype.id==proceduretype)
            case _:
                pass
        return cls.execute_query(query=query, limit=limit, **kwargs)

    @check_authorization
    def save(self):
        """
        Persist this object with authorization enforcement.

        Calls the base class save implementation after authorization succeeds.
        """
        super().save()


class SubmissionType(BaseClass):
    """
    Represents a submission type and its default metadata.

    :ivar id: Primary key identifier for the submission type
    :vartype id: int
    :ivar name: Unique submission type name
    :vartype name: str
    :ivar defaults: Default JSON metadata for this type
    :vartype defaults: dict
    :ivar _file_name_template: Jinja2 filename template
    :vartype _file_name_template: str
    :ivar regex: Regex used to identify filenames of this submission type
    :vartype regex: str
    :ivar _turnaround_time: Turnaround interval for this type
    :vartype _turnaround_time: Interval|timedelta
    :ivar _abbreviation: Short abbreviation
    :vartype _abbreviation: str
    :ivar _clientsubmission: Related client submissions
    :vartype _clientsubmission: list[ClientSubmission]
    :ivar _proceduretype: Related procedure types
    :vartype _proceduretype: list[ProcedureType]
    """

    id = Column(INTEGER, primary_key=True)  #: primary key
    name = Column(String(128), nullable=False, unique=True)  #: name of procedure type
    defaults = Column(JSON)  #: Basic information about this procedure type
    _file_name_template = Column(String(256))  #: Jinja2 template for naming files of this submission type
    _regex = Column(String(1024)) #: Raw regex for finding filenames of this submission type
    _turnaround_time = Column((Interval()))
    _abbreviation = Column(String(4))
    _clientsubmission = relationship("ClientSubmission",
                                    back_populates="_submissiontype", cascade="all, delete-orphan")  #: Instances of this submission type
    _proceduretype = relationship("ProcedureType", back_populates="_submissiontype",
                                 secondary=submissiontype_proceduretype)  #: Procedures associated with this submission type
    _info_sheets = Column(JSON, default=[])
    _sample_sheets = Column(JSON, default=[])
    _sample_exclude_order = Column(JSON, default=[])
    _info_exclude_order = Column(JSON, default=[])
    

    def __init__(self, *args, **kwargs):
        """
        Resolve shorthand inputs (strings/dicts) for proceduretype and reagentrole
        into actual model instances before setting attributes. This allows callers
        to pass names like 'Omega Bacterial Extraction' and have the association
        properly wired.
        """
        proceduretype = kwargs.pop('proceduretype', None)
        clientsubmission = kwargs.pop('clientsubmission', None)
        # Call SQLAlchemy/dataclass init first to avoid missing internal setup
        super().__init__(*args, **kwargs)
        # Resolve proceduretype
        if proceduretype is not None:
            try:
                self.proceduretype = proceduretype
            except Exception:
                logger.error(f"Couldn't set proceduretype to {proceduretype} for {self.__class__.__qualname__} with name {self.name}")
        # Resolve clientsubmission
        if clientsubmission is not None:
            try:
                self.clientsubmission = clientsubmission
            except Exception:
                logger.error(f"Couldn't set clientsubmission to {clientsubmission} for {self.__class__.__qualname__} with name {self.name}")
    
    @hybrid_property
    def file_name_template(self) -> str:
        """
        Get the Jinja2 template for naming files of this submission type.
        :return: Jinja2 template string for file naming.
        :rtype: str
        """
        return self._file_name_template or "{{rsl_plate_number}}{% if _clientsubmission %}_{{_clientsubmission.submitter_plate_id}}{% endif %}{% if _completed_date %}_{{ _completed_date.strftime('%Y%m%d %H%M%S') }}{% endif %}"
    
    @file_name_template.setter
    def file_name_template(self, value: str):
        """
        Set the Jinja2 template for naming files of this submission type.
        :param value: Jinja2 template string for file naming.
        :type value: str
        """
        self._file_name_template = value or "{{rsl_plate_number}}{% if _clientsubmission %}_{{_clientsubmission.submitter_plate_id}}{% endif %}{% if _completed_date %}_{{ _completed_date.strftime('%Y-%m-%d %H:%M:%S') }}{% endif %}"

    @hybrid_property
    def clientsubmission(self):
        """
        Get the list of ClientSubmission objects associated with this submission type.       
        :return: List of ClientSubmission objects associated with this submission type.
        :rtype: List[ClientSubmission]
        """
        return self._clientsubmission

    @clientsubmission.setter
    def clientsubmission(self, value: List[str | dict | ClientSubmission | PydProcedure]):
        """
        Set the clientsubmission by parsing an input value.

        :param value: list of Clientsubmissions to parse.
        :type value: List[str | dict | ClientSubmission | PydClientSubmission]
        :raises ValueError: If the name value is not in the expected format.
        """
        from backend.validators.pydant import PydClientSubmission
        from backend.db.models.submissions import ClientSubmission
        if value is None:
            return
        # if not isinstance(value, list):
        #     value = [value]
        value = iterable_enforcer(value, pass_dict=False)
        list_ = []
        for item in value:
            match item:
                case str():
                    output = ClientSubmission.query(name=item, limit=1)
                case dict():
                    output = ClientSubmission.query_or_create(**item)
                case PydClientSubmission():
                    output = item.to_sql(update=False)
                case ClientSubmission():
                    output = item
                case _:
                    logger.error(f"Unmatched value: {item} for {self.__class__.__qualname__}.clientsubmission")
                    continue
            if isinstance(output, tuple):
                output = output[0]
            if isinstance(output, ClientSubmission):
                if output not in list_:
                    list_.append(output)
            else:
                logger.error(f"Could not add {output} to {self.__class__.__qualname__}._clientsubmission")
        self._clientsubmission = list_

    @hybrid_property
    def proceduretype(self):
        """
        Get the list of ProcedureType objects associated with this submission type.       
        :return: List of ProcedureType objects associated with this submission type.
        :rtype: List[ProcedureType]
        """
        return self._proceduretype

    @proceduretype.setter
    def proceduretype(self, value):
        """
        Set the proceduretype by parsing an input value.

        :param value: list of ProcedureTypes to parse.
        :type value: List[str | dict | ProcedureType | PydProcedureType]
        :raises ValueError: If the name value is not in the expected format.
        """
        from backend.validators.pydant import PydProcedureType
        if value is None:
            return
        # if not isinstance(value, list):
        #     value = [value]
        value = iterable_enforcer(value, pass_dict=False)
        list_ = []
        for item in value:
            match item:
                case str():
                    output = ProcedureType.query(name=item, limit=1)
                case dict():
                    output = ProcedureType.query_or_create(**item)
                case PydProcedureType():
                    output = item.to_sql()
                case ProcedureType():
                    output = item
                case _:
                    logger.error(f"Unmatched value: {item} for {self.__class__.__qualname__}.proceduretype")
                    continue
            if isinstance(output, tuple):
                output = output[0]
            if isinstance(output, ProcedureType):
                if output not in list_:
                    list_.append(output)
            else:
                logger.error(f"Could not add {output} to {self.__class__.__qualname__}._proceduretype")
        self._proceduretype = list_
    
    @hybrid_property
    def turnaround_time(self) -> timedelta:
        """
        Get the target turnaround time for this submission type. Defaults to 5 days if not set.

        :return: Target turnaround time as a timedelta object.
        :rtype: timedelta
        """
        return self._turnaround_time or timedelta(days=5)
        
    @turnaround_time.setter
    def turnaround_time(self, value: str | int | timedelta):
        """
        Set the target turnaround time for this submission type.

        :param value: Turnaround time as a string, integer (days), or timedelta. Converted to timedelta.
        :type value: str | int | timedelta
        """
        match value:
            case int() | str():
                output = timedelta(days=int(value))
            case timedelta():
                output = value
            case _:
                logger.warning(f"Unmatched value {value} for {self.__class__.__qualname__}.turnaround_time. Defaulting to 5 days.")
                output = timedelta(days=5)
        if isinstance(output, timedelta):
            self._turnaround_time = output
        else:
            logger.error(f"Could not set {self.__class__.__qualname__}.turnaround_time to {type(output)}")

    @hybrid_property
    def abbreviation(self) -> str:
        """
        Get the abbreviation for this submission type. Defaults to the first 4 characters of the name if not set.

        :return: Abbreviation string for this submission type.
        :rtype: str
        """
        return self._abbreviation or self.name[0:4]
    
    @abbreviation.setter
    def abbreviation(self, value: str):
        """
        Set the abbreviation for this submission type. Keeps only the first 4 characters of the provided value.

        :param value: Abbreviation string for this submission type.
        :type value: str
        """
        if not isinstance(value, str):
            value = str(value)
        self._abbreviation = value[0:4]

    @hybrid_property
    def regex(self):
        """
        Construct a regex to identify this submission type by RSL number.

        :returns: A raw string of "^RSL-{self.abbreviation}-\\d{{6}}-\\d"
        """
        if self._regex:
            return rf"{self._regex}"
        else:
            try:
                return rf"^RSL-{self.abbreviation}-\d{{6}}-\d"
            except AttributeError as e:
                raise AttributeError(f"Error constructing regex for {self.name}: {e}")

    @regex.setter
    def regex(self, value: str):
        """
        Set the regex for this submission type.

        :param value: regex string for this submission type.
        :type value: str
        """
        self._regex = value

    @classmethod
    @setup_lookup
    def query(cls,
              name: str | None = None,
              abbreviation: str | None = None,
              limit: int = 0,
              **kwargs
              ):
        """
        Lookup submission types by name or key.

        :param name: Name of submission type. Defaults to None.
        :type name: str | None
        :param abbreviation: The abbreviation this submission type is known by. Ex. RSL-{abbreviation}-YYYYMMDD-P.
        :type key: str | None
        :param limit: Maximum number of results to return (0 = all). Defaults to 0.
        :type limit: int
        :return: SubmissionType or list of SubmissionType objects matching filter.
        :rtype: SubmissionType | List[SubmissionType]
        """
        query: Query = cls.__database_session__.query(cls)
        match name:
            case str():
                query = query.filter(cls.name == name)
                limit = 1
            case _:
                pass
        match abbreviation:
            case str():
                query = query.filter(cls.abbreviation == abbreviation)
                limit = 1
            case _:
                pass
        return cls.execute_query(query=query, limit=limit, **kwargs)

    @check_authorization
    def save(self):
        """
        Adds this control to the database and commits.
        """
        super().save()

    @classproperty
    def regexes(cls) -> Pattern:
        """
        Construct a catchall regular expression for all submission type regexes.
        Regexes are largely unused in the new version, but may be necessary at some point in the future.

        :return: compiled regular expression covering all submission types.
        :rtype: Pattern
        """
        res = [st.regex for st in cls.query() if st.regex]
        rstring = rf'{"|".join(res)}'
        regex = rcompile(rstring, flags=IGNORECASE | VERBOSE)
        return regex
    
    @classmethod
    def get_regex(cls, submission_type: SubmissionType | str | dict | None = None) -> Pattern | None:
        """
        Get a compiled regex for a submission type or submission type list.
        Regexes are largely unused in the new version, but may be necessary at some point in the future.
        
        :param submission_type: procedure type of interest. Defaults to None.
        :type submission_type: SubmissionType | str | dict | None
        :return: compiled regular expression for the submission type, or None.
        :rtype: Pattern | None
        """
        if isinstance(submission_type, dict):
            submission_type = submission_type.get('value', None)
        if not isinstance(submission_type, SubmissionType):
            submission_type = cls.query(name=submission_type)
        if isinstance(submission_type, list):
            if len(submission_type) > 1:
                regex = "|".join([item.regex for item in submission_type])
            else:
                regex = submission_type[0].regex
        else:
            try:
                regex = submission_type.regex
            except AttributeError as e:
                logger.exception(f"Couldn't get submission type for {submission_type.name}")
                regex = None
        if regex is not None:
            try:
                regex = rcompile(rf"{regex}", flags=IGNORECASE | VERBOSE)
            except rerror as e:
                logger.exception(f"Error compiling regex: {e}")
                regex = None
        return regex
    
    @property
    def template(self) -> Template:
        """
        Get a Jinja2 Template object for the file name template of this submission type.

        :return: Jinja2 Template object for file naming.
        :rtype: Template
        """
        return Template(str(self.file_name_template))

    @classmethod
    def find_by_resultstype(cls, resultstype: ResultsType | str) -> List[SubmissionType]:
        """
        Find submission types associated with a given results type.

        :param resultstype: ResultsType or name of results type to find associated submission types for.
        :type resultstype: ResultsType | str
        :return: List of SubmissionType objects associated with the given results type.
        :rtype: List[SubmissionType]
        """
        if not resultstype:
            logger.warning("No results type provided for find_by_resultstype")
            return []
        if isinstance(resultstype, str):
            resultstype = ResultsType.query(name=resultstype, limit=1)
        if isinstance(resultstype, list):
            if len(resultstype) > 1:
                logger.warning(f"Multiple results types found for {resultstype}. Using first match.")
            resultstype = resultstype[0]
        if not isinstance(resultstype, ResultsType):
            logger.error(f"Could not find results type for {resultstype}")
            return []
        submissiontypes = cls.__database_session__.query(cls).join(cls._proceduretype).join(ProcedureType.proceduretyperesultstypeassociation).filter(ProcedureTypeResultsTypeAssociation.resultstype_id == resultstype.id).all()
        return submissiontypes

    @property
    def info_sheets(self) -> Generator[dict, None, None]:
        """
        Gets the list of info sheets for this submission type, including the default "Client Info" sheet.

        :return: Generator of dictionaries representing info sheets.
        :rtype: Generator[dict, None, None]
        """
        yield from [dict(sheet="Client Info", start_row=1)] + self._info_sheets
    
    @property
    def sample_sheets(self) -> Generator[dict, None, None]:
        """
        Gets the list of sample sheets for this submission type, including the default "Client Info" sheet.

        :return: Generator of dictionaries representing sample sheets.
        :rtype: Generator[dict, None, None]
        """
        yield from [dict(sheet="Client Info", start_row=1)] + self._sample_sheets
    
    @property
    def quality_sheets(self) -> Generator[dict, None, None]:
        """
        Gets the list of procedure sheets for this submission type.

        :return: Generator of dictionaries representing procedure sheets.
        :rtype: Generator[dict, None, None]
        """
        yield from [dict(sheet=f"{proceduretype.name[:20]} Quality", start_row=1) for proceduretype in self.proceduretype]

    @property
    def results_sheets(self) -> Generator[dict, None, None]:
        """
        Gets the list of results sheets for this submission type.

        :return: Generator of dictionaries representing results sheets.
        :rtype: Generator[dict, None, None]
        """
        for proceduretype in self.proceduretype:
            for resultstype in proceduretype.resultstype:
                yield dict(sheet=f"{proceduretype.name[:10]} {resultstype.name[:10]}", start_row=1)

    @hybrid_property
    def sample_exclude_order(self) -> List[dict]:
        """
        Export column order: the stored list, or defaults if none is stored.

        NOTE: Kept cheap on purpose. details_dict reads every hybrid, so this runs on every to_pydantic() of this
        procedure type. Finding extra fields on existing samples is in discover_write_exclude_order().
        """
        return self._sample_exclude_order or []
        
    @sample_exclude_order.setter
    def sample_exclude_order(self, value: List[dict]):
        if value is None:
            value = []
        self.validate_write_exclude(value)
        self._sample_exclude_order = value

    @sample_exclude_order.expression
    def sample_exclude_order(cls):
        # NOTE: On the class, return the backing column. The getter is for instances only: run on the class, its
        # sorted() walks the JSON column by index forever (column[0], column[1], ... never end).
        return cls._sample_exclude_order
    
    @hybrid_property
    def info_exclude_order(self) -> List[dict]:
        """
        Export column order: the stored list, or defaults if none is stored.

        NOTE: Kept cheap on purpose. details_dict reads every hybrid, so this runs on every to_pydantic() of this
        procedure type. Finding extra fields on existing samples is in discover_write_exclude_order().
        """
        return self._info_exclude_order or []

    @info_exclude_order.setter
    def info_exclude_order(self, value):
        if value is None:
            value = []
        self.validate_write_exclude(value)
        self._info_exclude_order = value

    @info_exclude_order.expression
    def info_exclude_order(cls):
        # NOTE: On the class, return the backing column. The getter is for instances only: run on the class, its
        # sorted() walks the JSON column by index forever (column[0], column[1], ... never end).
        return cls._info_exclude_order

    def info_exclude(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return [item['name'] for item in self.info_exclude_order if not item[caller]]

    def info_order(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        prelim = [item for item in self.info_exclude_order if item[caller]]
        return [item['name'] for item in  sorted(prelim, key=lambda x: x['index'])]

    def sample_exclude(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return [item['name'] for item in self.sample_exclude_order if not item[caller]]

    def sample_order(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        prelim = [item for item in self.sample_exclude_order if item[caller]]
        return [item['name'] for item in  sorted(prelim, key=lambda x: x['index'])]


class ProcedureType(BaseClass):
    """
    Represents a category of procedure and its permitted reagents, equipment, results, and submission types.

    :ivar id: Primary key identifier for the procedure type
    :vartype id: int
    :ivar name: Unique procedure type name
    :vartype name: str
    :ivar plate_columns: Number of plate columns
    :vartype plate_columns: int
    :ivar plate_rows: Number of plate rows
    :vartype plate_rows: int
    :ivar plate_cost: Cost per procedure plate
    :vartype plate_cost: float
    :ivar _procedure: Related Procedure instances
    :vartype _procedure: list[Procedure]
    :ivar _submissiontype: Related SubmissionType objects
    :vartype _submissiontype: list[SubmissionType]
    :ivar _resultstype: Related ResultsType objects
    :vartype _resultstype: list[ResultsType]
    :ivar _discount: Related Discount objects
    :vartype _discount: list[Discount]
    :ivar proceduretypeequipmentroleassociation: Equipment role associations
    :vartype proceduretypeequipmentroleassociation: list[ProcedureTypeEquipmentRoleAssociation]
    :ivar _equipmentrole: Association proxy to EquipmentRole
    :vartype _equipmentrole: list[EquipmentRole]
    :ivar proceduretypereagentroleassociation: Reagent role associations
    :vartype proceduretypereagentroleassociation: list[ProcedureTypeReagentRoleAssociation]
    :ivar _reagentrole: Association proxy to ReagentRole
    :vartype _reagentrole: list[ReagentRole]
    """
    id = Column(INTEGER, primary_key=True)
    name = Column(String(64), nullable=False, unique=True)
    plate_columns = Column(INTEGER, default=0)
    plate_rows = Column(INTEGER, default=0)
    plate_cost = Column(FLOAT(2), default=0.00)
    _sample_exclude_order = Column(JSON, default=[])
    _info_exclude_order = Column(JSON, default=[])
    _reagent_exclude_order = Column(JSON, default=[])
    _equipment_exclude_order = Column(JSON, default=[])
    # NOTE: One preceding type, any number of following types. Both sides are views of preceding_proceduretype_id,
    #  which lives on the FOLLOWING type, so a link is stored once and the two sides can't disagree.
    preceding_proceduretype_id = Column(INTEGER, ForeignKey("_proceduretype.id", name="fk_ptpreceding_id", ondelete='SET NULL'))
    _preceding_proceduretype = relationship("ProcedureType", remote_side=[id], foreign_keys=[preceding_proceduretype_id],
                                            back_populates="_following_proceduretype")  #: The type this one is derived from.
    _following_proceduretype = relationship("ProcedureType", foreign_keys=[preceding_proceduretype_id],
                                              back_populates="_preceding_proceduretype")  #: Types that can be derived from this one.
    _derive_settings = Column(JSON)

    _procedure = relationship("Procedure",
                             back_populates="_proceduretype", cascade="all, delete-orphan")  #: Concrete control of this type.

    _submissiontype = relationship("SubmissionType", back_populates="_proceduretype",
                                  secondary=submissiontype_proceduretype)  #: run this kittype was used for

    proceduretyperesultstypeassociation = relationship(
        "ProcedureTypeResultsTypeAssociation",
        back_populates="_proceduretype",
        cascade="all, delete-orphan"
    )

    _resultstype = association_proxy("proceduretyperesultstypeassociation", "_resultstype",
                                      creator=lambda resultstype: ProcedureTypeResultsTypeAssociation(resultstype=resultstype))  #: run this kittype was used for
    
    _discount = relationship("Discount", back_populates="_proceduretype")

    proceduretypeequipmentroleassociation = relationship(
        "ProcedureTypeEquipmentRoleAssociation",
        back_populates="_proceduretype",
        cascade="all, delete-orphan"
    )  #: Association of equipmentroles

    _equipmentrole = association_proxy("proceduretypeequipmentroleassociation", "_equipmentrole",
                                       creator=lambda equipmentrole: ProcedureTypeEquipmentRoleAssociation(equipmentrole=equipmentrole))  #: Proxy of equipmentrole associations

    proceduretypereagentroleassociation = relationship(
        "ProcedureTypeReagentRoleAssociation",
        back_populates="_proceduretype",
        cascade="all, delete-orphan"
    )

    _reagentrole = association_proxy("proceduretypereagentroleassociation", "_reagentrole",
                                     creator=lambda reagentrole: ProcedureTypeReagentRoleAssociation(reagentrole=reagentrole))  #: Proxy of reagentrole associations

    def __init__(self, *args, **kwargs):
        """
        Resolve shorthand inputs (strings/dicts) for proceduretype and reagentrole
        into actual model instances before setting attributes. This allows callers
        to pass names like 'Omega Bacterial Extraction' and have the association
        properly wired.
        """
        procedure = kwargs.pop('procedure', None)
        submissiontype = kwargs.pop('submissiontype', None)
        resultstype = kwargs.pop('resultstype', None)
        equipmentrole = kwargs.pop('equipmentrole', None)
        reagentrole = kwargs.pop('reagentrole', None)
        # Call SQLAlchemy/dataclass init first to avoid missing internal setup
        super().__init__(*args, **kwargs)
        # Resolve proceduretype
        if procedure is not None:
            try:
                self.procedure = procedure
            except Exception:
                logger.error(f"Couldn't set procedure to {procedure} for {self.__class__.__qualname__} with name {self.name}")
        # Resolve submissiontype
        if submissiontype is not None:
            try:
                self.submissiontype = submissiontype
            except Exception:
                logger.error(f"Couldn't set submissiontype to {submissiontype} for {self.__class__.__qualname__} with name {self.name}")
        else:
            self.submissiontype = ["Default SubmissionType"]
        if resultstype is not None:
            try:
                self.resultstype = resultstype
            except Exception:
                logger.error(f"Couldn't set resultstype to {resultstype} for {self.__class__.__qualname__} with name {self.name}")
        # Resolve equipmentrole
        if equipmentrole is not None:
            try:
                self.equipmentrole = equipmentrole
            except Exception:
                logger.error(f"Couldn't set equipmentrole to {equipmentrole} for {self.__class__.__qualname__} with name {self.name}")
        # Resolve reagentrole
        if reagentrole is not None:
            try:
                self.reagentrole = reagentrole
            except Exception:
                logger.error(f"Couldn't set reagentrole to {reagentrole} for {self.__class__.__qualname__} with name {self.name}")

    @hybrid_property
    def equipmentrole(self):
        """
        Get the list of EquipmentRole objects associated with this procedure type.

        :return: List of EquipmentRole objects associated with this procedure type.
        :rtype: List[EquipmentRole]
        """
        return self._equipmentrole
    
    @equipmentrole.setter
    def equipmentrole(self, value: List[str | dict | EquipmentRole | PydEquipmentRole | ProcedureTypeEquipmentRoleAssociation]):
        """
        Set the equipmentrole by parsing a list of input values.

        :param value: List of equipment roles to parse.
        :type value: List[str | dict | EquipmentRole | PydEquipmentRole | ProcedureTypeEquipmentRoleAssociation]
        """
        from backend.validators.pydant import PydEquipmentRole
        value = iterable_enforcer(value, pass_dict=False)
        list_ = []
        for item in value:
            match item:
                # NOTE: A string is assumed to be an existing association
                case str():
                    try:
                        output = next((assoc for assoc in self.proceduretypeequipmentroleassociation if assoc.equipmentrole.name==item))
                    except StopIteration:
                        logger.error(f"Couldn't find {item} in {[eq.equipmentrole.name for eq in self.proceduretypeequipmentroleassociation]}")
                        output = ProcedureTypeEquipmentRoleAssociation(equipmentrole=item, proceduretype=self)
                case EquipmentRole():
                    output = ProcedureTypeEquipmentRoleAssociation(equipmentrole=item, proceduretype=self, **{k: v for k, v in item.details_dict.items() if k not in ['equipmentrole', 'proceduretype', 'name']})
                case PydEquipmentRole():
                    output = ProcedureTypeEquipmentRoleAssociation(equipmentrole=item, proceduretype=self, **{k: v for k, v in item.raw_pydantic_dict.items() if k not in ['equipmentrole', 'proceduretype', 'name']})
                case dict():
                    output = ProcedureTypeEquipmentRoleAssociation(equipmentrole=item, proceduretype=self, **{k: v for k, v in item.items() if k not in ['equipmentrole', 'proceduretype', 'name']})
                case ProcedureTypeEquipmentRoleAssociation():
                    output = item
                case _:
                    logger.error(f"Unmatched value {item} for {self.__class__.__qualname__}._equipmentrole")
                    continue
            if isinstance(output, ProcedureTypeEquipmentRoleAssociation):
                if output not in list_:
                    list_.append(output)
            else:
                logger.error(f"Couldn't add {output} to {self.__class__.__qualname__}._equipmentrole")
        self.proceduretypeequipmentroleassociation = list_
            
    @hybrid_property
    def reagentrole(self):
        """
        Get the list of ReagentRole objects associated with this procedure type.

        :return: list of ReagentRole objects associated with this procedure type.
        :rtype: List[ReagentRole]
        """
        return self._reagentrole    
    
    @reagentrole.setter
    def reagentrole(self, value):
        """
        Set the reagentroles by parsing a list of input values.

        :param value: List of reagent roles to parse.
        :type value: List[str | dict | ReagentRole | PydReagentRole | ProcedureTypeReagentRoleAssociation]
        """
        from backend.validators.pydant import PydReagentRole
        value = iterable_enforcer(value, pass_dict=False)
        list_ = []
        for item in value:
            match item:
                # NOTE: A string is assumed to be an existing association
                case str():
                    try:
                        output = next((assoc for assoc in self.proceduretypereagentroleassociation if assoc.reagentrole.name==item))
                    except StopIteration:
                        logger.error(f"Couldn't find {item} in {[eq.reagent.name for eq in self.proceduretypereagentroleassociation]}")
                        output = ProcedureTypeReagentRoleAssociation(reagentrole=item, proceduretype=self)
                case ReagentRole():
                    output = ProcedureTypeReagentRoleAssociation(reagentrole=item, proceduretype=self, **{k: v for k, v in item.details_dict.items() if k not in ['name', 'proceduretype']})
                case PydReagentRole():
                    output = ProcedureTypeReagentRoleAssociation(reagentrole=item, proceduretype=self, **{k: v for k, v in item.raw_pydantic_dict.items() if k not in ['name', 'proceduretype']})
                case dict():
                    output = ProcedureTypeReagentRoleAssociation(reagentrole=item, proceduretype=self, **{k: v for k, v in item.items() if k not in ['name', 'proceduretype']})
                case ProcedureTypeReagentRoleAssociation():
                    output = item
                case _:
                    logger.error(f"Unmatched value {type(item)} for {self.__class__.__qualname__}._reagentrole")
                    continue
            if isinstance(output, ProcedureTypeReagentRoleAssociation):
                if output not in list_:
                    list_.append(output)
            else:
                logger.error(f"Couldn't add {item} to {self.__class__.__qualname__}._reagentrole")
        self.proceduretypereagentroleassociation = list_

    @hybrid_property
    def resultstype(self):
        """
        Get the list of ResultsType objects associated with this procedure type.

        :return: list of ResultsType objects associated with this procedure type.
        :rtype: List[ResultsType]
        """
        return self._resultstype

    @resultstype.setter
    def resultstype(self, value: List[str | dict | ResultsType | PydResultsType | ProcedureTypeResultsTypeAssociation]):
        """
        Set the resultstype by parsing a list of input values:

        :param value: List of results types to parse.
        :type value: List[str | dict | ResultsType | PydResultsType | ProcedureTypeResultsTypeAssociation]
        """
        from backend.validators.pydant import PydResultsType
        # if value is None:
        #     value = []
        # if not isinstance(value, list):
        #     value = [value]
        value = iterable_enforcer(value, pass_dict=False)
        list_ = []
        for item in value:
            match item:
                case str():
                    output = ResultsType.query(name=item, limit=1)
                case dict():
                    output = ResultsType.query_or_create(**item)
                case PydResultsType():
                    output = item.to_sql(update=False)
                case ResultsType():
                    output = item
                case ProcedureTypeResultsTypeAssociation():
                    output = item
                case _:
                    logger.error(f"Unmatched value {item} for {self.__class__.__qualname__}.resultstype.")
                    continue
            if isinstance(output, tuple):
                output = output[0]
            if isinstance(output, ResultsType):
                # NOTE: Keep the existing pairing for a results type already on this procedure type: a new one would
                #  throw away its settings (order lists, saved_settings, parser / detail kwargs) on every save.
                assoc = next((existing for existing in self.proceduretyperesultstypeassociation
                            if existing.resultstype is output), None) \
                    or ProcedureTypeResultsTypeAssociation(resultstype=output, proceduretype=self)
                if assoc not in list_:
                    list_.append(assoc)
            elif isinstance(output, ProcedureTypeResultsTypeAssociation):
                if output not in list_:
                    list_.append(output)
            else:
                logger.error(f"Could not add {type(output)} to {self.__class__.__qualname__}._resultstype")
        self.proceduretyperesultstypeassociation = list_
    
    @hybrid_property
    def submissiontype(self):
        """
        Get the list of SubmissionType objects associated with this procedure type.

        :return: list of SubmissionType objects associated with this procedure type.
        :rtype: List[SubmissionType]
        """
        return self._submissiontype

    @submissiontype.setter
    def submissiontype(self, value):
        """
        Set the submissiontype by parsing a list of input values.

        :param value: List of submission types to parse.
        :type value: List[str | dict | SubmissionType | PydSubmissionType]
        """
        from backend.validators.pydant import PydSubmissionType
        # if value is None:
        #     value = []
        # if not isinstance(value, list):
        #     value = [value]
        value = iterable_enforcer(value, pass_dict=False)
        list_ = []
        for item in value:
            match item:
                case str():
                    output = SubmissionType.query(name=item, limit=1)
                case dict():
                    output = SubmissionType.query_or_create(**item)
                case PydSubmissionType():
                    output = item.to_sql(update=False)
                case SubmissionType():
                    output = item
                case _:
                    logger.error(f"Unmatched value {item} for {self.__class__.__qualname__}._submissiontype")
                    continue
            if isinstance(output, tuple):
                output = output[0]
            if isinstance(output, SubmissionType):
                list_.append(output)
            else:
                logger.error(f"Could not add {type(output)} to {self.__class__.__qualname__}._submissiontype")
        # NOTE: Ensure this has access to "Default SubmissionType"
        # check_subtypes = [st.name for st in list_]
        check_subtypes = list_names(list_)
        if "Default SubmissionType" not in check_subtypes:
            default, _ = SubmissionType.query_or_create(name="Default SubmissionType")
            list_.append(default)
        self._submissiontype = list_
        
    @hybrid_property
    def procedure(self):
        """
        Get the Procedure objects of this procedure type.

        :return: List of Procedure objects that are of this procedure type.
        :rtype: List[Procedure]
        """
        return self._procedure

    @procedure.setter
    def procedure(self, value):
        """
        Set the procedures by parsing a list of input values.

        :param value: List of procedures to parse.
        :type value: List[str | dict | Procedure | PydProcedure]
        """
        from backend.validators.pydant import PydProcedure
        # if not isinstance(value, list):
        #     value = [value]
        value = iterable_enforcer(value, pass_dict=False)
        list_ = []
        for item in value:
            match item:
                case str():
                    output = Procedure.query(name=item, limit=1)
                case dict():
                    output = Procedure.query_or_create(**item)
                case PydProcedure():
                    output = item.to_sql(update=False)
                case Procedure():
                    output = item
                case _:
                    logger.error(f"Unmatched value {item} for {self.__class__.__qualname__}._procedure")
                    continue
            if isinstance(output, tuple):
                output = output[0]
            if isinstance(output, Procedure):
                if output not in list_:
                    list_.append(output)
            else:
                logger.error(f"Could not add {type(output)} to {self.__class__.__qualname__}.procedure")
        self._procedure = list_

    @hybrid_property
    def discount(self):
        """
        Get discounts associated with this procedure type and client labs.

        :return: List of discounts applied to this procedure type. Client lab agnositic.
        :rtype: List[Discount]
        """
        return self._discount

    @discount.setter
    def discount(self, value: List[dict | Discount]):
        """
        Set discounts for this procedure type by parsing a list of input values.

        :param value: List of input discount objects.
        :type value: List[dict | Discount]
        """
        # if not isinstance(value, list):
        #     value = [value]
        value = iterable_enforcer(value, pass_dict=False)
        list_ = []
        for item in value:
            match item:
                case dict():
                    output = Discount.query_or_create(**item)
                case Discount():
                    output = item
                case _:
                    logger.error(f"Unmatched value {item} for {self.__class__.__qualname__}._discount")
                    continue
            if isinstance(output, tuple):
                output = output[0]
            if isinstance(output, Discount):
                if output not in list_:
                    list_.append(output)
            else:
                logger.error(f"Could not add {type(output)} to {self.__class__.__qualname__}._discount")
        self._discount = list_

    @property
    def derive_settings(self):
        return self._derive_settings or {}

    @classmethod
    def _proceduretype_by_name(cls, value) -> "ProcedureType | None":
        """
        One ProcedureType from a name, dict, PydProcedureType or ProcedureType; None for blank / "NA".
        NOTE: Exact name match: ProcedureType.query matches by prefix (istartswith), so "DNA" would find "DNA Extraction".
        """
        from backend.validators.pydant import PydProcedureType
        match value:
            case None | "" | "NA":
                return None
            case ProcedureType():
                return value
            case PydProcedureType():
                value = value.name
            case dict():
                value = value.get("name")
        found = cls.__database_session__.query(cls).filter(cls.name == value).first()
        if found is None:
            raise ValueError(f"No procedure type named {value!r}.")
        return found

    def _upstream(self) -> List["ProcedureType"]:
        """
        This type's preceding type, its preceding type, and so on, for cycle checks.
        """
        chain, current = [], self._preceding_proceduretype
        while current is not None and current not in chain:
            chain.append(current)
            current = current._preceding_proceduretype
        return chain

    def _downstream(self) -> List["ProcedureType"]:
        """
        Every type derived from this one, at any depth, for cycle checks.
        """
        found, todo = [], list(self._following_proceduretype)
        while todo:
            item = todo.pop()
            if item not in found:
                found.append(item)
                todo.extend(item._following_proceduretype)
        return found

    @hybrid_property
    def preceding_proceduretype(self):
        """
        The type this one is derived from (Derive on its procedures makes this type).
        """
        return self._preceding_proceduretype

    @preceding_proceduretype.setter
    def preceding_proceduretype(self, value):
        target = self._proceduretype_by_name(value)
        if target is not None and (target is self or target in self._downstream()):
            raise ValueError(f"{target.name} can't precede {self.name}: it would make a loop.")
        self._preceding_proceduretype = target

    @hybrid_property
    def following_proceduretype(self):
        """
        Types that can be derived from this one.
        """
        return self._following_proceduretype

    @following_proceduretype.setter
    def following_proceduretype(self, value):
        list_ = []
        for item in iterable_enforcer(value, pass_dict=False):
            target = self._proceduretype_by_name(item)
            if target is None or target in list_:
                continue
            if target is self or target in self._upstream():
                raise ValueError(f"{target.name} can't follow {self.name}: it would make a loop.")
            list_.append(target)
        # NOTE: A type has one preceding type, so adding one here moves it from any other type's list.
        self._following_proceduretype = list_

    @classmethod
    @setup_lookup
    def query(cls, 
              id: int | None = None, 
              name: str | None = None, 
              limit: int = 0,
              **kwargs):
        """
        Lookup procedure types by id or name.

        :param id: Procedure type id. Defaults to None.
        :type id: int | None
        :param name: Procedure type name or prefix. Defaults to None.
        :type name: str | None
        :param limit: Maximum number of results to return (0 = all). Defaults to 0.
        :type limit: int
        :return: ProcedureType or list of ProcedureTypes matching filter.
        :rtype: ProcedureType | List[ProcedureType]
        """
        query: Query = cls.__database_session__.query(cls)
        match id:
            case int():
                query = query.filter(cls.id == id)
                limit = 1
            case _:
                pass
        match name:
            case str():
                # NOTE: Updated to startswith to enable search using truncated excel tab names.
                # Possible problem: Another procedure starts with same string.
                query = query.filter(cls.name.istartswith(name))
                limit = 1
            case _:
                pass
        return cls.execute_query(query=query, limit=limit, **kwargs)

    def construct_dummy_procedure(self, run: Optional[Run] = None, source: Optional[Procedure] = None) -> PydProcedure:
        """
        Creates a blank procedure of this procedure type associated with an optional run.

        :param run: Optional parent Run for the dummy procedure.
        :type run: Run
        """
        from backend.db.models.procedures import layouts
        if source is None:
            Creator = layouts.FromPrevious
        else:
            name = next(iter(self.derive_settings), "FromPrevious")
            Creator = getattr(layouts, name, None) or layouts.FromPrevious
        return Creator(proceduretype=self, source=source if source is not None else run).output_pyd()
    
    @property
    def ranked_plate(self) -> Dict[int, Tuple[int, int]]:
        """
        Create a ranked plate mapping from plate coordinates.

        :return: dictionary mapping rank to (row, column) coordinates.
        :rtype: dict[int, tuple[int, int]]
        """
        # NOTE: rows/columns
        matrix = nparray([[0 for yyy in range(1, self.plate_rows + 1)] for xxx in range(1, self.plate_columns + 1)])
        return {iii: (item[0][1] + 1, item[0][0] + 1) for iii, item in enumerate(ndenumerate(matrix), start=1)}

    @property
    def total_wells(self) -> int:
        """
        Gets the total number of wells in this procedure type's plate. Rows * Columns

        :return: Total number of wells
        :rtype: int 
        """
        return self.plate_rows * self.plate_columns

    @property
    def allowed_result_methods(self) -> List[dict]:
        """
        Return metadata dictionaries for all result methods allowed by this procedure type.

        :return: List of result method details dictionaries.
        :rtype: List[dict]
        """
        return [item.details_dict for item in self.resultstype]
    
    @property
    def preprocessing_methods(self) -> List[dict]:
        """
        Yield preprocessing controls for each allowed result method.

        :return: Generator yielding tuples of (label, function, ResultsType).
        :rtype: Iterator[tuple[str, callable, ResultsType]]
        """
        from backend.excel.writers import results_settings
        output = []
        for method in self.allowed_result_methods:
            settings_name = f"{method['name'].replace(' ', '')}Settings"
            results_type = next((item for item in self.resultstype if item.name == method['name']), None)
            if not results_type:
                continue
            try:
                func = getattr(results_settings, settings_name, None)
            except AttributeError:
                continue
            if not func:
                continue
            if func:
                output.append(dict(name=func.label, function=func, results_type=results_type))
        return output

    def load_resultstypeassoc_settings(self, resultstype: str | ResultsType | None = None, mode: ResultsMode = ResultsMode.PARSE) -> List[dict]:
        """
        Gets the results settings for this procedure type and the given results type.

        :param resultstype: The ResultsType of interest.
        :type resultstype: str | ResultsType
        :param mode: The mode to retrieve settings for. Parse or Write.
        :type mode: ResultsMode.PARSE | ResultsMode.WRITE
        :return: a dictionary of settings keys and values.
        :rtype: dict
        """
        resultstype = resultstype.name if isinstance(resultstype, ResultsType) else resultstype
        assoc = [rt for rt in self.proceduretyperesultstypeassociation]
        if resultstype:
            assoc = [rt for rt in self.proceduretyperesultstypeassociation if rt.resultstype.name == resultstype]
        # mode is an Enum, so we can use its value to access the corresponding attribute
        

        output = [thing for thing in [getattr(item, mode.value, None) for item in assoc] if thing]
        return output

    @hybrid_property
    def sample_exclude_order(self) -> List[dict]:
        """
        Export column order: the stored list, or defaults if none is stored.

        NOTE: Kept cheap on purpose. details_dict reads every hybrid, so this runs on every to_pydantic() of this
        procedure type. Finding extra fields on existing samples is in discover_write_exclude_order().
        """
        return self._sample_exclude_order or []

    @sample_exclude_order.setter
    def sample_exclude_order(self, value: List[dict]):
        """
        Sets exclude/order for this field. Uses validate_write_exclude for validation.

        :param value: List of {"details": bool, "index": int, "name": str, "writer": bool}.
        :type value: List[dict]
        """
        if value is None:
            value = []
        self.validate_write_exclude(value)
        self._sample_exclude_order = value

    @sample_exclude_order.expression
    def sample_exclude_order(cls):
        # NOTE: On the class, return the backing column. The getter is for instances only: run on the class, its
        # sorted() walks the JSON column by index forever (column[0], column[1], ... never end).
        return cls._sample_exclude_order

    @hybrid_property
    def info_exclude_order(self) -> List[dict]:
        """
        Export column order: the stored list, or defaults if none is stored.

        NOTE: Kept cheap on purpose. details_dict reads every hybrid, so this runs on every to_pydantic() of this
        procedure type. Finding extra fields on existing samples is in discover_write_exclude_order().
        """
        return self._info_exclude_order or []

    @info_exclude_order.setter
    def info_exclude_order(self, value):
        """
        Sets exclude/order for this field. Uses validate_write_exclude for validation.

        :param value: List of {"details": bool, "index": int, "name": str, "writer": bool}.
        :type value: List[dict]
        """
        if value is None:
            value = []
        self.validate_write_exclude(value)
        self._info_exclude_order = value

    @info_exclude_order.expression
    def info_exclude_order(cls):
        # NOTE: On the class, return the backing column. The getter is for instances only: run on the class, its
        # sorted() walks the JSON column by index forever (column[0], column[1], ... never end).
        return cls._info_exclude_order

    @hybrid_property
    def reagent_exclude_order(self) -> List[dict]:
        """
        Export column order: the stored list, or defaults if none is stored.

        NOTE: Kept cheap on purpose. details_dict reads every hybrid, so this runs on every to_pydantic() of this
        procedure type. Finding extra fields on existing samples is in discover_write_exclude_order().
        """
        return self._reagent_exclude_order or []

    @reagent_exclude_order.setter
    def reagent_exclude_order(self, value):
        """
        Sets exclude/order for this field. Uses validate_write_exclude for validation.

        :param value: List of {"details": bool, "index": int, "name": str, "writer": bool}.
        :type value: List[dict]
        """
        if value is None:
            value = []
        self.validate_write_exclude(value)
        self._reagent_exclude_order = value

    @reagent_exclude_order.expression
    def reagent_exclude_order(cls):
        # NOTE: On the class, return the backing column. The getter is for instances only: run on the class, its
        # sorted() walks the JSON column by index forever (column[0], column[1], ... never end).
        return cls._reagent_exclude_order

    @hybrid_property
    def equipment_exclude_order(self) -> List[dict]:
        """
        Export column order: the stored list, or defaults if none is stored.

        NOTE: Kept cheap on purpose. details_dict reads every hybrid, so this runs on every to_pydantic() of this
        procedure type. Finding extra fields on existing samples is in discover_write_exclude_order().
        """
        return self._equipment_exclude_order or []
        
    @equipment_exclude_order.setter
    def equipment_exclude_order(self, value):
        """
        Sets exclude/order for this field. Uses validate_write_exclude for validation.

        :param value: List of {"details": bool, "index": int, "name": str, "writer": bool}.
        :type value: List[dict]
        """
        if value is None:
            value = []
        self.validate_write_exclude(value)
        self._equipment_exclude_order = value

    @equipment_exclude_order.expression
    def equipment_exclude_order(cls):
        # NOTE: On the class, return the backing column. The getter is for instances only: run on the class, its
        # sorted() walks the JSON column by index forever (column[0], column[1], ... never end).
        return cls._equipment_exclude_order

    @hybrid_property
    def resultstype_info_exclude_order(self):
        return {i.resultstype.name: i.info_exclude_order for i in self.proceduretyperesultstypeassociation}

    @resultstype_info_exclude_order.setter
    def resultstype_info_exclude_order(self, value: dict):
        """
        Sets exclude/order for this field. Uses validate_write_exclude for validation.

        :param value: List of {"details": bool, "index": int, "name": str, "writer": bool}.
        :type value: List[dict]
        """
        if not isinstance(value, dict):
            raise ValueError(f"Improper value type: {type(value)} for setting results_info_exclude_order. Use dictionary")
        for key in value.keys():
            assoc = next((item for item in self.proceduretyperesultstypeassociation if item.resultstype.name == key), None)
            if assoc is not None:
                assoc.info_exclude_order = value.get(key, [])

    @hybrid_property
    def resultstype_sample_exclude_order(self):
        return {i.resultstype.name: i.sample_exclude_order for i in self.proceduretyperesultstypeassociation}

    @resultstype_sample_exclude_order.setter
    def resultstype_sample_exclude_order(self, value: dict):
        """
        Sets exclude/order for this field. Uses validate_write_exclude for validation.

        :param value: List of {"details": bool, "index": int, "name": str, "writer": bool}.
        :type value: List[dict]
        """
        if not isinstance(value, dict):
            raise ValueError(f"Improper value type: {type(value)} for setting results_info_exclude_order. Use dictionary")
        for key in value.keys():
            assoc = next((item for item in self.proceduretyperesultstypeassociation if item.resultstype.name == key), None)
            if assoc is not None:
                assoc.sample_exclude_order = value.get(key, [])

    def info_exclude(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return [item['name'] for item in self.info_exclude_order if not item[caller]]

    def info_order(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        prelim = [item for item in self.info_exclude_order if item[caller]]
        return [item['name'] for item in  sorted(prelim, key=lambda x: x['index'])]

    def sample_exclude(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return [item['name'] for item in self.sample_exclude_order if not item[caller]]

    def sample_order(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        prelim = [item for item in self.sample_exclude_order if item[caller]]
        return [item['name'] for item in  sorted(prelim, key=lambda x: x['index'])]

    def reagent_exclude(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return [item['name'] for item in self.reagent_exclude_order if not item[caller]]

    def reagent_order(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        prelim = [item for item in self.reagent_exclude_order if item[caller]]
        return [item['name'] for item in  sorted(prelim, key=lambda x: x['index'])]

    def equipment_exclude(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return [item['name'] for item in self.equipment_exclude_order if not item[caller]]

    def equipment_order(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        prelim = [item for item in self.equipment_exclude_order if item[caller]]
        return [item['name'] for item in  sorted(prelim, key=lambda x: x['index'])]

    def resultstype_info_exclude(self, caller: Literal["details", "writer"] = "details") -> Dict[str, List[str]]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        prelim = self.resultstype_info_exclude_order
        return {key: [item['name'] for item in value if not item[caller]] for key, value in prelim.items()}
    
    def resultstype_info_order(self, caller: Literal["details", "writer"] = "details") -> Dict[str, List[str]]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        prelim = self.resultstype_info_exclude_order
        return {key: [item['name'] for item in sorted(value, key=lambda x: x['index']) if item[caller]] for key, value in prelim.items()}

    def resultstype_sample_exclude(self, caller: Literal["details", "writer"] = "details") -> Dict[str, List[str]]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        prelim = self.resultstype_sample_exclude_order
        return {key: [item['name'] for item in value if not item[caller]] for key, value in prelim.items()}
    
    def resultstype_sample_order(self, caller: Literal["details", "writer"] = "details") -> Dict[str, List[str]]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        prelim = self.resultstype_sample_exclude_order
        return {key: [item['name'] for item in sorted(value, key=lambda x: x['index']) if item[caller]] for key, value in prelim.items()}


class Procedure(BaseClass):
    """
    Represents an executed procedure within a run.

    :ivar id: Primary key identifier for the procedure
    :vartype id: int
    :ivar repeat_of_id: Foreign key to a repeated procedure
    :vartype repeat_of_id: int
    :ivar _cost: Calculated cost for the procedure
    :vartype _cost: float
    :ivar _repeat_of: Reference to the repeated procedure
    :vartype _repeat_of: Procedure|None
    :ivar _started_date: Procedure start timestamp
    :vartype _started_date: datetime|None
    :ivar _completed_date: Procedure completion timestamp
    :vartype _completed_date: datetime|None
    :ivar technician: Technician name
    :vartype technician: str
    :ivar _results: Associated results records
    :vartype _results: list[Results]
    :ivar proceduretype_id: Foreign key to the procedure type
    :vartype proceduretype_id: int
    :ivar _proceduretype: Related ProcedureType object
    :vartype _proceduretype: ProcedureType|None
    :ivar run_id: Foreign key to the parent run
    :vartype run_id: int
    :ivar _run: Related Run object
    :vartype _run: Run|None
    :ivar proceduresampleassociation: Sample associations for this procedure
    :vartype proceduresampleassociation: list[ProcedureSampleAssociation]
    :ivar _sample: Association proxy to sample objects
    :vartype _sample: list[Sample]
    :ivar procedurereagentlotassociation: Reagent lot associations for this procedure
    :vartype procedurereagentlotassociation: list[ProcedureReagentLotAssociation]
    :ivar _reagentlot: Association proxy to reagent lots
    :vartype _reagentlot: list[ReagentLot]
    :ivar procedureequipmentassociation: Equipment associations for this procedure
    :vartype procedureequipmentassociation: list[ProcedureEquipmentAssociation]
    :ivar _equipment: Association proxy to equipment objects
    :vartype _equipment: list[Equipment]
    """
    id = Column(INTEGER, primary_key=True)  #: Primary key
    repeat_of_id = Column(INTEGER, ForeignKey("_procedure.id", name="fk_repeat_id"))
    _cost = Column(FLOAT(2), default=0.00)
    _repeat_of = relationship("Procedure", remote_side=[id])
    _started_date = Column(TIMESTAMP)
    _completed_date = Column(TIMESTAMP)
    technician = Column(String(64))  #: name of processing tech(s)
    _results = relationship("Results", back_populates="_procedure", uselist=True, cascade="all, delete-orphan")  #: Results from this procedure
    proceduretype_id = Column(INTEGER, ForeignKey("_proceduretype.id", ondelete="SET NULL",
                                                  name="fk_PRO_proceduretype_id"))  #: client lab id from _organizations))
    _proceduretype = relationship("ProcedureType", back_populates="_procedure")  #: ProcedureType of this procedure
    run_id = Column(INTEGER, ForeignKey("_run.id", ondelete="CASCADE",
                                        name="fk_PRO_basicrun_id"), nullable=False)  #: id of parent run, set to CASCADE on delete to remove procedures if run is deleted
    _run = relationship("Run", back_populates="_procedure")  #: Run this procedure is part of
    _comment = Column(MutableList.as_mutable(JSON))  #: user notes

    proceduresampleassociation = relationship(
        "ProcedureSampleAssociation",
        back_populates="_procedure",
        cascade="all, delete-orphan",
    )

    _sample = association_proxy("proceduresampleassociation", "_sample",
                                creator=lambda sample: ProcedureSampleAssociation(sample=sample))  #: Association proxy to Sample

    procedurereagentlotassociation = relationship(
        "ProcedureReagentLotAssociation",
        back_populates="_procedure",
        cascade="all, delete-orphan",
    )  #: Relation to ProcedureReagentAssociation

    _reagentlot = association_proxy("procedurereagentlotassociation", "_reagentlot",
                                    creator=lambda reagentlot: ProcedureReagentLotAssociation(reagentlot=reagentlot))  #: Association proxy to ReagentLot

    procedureequipmentassociation = relationship(
        "ProcedureEquipmentAssociation",
        back_populates="_procedure",
        cascade="all, delete-orphan"
    )  #: Relation to Equipment

    _equipment = association_proxy("procedureequipmentassociation", "_equipment")  #: Association proxy to RunEquipmentAssociation.equipment

    def __init__(self, *args, **kwargs):
        """
        Resolve shorthand inputs (strings/dicts) for proceduretype and reagentrole
        into actual model instances before setting attributes. This allows callers
        to pass names like 'Omega Bacterial Extraction' and have the association
        properly wired.
        """
        repeat_of = kwargs.pop('repeat_of', None)
        started_date = kwargs.pop('started_date', datetime.now())
        completed_date = kwargs.pop('completed_date', None)
        proceduretype = kwargs.pop('proceduretype', None)
        results = kwargs.pop('results', None)
        run = kwargs.pop('run', None)
        sample = kwargs.pop('sample', None)
        reagentlot = kwargs.pop('reagentlot', None)
        equipment = kwargs.pop('equipment', None)
        # Call SQLAlchemy/dataclass init first to avoid missing internal setup
        super().__init__(*args, **kwargs)
        # Resolve repeat_of
        if repeat_of is not None:
            try:
                self.repeat_of = repeat_of
            except Exception:
                logger.error(f"Couldn't set repeat_of to {repeat_of} for {self.__class__.__qualname__} with name {self.name}")
        # Resolve started_date
        if started_date is not None:
            try:
                self.started_date = started_date
            except Exception:
                logger.error(f"Couldn't set started_date to {started_date} for {self.__class__.__qualname__} with name {self.name}")
        if completed_date is not None:
            try:
                self.completed_date = completed_date
            except Exception:
                # fallback: store in misc_info if setter fails
                logger.error(f"Couldn't set completed_date to {completed_date} for {self.__class__.__qualname__} with name {self.name}")
        # Resolve proceduretype
        if proceduretype is not None:
            try:
                self.proceduretype = proceduretype
            except Exception:
                logger.error(f"Couldn't set proceduretype to {proceduretype} for {self.__class__.__qualname__} with name {self.name}")
        # Resolve results
        if results is not None:
            try:
                self.results = results
            except Exception:
                logger.error(f"Couldn't set results to {results} for {self.__class__.__qualname__} with name {self.name}")
        # Resolve run
        if run is not None:
            try:
                self.run = run
            except Exception:
                logger.error(f"Couldn't set run to {run} for {self.__class__.__qualname__} with name {self.name}")
        if sample is not None:
            try:
                self.sample = sample
            except Exception:
                logger.error(f"Couldn't set sample to {sample} for {self.__class__.__qualname__} with name {self.name}")
        # Resolve reagentlot
        if reagentlot is not None:
            try:
                self.reagentlot = reagentlot
            except Exception:
                logger.error(f"Couldn't set reagentlot to {reagentlot} for {self.__class__.__qualname__} with name {self.name}")
        # Resolve equipment
        if equipment is not None:
            try:
                self.equipment = equipment
            except Exception:
                logger.error(f"Couldn't set equipment to {equipment} for {self.__class__.__qualname__} with name {self.name}")
        self._comment = [] if self._comment is None else self._comment

    @hybrid_property
    def clientlab(self) -> str:
        """
        Retrives the client lab name of the original ClientSubmission

        :return: Client lab name.
        :rtype: str
        """
        return self.run.clientsubmission.clientlab.name

    @clientlab.expression
    def clientlab(cls):
        """
        Query the client lab name for the procedure via its related client submission.

        This SQL expression walks the procedure -> run -> client submission -> client lab
        relationship to return the name of the lab associated with the parent procedure.

        :return: SQLAlchemy scalar subquery yielding the client lab name.
        :rtype: sqlalchemy.sql.elements.ColumnElement
        """
        # 1. Import necessary components from SQLAlchemy
        from sqlalchemy import select
        # 2. Extract internal target tables from the relationships to build the joins safely
        RunTable = cls._run.property.mapper.class_
        ClientSubmissionTable = RunTable._clientsubmission.property.mapper.class_
        ClientLabTable = ClientSubmissionTable._clientlab.property.mapper.class_
        # 3. Construct a scalar subquery joining the paths back to the parent class ID
        return (
            select(ClientLabTable.name)
            .join(ClientSubmissionTable, ClientLabTable.id == ClientSubmissionTable.clientlab_id)
            .join(RunTable, ClientSubmissionTable.id == RunTable.clientsubmission_id)
            .where(RunTable.id == cls.run_id)
            .scalar_subquery()
        )

    @hybrid_property
    def name(self) -> str:
        """
        Gets the name of this procedure: "Run.name - ProcedureType.name - started_date"

        :return: "Run.name - ProcedureType.name - started_date"
        :rtype: str
        """
        try:
            run = self.run.name
        except AttributeError:
            run = "Unknown Run"
        try:
            proceduretype = self.proceduretype.name
        except AttributeError:
            proceduretype = "Unknown ProcedureType"
        try:
            # NOTE: Local time without the UTC offset, the same form name lookups (query(name=...)) match against;
            # a timezone-aware started_date would otherwise add "-06:00" and the procedure couldn't be found by name.
            started_date = self.started_date.replace(tzinfo=None).isoformat(timespec="minutes")
        except AttributeError:
            started_date = "NA"
        return f"{run} - {proceduretype} - {started_date}"  
    
    @name.expression
    def name(cls):
        """
        Generate the SQL expression for the procedure name.

        This expression concatenates the related run name,
        procedure type name query filtering and ordering.

        :param cls: Procedure model class.
        :type cls: type[Procedure]
        :return: SQL expression yielding the formatted procedure name.
        :rtype: sqlalchemy.sql.elements.ClauseElement
        """
        from backend.db.models import Run
        # Create an alias to avoid the recursive property lookup
        run_subquery = (
            select(Run.name)
            .where(Run.id==cls.run_id)
            .scalar_subquery()
        )
        proceduretype_subquery = (
            select(ProcedureType.name)
            .where(ProcedureType.id==cls.proceduretype_id)
            .scalar_subquery()
        )
        # Use func.coalesce or comma-separated args in func.concat to force the || operator
        return func.coalesce(run_subquery, "Unknown Run") + \
            " - " + \
            func.coalesce(proceduretype_subquery, "Unknown ProcedureType") + \
            " - " + \
            func.coalesce(func.strftime("%Y-%m-%dT%H:%M", cls._started_date), "NA")

    # @property
    # def hierarchy_name(self) -> str:
    #     """
    #     Constructs the submission-run-procedure order as a string.

    #     :returns: f"{self.run.hierarchy_name} - {self.name}"
    #     :rtype: str
    #     """
    #     name = " - ".join(self.name.split(" - ")[1:])
    #     return f"{self.run.hierarchy_name} - {name}"

    @hybrid_property
    def reagentlot(self):
        """
        Gets a list of reagent lots used in this procedure.

        :return: The list of reagent lots used for this procedure.
        :rtype: List[ReagentLot]
        """
        return self._reagentlot or []
    
    @reagentlot.setter
    def reagentlot(self, value: List[str | PydProcedureReagentLotAssociation | dict | ReagentLot | ProcedureReagentLotAssociation]):
        """
        Set the list of reagentlots for this procedure by parsing a list of inp ut objects.

        :param value: The input list of reagent lot objects.
        :type value: List[str | PydProcedureReagentLotAssociation | dict | ReagentLot | ProcedureReagentLotAssociation]
        """
        from backend.validators.pydant import PydProcedureReagentLotAssociation
        # if not isinstance(value, list):
        #     value = [value]
        value = iterable_enforcer(value, pass_dict=False)
        built = []  # Clear existing associations to prevent duplicates when resetting reagent lots
        # NOTE: No autoflush while building: each item's to_sql() queries, and a flush part-way would try to save
        # half-built associations ("not in session" warnings), as happened with the sample setter.
        session = object_session(self)
        with session.no_autoflush if session is not None else nullcontext():
            for item in value:
                match item:
                    case str():
                        try:
                            output = next((assoc for assoc in self.procedurereagentlotassociation if assoc.reagentlot.name==item))
                        except StopIteration:
                            logger.error(f"Couldn't find {item} in {[eq.reagentlot.name for eq in self.procedurereagentlotassociation]}")
                            output = ProcedureReagentLotAssociation(reagentlot=item, procedure=self)
                    case PydProcedureReagentLotAssociation():
                        # If the child Pydantic object has a reference to the parent, 
                        # update its internal reference to match the current live sql_instance first.
                        output = item.to_sql()
                    case dict():
                        output = ProcedureReagentLotAssociation(reagentlot=item, procedure=self, **{k: v for k, v in item.items() if k not in ['reagentlot', 'procedure']})
                    case ReagentLot():
                        output = ProcedureReagentLotAssociation(reagentlot=item, procedure=self)
                    case ProcedureReagentLotAssociation():
                        output = item
                    case _:
                        logger.error(f"Unmatched value {item} for {self.__class__.__qualname__}._reagentlot")
                        continue
                if isinstance(output, tuple):
                    output = output[0]
                if isinstance(output, ProcedureReagentLotAssociation):
                    if not self.already_in_collection(output, built):
                        built.append(output)
                else:
                    logger.error(f"Could not add {type(output)} to {self.__class__.__qualname__}._reagentlot")
            self.procedurereagentlotassociation = built    
        
    @hybrid_property
    def equipment(self):
        """
        Gets the list of equipment used in this procedure.

        :return: List of used equipment.
        :rtype: List[Equipment]
        """
        return self._equipment or []
    
    @equipment.setter
    def equipment(self, value: List[str | Equipment | PydEquipment | dict | ProcedureEquipmentAssociation | PydProcedureEquipmentAssociation]):
        """
        Sets the equipment used in this procedure by parsing a list of input objects.

        :param value: The input list of objects.
        :type value: List[str | Equipment | PydEquipment | dict | ProcedureEquipmentAssociation | PydProcedureEquipmentAssociation]
        """
        from backend.validators.pydant import PydEquipment, PydProcedureEquipmentAssociation
        # if not isinstance(value, list):
        #     value = [value]
        value = iterable_enforcer(value, pass_dict=False)
        built = []                                   # build into a temp list...
        # NOTE: No autoflush while building: each item's to_sql() queries, and a flush part-way would try to save
          # half-built associations ("not in session" warnings), as happened with the sample setter.
        session = object_session(self)
        with session.no_autoflush if session is not None else nullcontext():
            for item in value:
                match item:
                    case str():
                        output = ProcedureEquipmentAssociation(equipment=item)
                    case Equipment():
                        output = ProcedureEquipmentAssociation(equipment=item)
                    case PydEquipment():
                        output = ProcedureEquipmentAssociation(
                            equipment=item,
                            **{k: v for k, v in item.raw_pydantic_dict.items()
                            if k not in ['name', 'procedure', 'equipment']})
                    case dict():
                        output = ProcedureEquipmentAssociation(
                            equipment=item,
                            **{k: v for k, v in item.items()
                            if k not in ['name', 'procedure', 'equipment']})
                    case ProcedureEquipmentAssociation():
                        output = item
                    case PydProcedureEquipmentAssociation():
                        output = item.to_sql()
                    case _:
                        logger.error(f"Unmatched value {item} for {self.__class__.__qualname__}._equipment")
                        continue
                if isinstance(output, tuple):            # tolerate any legacy tuple return
                    output = output[0]
                if isinstance(output, ProcedureEquipmentAssociation):
                    if not self.already_in_collection(output, built):
                        built.append(output)
                else:
                    logger.error(f"Could not add {type(output)} to {self.__class__.__qualname__}._equipment")
            # ...then one atomic assignment. This replaces contents, sets each member's
            # back-ref to self via back_populates, and only runs if the whole list built
            # without raising. No clear-first window, and no double-add.
            self.procedureequipmentassociation = built

    @hybrid_property
    def sample(self):
        """
        Gets a list of samples used in this procedure.

        :return: List of samples.
        :rtype: List[Sample]
        """
        return self._sample
    
    @sample.setter
    def sample(self, value: List[str | PydProcedureSampleAssociation | Sample | PydSample | dict | ProcedureSampleAssociation]):
        """
        Sets the list of samples used in this procedure by parsing a list of input objects.

        :param value: Input list of objects.
        :type value: List[str | PydProcedureSampleAssociation | Sample | PydSample | dict | ProcedureSampleAssociation]
        """
        from ..submissions import ProcedureSampleAssociation, Sample
        from backend.validators.pydant import PydSample, PydProcedureSampleAssociation
        value = iterable_enforcer(value, pass_dict=False)
        # NOTE: Build the new list first and assign it once at the end, as the reagentlot/equipment setters do. This used
        # to empty proceduresampleassociation first and re-add as it went; if anything flushed in between (e.g. after
        # the procedure form committed a new reagent lot), the emptied-out associations were deleted as orphans, could
        # not be re-added ("Instance ... has been deleted"), and the procedure was saved with no samples.
        previous = list(self.proceduresampleassociation)
        made, built, seen = [], [], set()
        session = object_session(self)
        with session.no_autoflush if session is not None else nullcontext():
            for iii, item in enumerate(value, start=1):
                match item:
                    case str():
                        output = next((assoc for assoc in previous if assoc.sample.name == item), None)
                        if output is None:
                            logger.error(f"Couldn't find {item} in {[assoc.sample.name for assoc in previous]}")
                            output = ProcedureSampleAssociation(sample=item, procedure=self, rank=iii)
                    case PydProcedureSampleAssociation():
                        output = item.to_sql()
                    case Sample():
                        output = ProcedureSampleAssociation(sample=item, procedure=self, rank=item._misc_info.get("rank", iii))
                    case PydSample():
                        output = ProcedureSampleAssociation(sample=item, procedure=self, rank=getattr(item, "rank", iii), **{k: v for k, v in item.raw_pydantic_dict.items() if k not in ['name', 'rank', 'sample', 'procedure']})
                    case dict():
                        output = ProcedureSampleAssociation(sample=item, procedure=self, rank=item.get("rank", iii), **{k: v for k, v in item.items() if k not in ['name', 'rank', 'sample', 'procedure']})
                    case ProcedureSampleAssociation():
                        output = item
                        output.procedure_rank = iii
                    case _:
                        logger.error(f"Unmatched value {item} for {item.__class__.__qualname__}._sample")
                        continue
                if isinstance(output, tuple):
                    output = output[0]
                if not isinstance(output, ProcedureSampleAssociation):
                    logger.error(f"Could not add {output} to {self.__class__.__qualname__}._sample")
                    continue
                made.append(output)
                # NOTE: Skip empty plate wells. The old check included "" in startswith(...), which every string matches.
                sample_id = getattr(output.sample, "sample_id", None)
                if not sample_id or sample_id.lower() in ("na", "none") or sample_id.lower().startswith("blank"):
                    continue
                key = (sample_id, output.procedure_rank)
                if key in seen:
                    continue
                seen.add(key)
                if not self.already_in_collection(output, built):
                    built.append(output)
            self.proceduresampleassociation = built
        # NOTE: Unsaved associations made above but not kept (e.g. empty wells) are unhooked from their samples.
        self.discard_unsaved(previous + made, built)
        
    @hybrid_property
    def started_date(self) -> datetime:
        """
        Gets the date this procedure was started. Defaults to now.

        :return: Started date.
        :rtype: datetime
        """
        return self._started_date if self._started_date else datetime.now(tz=timezone)

    @started_date.setter
    def started_date(self, value: dict | SourcedField | str | datetime | date | int | None):
        """
        Sets the started date, using validators.shared.parse_optional_datetime to parse.

        :param value: Input datetime.
        :type value: dict | SourcedField | str | datetime | date | int | None
        """
        self._started_date = parse_optional_datetime(value)

    @hybrid_property
    def completed_date(self) -> datetime | None:
        """
        Gets the date this procedure was completed. Defaults to None.

        :return: Completed date.
        :rtype: datetime | None
        """
        return self._completed_date if self._completed_date else None

    @completed_date.setter
    def completed_date(self, value):
        """
        Sets the completed date, using validators.shared.parse_optional_datetime to parse.

        :param value: Input datetime.
        :type value: dict | SourcedField | str | datetime | date | int | None
        """
        self._completed_date = parse_optional_datetime(value)

    @hybrid_property
    def proceduretype(self):
        """
        Gets the procedure type of this procedure

        :return: the procedure type
        :rtype: ProcedureType
        """
        return self._proceduretype

    @proceduretype.setter
    def proceduretype(self, value: str | dict | PydProcedureType | ProcedureType):
        """
        Sets the procedure type of this procedure by parsing an input value

        :param value: The input procedure type.
        :type value: str | dict | PydProcedureType | ProcedureType
        """
        from backend.validators.pydant import PydProcedureType
        match value:
            case str():
                output = ProcedureType.query(name=value, limit=1)
            case dict():
                output = ProcedureType.query_or_create(**value)
            case PydProcedureType():
                output = value.to_sql(update=False)
            case ProcedureType():
                output = value
            case _:
                logger.error(f"Unmatched value {value} for {self.__class__.__qualname__}._proceduretype")
                return
        if isinstance(output, tuple):
            output = output[0]
        if isinstance(output, ProcedureType):
            self._proceduretype = output
        else:
            logger.error(f"Could not set {self.__class__.__qualname__}._proceduretype to {type(output)}")

    @hybrid_property
    def run(self):
        """
        Get the run this procedure belongs to.

        :return: This procedure's run.
        :rtype: Run
        """
        return self._run

    @run.setter
    def run(self, value: str | dict | PydRun | Run):
        """
        Set the parent run for this procedure by parsing an input object.

        :param value: The run input object.
        :type value: str | dict | PydRun | Run
        """
        from backend.validators.pydant import PydRun
        from backend.db.models.submissions import Run
        match value:
            case str():
                output = Run.query(name=value, limit=1)
            case dict():
                # If caller provided a clientsubmission object inside the dict, avoid
                # running Run.query_or_create which may build queries with pagination
                # applied earlier; instead construct a Run instance directly.
                output = Run.query_or_create(**value)
            case PydRun():
                output = value.to_sql(update=False)
            case Run():
                output = value
            case _:
                logger.error(f"Unmatched value {value} for {self.__class__.__qualname__}._run")
                return
        if isinstance(output, tuple):
            output = output[0]
        if isinstance(output, Run):
            self._run = output
        else:
            logger.error(f"Unable to set {self.__class__.__qualname__}._run to {type(output)}")
    
    @hybrid_property
    def results(self):
        """
        Gets the (non-sample) results for this procedure.

        :return: List of results objects without sample associations for this procedure.
        :rtype: List[Results]
        """
        return [result for result in self._results if not result.is_sample]  # filter out sample-level results, only return procedure-level results

    @results.setter
    def results(self, value: List[str | dict | PydResults | Results]):
        """
        Set results for this procedure by parsing a list of input objects.

        :param value: The list of input objects.
        :type value: List[str | dict | PydResults | Results]
        """
        from backend.validators.pydant import PydResults
        value = iterable_enforcer(value, pass_dict=False)
        list_ = []
        for item in value:
            match item:
                case str():
                    output = Results.query(name=item, limit=1)
                case dict():
                    output = Results.query_or_create(**item)
                case PydResults():
                    output = item.to_sql()
                case Results():
                    output = item
                case _:
                    logger.error(f"Unmatched value {item} for {self.__class__.__qualname__}._results")
                    continue
            if isinstance(output, tuple):
                output = output[0]
            if isinstance(output, Results):
                if not self.already_in_collection(output, list_):
                    list_.append(output)
            else:
                logger.error(f"Could not add {type(output)} to {self.__class__.__qualname__}._results")
        self._results = list_
    
    @hybrid_property
    def repeat_of(self):
        """
        Gets the original procedure this procedure is a repeat of (if any).

        :return: The original procedure.
        :rtype: Procedure
        """
        return self._repeat_of

    @repeat_of.setter
    def repeat_of(self, value: str | dict | PydProcedure | Procedure):
        """
        Set the original procedure this procedure is a repeat of by parsing an input value.

        :param value: The original procedure.
        :type value: Procedure
        """
        from backend.validators.pydant import PydProcedure
        match value:
            case str():
                output = Procedure.query(name=value, limit=1)
            case dict():
                output = Procedure.query_or_create(**value)
            case PydProcedure():
                output = value.to_sql(update=False)
                if isinstance(output, tuple):
                    output = output[0]
            case Procedure():
                output = value
            case None:
                output = None
            case _:
                raise ValueError(f"Unmatched value {value} for {self.__class__.__qualname__}._repeat_of")
        if isinstance(output, Procedure):
            self._repeat_of = output
        else:
            logger.error(f"Could not set {self.__class__.__qualname__}._repeat_of to {type(output)}")
    
    @hybrid_property
    def repeat(self) -> bool:
        """
        Get whether or not this procedure is a repeat.

        :return: True or False, this is a repeat.
        :rtype: bool
        """
        return self._repeat_of is not None

    @hybrid_property
    def cost(self) -> float:
        """
        Gets the calculated cost for this procedure.

        :return: The cost of this procedure.
        :rtype: float
        """
        return self._cost

    @property
    def info_results(self) -> Dict[str, dict]:
        """
        Gets the (non-sample) procedure level results for this procedure.

        :return: The results as a dictionary
        :rtype: Dict[str, dict]
        """
        resultstypes = list(dict.fromkeys([result.resultstype.name for result in self._results]))
        grouped_results: dict[str, Any] = {
            rt: [result.to_pydantic() for result in self._results
                 if (not result.is_sample) and (result.assoc_id is None) and (result.resultstype.name == rt)]
                 for rt in resultstypes
            }
        return {k:v for k, v in grouped_results.items() if v}

    @property
    def sample_results(self) -> Dict[str, list]:
        """
        Gets the sample level results for this procedure.

        :return: The results as a dictionary.
        :rtype: Dict[str, list]
        """
        grouped_results: dict[str, list] = {}
        for result in flatten_list([[result for result in item.results] for item in self.proceduresampleassociation]):
            if not result.is_sample:
                continue
            try:
                resultstype = result.resultstype.name
            except AttributeError:
                resultstype = "Unassigned ResultsType"
            grouped_results.setdefault(resultstype, []).append(result.to_pydantic())
        return grouped_results

    @property
    def grouped_results(self) -> Dict[str, dict[str, list]]:
        """Group procedure-level and sample-level results by resultstype.

        :return: dict keyed by resultstype, with nested "procedure" and "sample" result lists.
        :rtype: Dict[str, dict[str, list]]
        """
        grouped: dict[str, dict[str, list]] = {}
        procedure_groups = self.info_results
        sample_groups = self.sample_results

        all_resultstypes = list(dict.fromkeys([*procedure_groups, *sample_groups]))
        for resultstype in all_resultstypes:
            grouped[resultstype] = {
                "info": procedure_groups.get(resultstype, None),
                "sample": sample_groups.get(resultstype, []),
            }
        return grouped

    @hybrid_property
    def comment(self) -> List[dict]:
        """
        Gets all comments for this procedure:

        :return: A list of dictionaries with comment details and content.
        :return: List[dict]
        """
        if not self._comment:
            return []
        return [item for item in self._comment if all(key in ['user', 'text', 'time'] for key in item.keys())]
    
    @comment.setter
    def comment(self, value: dict | List[dict]):
        """
        Set comments by parsing an input value. Uses validators.shared.vet_comment to validate comment.

        :param value: Input comment or list of comments.
        :type value: dict | List[dict]
        """
        self._comment = vet_comment(value, current=self._comment)

    @classmethod
    @setup_lookup
    def query(cls, 
              id: int | None = None,
              name: str | None = None,
              proceduretype: str | ProcedureType | None = None,
              start_date: date | datetime | str | int | None = None,
              end_date: date | datetime | str | int | None = None, 
              limit: int = 0,
              **kwargs):
        """
        Lookup procedures by id, name, or date range.
        :param id: Procedure id. Defaults to None.
        :type id: int | None
        :param name: Procedure name or prefix. Defaults to None.
        :type name: str | None
        :param start_date: Start date for procedure start time. Defaults to None.
        :type start_date: date | datetime | str | int | None
        :param end_date: End date for procedure start time. Defaults to None.
        :type end_date: date | datetime | str | int | None
        :param limit: Maximum number of results to return (0 = all). Defaults to 0.
        :type limit: int
        :return: Procedure or list of Procedure objects matching filter.
        :rtype: Procedure | List[Procedure]
        """
        query: Query = cls.__database_session__.query(cls)
        if start_date is not None and end_date is None:
            logger.warning(f"Start date with no end date, using today.")
            end_date = date.today()
        if end_date is not None and start_date is None:
            # NOTE: this query returns a tuple of (object, datetime), need to get only datetime.
            start_date = cls.__database_session__.query(cls, func.min(cls.started_date)).first()[1]
            logger.warning(f"End date with no start date, using first procedure date: {start_date}")
        if start_date is not None:
            start_date = cls.rectify_query_date(start_date, timefill=TimeFill.MIN)
            end_date = cls.rectify_query_date(end_date, timefill=TimeFill.MAX)
            query = query.filter(cls.started_date.between(start_date, end_date))
        match proceduretype:
            case list():
                procedure_filters = []
                for pt in proceduretype:
                    if isinstance(pt, ProcedureType):
                        procedure_filters.append(cls.proceduretype == pt)
                    elif isinstance(pt, str):
                        procedure_filters.append(cls.proceduretype.name == pt)
                if procedure_filters:
                    query = query.filter(or_(*procedure_filters))
            case ProcedureType():
                query = query.filter(cls.proceduretype == proceduretype)
            case str():
                query = query.join(ProcedureType).filter(ProcedureType.name == proceduretype)
            case _:
                pass
        match id:
            case int():
                query = query.filter(cls.id == id)
                limit = 1
            case _:
                pass
        match name:
            case str():
                # NOTE: Updated to startswith to enable search using truncated excel tab names.
                # Possible problem: Another procedure starts with same string.
                query = query.filter(cls.name.istartswith(name))
                limit = 1
            case _:
                pass
        return super().query(query=query, limit=limit, **kwargs)

    @property
    def custom_context_events(self) -> List[str]:
        """
        Create a mapping of event names to handler methods for context menus.

        :return: list of context menu labels to callable methods.
        :rtype: List[str]
        """
        return ["Derive", "Preprocessing", "Add Results", "Edit", "Add Comment", "Show Details", "Delete"]

    def get_following_proceduretype(self):
        pass

    @property
    def run_samples(self) -> Generator:
        """
        Gets the samples associated with the parent run.

        :return: A generator yielding all run samples.
        :rtype: Generator
        """
        with self.run.__database_session__.no_autoflush:
            yield from [assoc.sample for assoc in self.run.runsampleassociation]

    @property
    def active_samples(self) -> Generator[dict, None, None]:
        """
        Gets the samples marked as active in this procedure.

        :return: A generator yielding all active samples.
        :rtype: Generator[dict, None, None]
        """
        for sample in self.proceduresampleassociation:
            if sample.sample.sample_id in [s.sample_id for s in self.run_samples]:
                # Create a shallow copy to safely modify the dictionary before yielding
                details = sample.details_dict.copy()
                details["active"] = True
                yield details

    @property
    def inactive_samples(self) -> Generator[dict, None, None]:
        """
        Gets the samples marked as inactive in this procedure.

        :return: A generator yielding all inactive samples.
        :rtype: Generator[dict, None, None]
        """
        a_s_names =  [s.get('sample', "") for s in self.active_samples]
        for sample in self.run_samples:
            if sample.sample_id in a_s_names:
                continue
            details = sample.details_dict.copy()
            details['active'] = False
            yield details

    @property
    def sample_count(self) -> int:
        """
        Gets the calculated number of samples in this procedure.

        :return: Length of the list of active samples.
        :rtype: int
        """
        return len(list(self.active_samples))

    def add_results(self, obj, resultstype_name: str, ui=None):
        """
        Add results for this procedure using a manager determined by resultstype_name.

        :param obj: Parent object owning the procedure UI.
        :type obj: Any
        :param resultstype_name: Name of the result type to add.
        :type resultstype_name: str
        :return: What was saved and what was skipped as already stored.
        :rtype: ResultsTally
        """
        resultstype = resultstype_name.replace(" ", "")
        logger.info(f"Add Results! {resultstype_name}")
        from backend.excel.managers import results
        from backend.validators.pydant import PydResults
        results_manager = getattr(results, f"{resultstype}Manager")
        # e.g. DiomniPCRManager
        # NOTE: Managers that take the results type's name (GelManager) get the one from the menu, so their results
        # are saved under it ("Gel") rather than the manager's default ("Gel Box"), which isn't a ResultsType.
        kwargs = dict(resultstype=resultstype_name) if "resultstype" in signature(results_manager).parameters else {}
        rs = results_manager(procedure=self.to_pydantic(), parent=obj, ui=ui, **kwargs)
        # NOTE: Managers that save their own results (QubitManager.sample_matcher) keep a tally; others start one here.
        tally = getattr(rs, "tally", None) or ResultsTally()
        # The general results info, like the run info from an exported Diomni PCR xlsx file.
        procedure_results = rs.procedure_as_pydantic
        # Actual per sample results.
        samples_results: Generator[PydResults] = rs.samples_as_pydantic
        if procedure_results:
            procedure_sql = procedure_results.to_sql()
        else:
            return tally
        if isinstance(procedure_sql, tuple):
            procedure_sql = procedure_sql[0]
        tally.save(procedure_sql)
        for sample in samples_results:
            sample_sql = sample.to_sql()
            if isinstance(sample_sql, tuple):
                sample_sql = sample_sql[0]
            # NOTE: If the sql comes back without an association, try to find one by row/column if available.
            if sample_sql.sampleprocedureassociation is None:
                if hasattr(sample, "row") and hasattr(sample, "column"):
                    logger.info(f"Sample {sample.name} has row {sample.row} and col {sample.column} falling back to row/col association search.")
                    pass
                else:
                    logger.error(f"Sample {sample.name} has no row/col attributes for procedure {self.name}, cannot find association.")
                    continue
                assoc = next((assoc for assoc in self.proceduresampleassociation if assoc.row == sample.row and assoc.column == sample.column), None)
                if assoc is None:
                    logger.warning(f"No association found for sample {sample.name} at row {sample.row} and col {sample.column}")
                    continue
                else:
                    sample_sql.sampleprocedureassociation = assoc
            sample_sql.is_sample = 1
            tally.save(sample_sql)
        return tally

    def remove_from_db(self) -> None:
        """
        Deletes this submission from the database, without any UI.

        :raises: SQLIntegrityError or SQLOperationalError if problem with commit.
        """
        self.procedureequipmentassociation = []
        self.procedurereagentlotassociation = []
        self.proceduresampleassociation = []
        self.__database_session__.delete(self)
        try:
            self.__database_session__.commit()
        except (SQLIntegrityError, SQLOperationalError, AlcIntegrityError, AlcOperationalError) as e:
            self.__database_session__.rollback()
            raise e
        
    # TODO: Convert references to details_dict_expand_fields calls so I can trim this down.
    @property
    def details_dict(self) -> dict:
        """
        Produce a JSON-serializable details dictionary for this procedure.

        :return: Detailed procedure metadata for serialization and UI display.
        :rtype: dict
        """
        output = super().details_dict
        output['results'] = [result.details_dict for result in self.results]
        output['sample'] = list(self.active_samples) + list(self.inactive_samples)
        output['reagent'] = [reagent.details_dict for reagent in self.procedurereagentlotassociation]
        output['equipment'] = [equipment.details_dict for equipment in self.procedureequipmentassociation]
        return output

    def to_pydantic(self, **kwargs) -> PydProcedure:
        """
        Convert this Procedure into its pydantic representation.

        :param kwargs: Additional keyword arguments for serialization.
        :type kwargs: dict
        :return: Pydantic procedure model representing this SQL object.
        :rtype: BaseModel
        """
        output = super().to_pydantic()
        output.sample = [item.to_pydantic() for item in self.proceduresampleassociation]
        output.run = self.run.to_pydantic()
        output.reagentlot = [item.to_pydantic() for item in self.procedurereagentlotassociation]
        output.equipment = [item.to_pydantic() for item in self.procedureequipmentassociation]
        output.info_results = [result.to_pydantic() for result in self._results if (not result.is_sample) and (result.assoc_id is None)] 
        output.sample_results = [result.to_pydantic() for result in self._results if (result.is_sample) and (result.assoc_id is not None)]
        return output

    def construct_pyd_procedure_for_creation(self) -> PydProcedure:
        """
        Return a widget-ready PydProcedure for ProcedureCreation.
        
        :return: A new PydProcedure with samples.
        :rtype: PydProcedure
        """
        from backend.validators.pydant import PydProcedure, PydProcedureSampleAssociation
        sample_list = []
        for assoc in self.proceduresampleassociation:
            sample = assoc.to_pydantic() if hasattr(assoc, "to_pydantic") else assoc
            if isinstance(sample, PydProcedureSampleAssociation):
                sample.row = assoc.row
                sample.column = assoc.column
                sample.rank = assoc.procedure_rank
                sample.enabled = getattr(assoc, "enabled", True)
                sample.control_type = ('positivecontrol' if sample.is_control == 1 else 'negativecontrol' if sample.is_control == -1 else 'sample')
            assert hasattr(sample, "sample_id")
            sample_list.append(sample)
        output = dict(
            proceduretype=self.proceduretype.to_pydantic() if hasattr(self.proceduretype, 'to_pydantic') else self.proceduretype,
            run=self.run.to_pydantic(),
            technician=self.technician,
            repeat=bool(self.repeat),
            repeat_of=self.repeat_of.to_pydantic() if self.repeat_of is not None else None,
            sample=sample_list,
            reagentlot=[item.to_pydantic() for item in self.procedurereagentlotassociation],
            equipment=[item.to_pydantic() for item in self.procedureequipmentassociation],
            results=[],
            started_date=self.started_date,
            completed_date=self.completed_date,
            sql_instance=self,
        )
        pyd = PydProcedure(**output)
        pyd.new = False
        pyd.active_reagentroles = [assoc.reagentrole.name for assoc in self.procedurereagentlotassociation]
        pyd.active_equipmentroles = [assoc.equipmentrole.name for assoc in self.procedureequipmentassociation]
        pyd.used_tips = {ass.equipmentrole.name: [tipslot.name for tipslot in ass.tipslot] for ass in self.procedureequipmentassociation} or {}
        return pyd
    
    @property
    def submissiontype(self):
        """
        Get the submission type of the parent of this procedure.

        :return: Parent submissiontype
        :rtype: SubmissionType
        """
        return self.run.clientsubmission.submissiontype

    def set_cost(self):
        """
        Calculate and store the total cost of this procedure.

        The cost includes reagent volumes, tip usage, and plate cost.

        :return: None
        """
        numbers_array = []
        for reagentlotassoc in self.procedurereagentlotassociation:
            reagent = reagentlotassoc.reagentlot.reagent
            cost_per_ml = reagent.cost_per_ml
            reagentrole = reagentlotassoc.reagentrole
            rr_reg_assoc = ReagentRoleReagentAssociation.query(reagent=reagent, reagentrole=reagentrole, limit=1)
            ml_per_sample = rr_reg_assoc.ml_used_per_sample
            numbers_array.append(cost_per_ml * ml_per_sample * len(self.sample))
        for equipmentassoc in self.procedureequipmentassociation:
            for tipassoc in equipmentassoc.tipslot:
                tip = tipassoc.tips
                cost_per_tip = tip.cost_per_tip
                numbers_array.append(cost_per_tip * len(self.sample))
        samples_cost = npsum(numbers_array)
        try:
            plate_cost = self.proceduretype.plate_cost or 0.00
        except AttributeError:
            plate_cost = 0.00
        self._cost = plate_cost + samples_cost

    def save(self):
        """
        Persist this procedure after recalculating cost and sample associations.

        :return: None
        """
        from backend.db.models import RunSampleAssociation
        self.set_cost()
        assert self.run is not None
        if hasattr(self, '_misc_info') and isinstance(self._misc_info, dict) and 'sample' in self._misc_info:
            try:
                self._misc_info['sample'] = self.sanitize_obj_for_json(self._misc_info['sample'])
            except TypeError:
                del self._misc_info['sample']
        super().save()
        with self.run.__database_session__.no_autoflush:
            run_samples = [assoc.sample for assoc in self.run.runsampleassociation]
        try:
            rank = max([item.run_rank for item in self.run.runsampleassociation])
        except AttributeError:
            rank = 0
        for iii, sampleassociation in enumerate(self.proceduresampleassociation, start=1):
            if not sampleassociation:
                logger.error(f"No association at rank {iii}")
                continue
            try:
                check = sampleassociation.sample.sample_id in [s.sample_id for s in run_samples]
            except AttributeError as e:
                logger.exception(f"Couldn't get sample_id due to {e}")
                check = True
            if not check:
                assoc = RunSampleAssociation(sample=sampleassociation.sample, run=self.run, rank=rank+iii)
                assoc.save()
        
    @property
    def column_count(self) -> int:
        """
        Calculate the number of unique columns in this procedure.

        :return: number of unique columns.
        :rtype: int
        """
        columns = set([assoc.column for assoc in self.proceduresampleassociation])
        return len(columns)
    
    @property
    def row_count(self) -> int:
        """
        Calculate the number of unique rows in this procedure.

        :return: number of unique rows.
        :rtype: int
        """
        columns = set([assoc.row for assoc in self.proceduresampleassociation])
        return len(columns)
    
    def update_last_useds(self):
        """
        Update 'last used' reagent lot metadata for each reagent role in this procedure.

        :return: None
        """
        for reagentlotassoc in self.procedurereagentlotassociation:
            reagentrole = reagentlotassoc.reagentrole
            proceduretype = self.proceduretype
            assoc = ProcedureTypeReagentRoleAssociation.query(proceduretype=proceduretype, reagentrole=reagentrole, limit=1)
            if assoc:
                try:
                    assoc.update_last_used(reagentlotassoc.reagentlot)
                except Exception as e:
                    logger.exception(f"Error updating last used for {assoc}: {e}")
            else:
                logger.error(f"Association not found for {reagentrole} and {proceduretype}")
                
    def load_results_settings(self, resultstype: str | ResultsType | None = None, mode: ResultsMode = ResultsMode.PARSE) -> dict:
        """
        Gets the results settings for this procedure type and the given results type.
        
        :param resultstype: The ResultsType of interest.
        :type resultstype: str | ResultsType
        :param mode: The mode to retrieve settings for. Parse or Write.
        :type mode: ResultsMode.PARSE | ResultsMode.WRITE
        :return: a dictionary of settings keys and values.
        :rtype: dict
        """
        try:
            return self.proceduretype.load_resultstypeassoc_settings(resultstype=resultstype, mode=mode)
        except AttributeError:
            return {}

    @property
    def parent_type(self):
        """
        Gets the "type" for this object.

        :returns: self.proceduretype
        :rtype: ProcedureType
        """
        return self.proceduretype

    def info_exclude(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.parent_type.info_exclude(caller = caller)

    def info_order(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.parent_type.info_order(caller = caller)

    def sample_exclude(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.parent_type.sample_exclude(caller = caller)

    def sample_order(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.parent_type.sample_order(caller = caller)

    def reagent_exclude(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.parent_type.reagent_exclude(caller = caller)

    def reagent_order(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.parent_type.reagent_order(caller = caller)

    def equipment_exclude(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.parent_type.equipment_exclude(caller = caller)

    def equipment_order(self, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.parent_type.equipment_order(caller=caller)

    def results_info_exclude(self, resultstype_name: str, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.parent_type.resultstype_info_exclude(caller = caller).get(resultstype_name, [])

    def results_info_order(self, resultstype_name: str , caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.parent_type.resultstype_info_order(caller = caller).get(resultstype_name, [])

    def results_sample_exclude(self, resultstype_name: str, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets keys to be excluded from either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.parent_type.resultstype_sample_exclude(caller = caller).get(resultstype_name, [])
    
    def results_sample_order(self, resultstype_name: str, caller: Literal["details", "writer"] = "details") -> List[str]:
        """
        Gets key order for either details or written files.

        :param caller: The type of object to exclude keys from.
        :type caller: Literal["details", "writer"]. Default "details"
        :returns: 'name' field for all items in exclude_order.
        :rtype: List[str]
        """
        return self.parent_type.resultstype_sample_order(caller = caller).get(resultstype_name, [])


@event.listens_for(Procedure.proceduresampleassociation, "append")
def _add_new_sample_association(procedure, association, initiator):
    """
    Puts a sample association into the session as soon as it's attached to a procedure that's already in one.

    SQLAlchemy 2.0 doesn't cascade backref-side additions, so an association for a brand-new sample (e.g. a control
    added on the plate map) otherwise stays outside the session; the next commit warns "not in session, add operation
    along 'Procedure.proceduresampleassociation' will not proceed" and drops it.
    """
    logger.info(f"sample association appended: {association}")
    session = object_session(procedure)
    if session is not None and association is not None and association not in session:
        session.add(association)


class Results(BaseClass):
    """
    Represents result metadata and values for a procedure or sample.

    :ivar id: Primary key identifier for the result
    :vartype id: int
    :ivar _result: JSON payload containing result values
    :vartype _result: dict
    :ivar _date_analyzed: Timestamp when the result was analyzed
    :vartype _date_analyzed: datetime|None
    :ivar procedure_id: Foreign key to parent procedure
    :vartype procedure_id: int
    :ivar _procedure: Parent Procedure object
    :vartype _procedure: Procedure
    :ivar assoc_id: Foreign key to sample association
    :vartype assoc_id: int|None
    :ivar _sampleprocedureassociation: Related ProcedureSampleAssociation object
    :vartype _sampleprocedureassociation: ProcedureSampleAssociation|None
    :ivar _img: Zip archive filename for image storage
    :vartype _img: str|None
    :ivar resultstype_id: Foreign key to ResultsType
    :vartype resultstype_id: int
    :ivar _resultstype: Related ResultsType object
    :vartype _resultstype: ResultsType
    """
    id = Column(INTEGER, primary_key=True)  #: primary key
    _result = Column(JSON)  #: Actual results
    _date_analyzed = Column(TIMESTAMP) #: Date the results were created. (Parsed from results sheet)
    procedure_id = Column(INTEGER, ForeignKey("_procedure.id", ondelete='SET NULL',
                                              name="fk_RES_procedure_id"))
    _procedure = relationship("Procedure", back_populates="_results")
    assoc_id = Column(INTEGER, ForeignKey("_proceduresampleassociation.id", ondelete='SET NULL',
                                          name="fk_RES_ASSOC_id")) #: ID of the proceduresampleassociation
    _sampleprocedureassociation = relationship("ProcedureSampleAssociation", back_populates="_results")
    _img = Column(String(128))
    _is_sample = Column(INTEGER, default=0)

    resultstype_id = Column(INTEGER, ForeignKey("_resultstype.id", ondelete='SET NULL',
                                              name="fk_RES_resultstype_id"))
    _resultstype = relationship("ResultsType", back_populates="_results")

    def __init__(self, *args, **kwargs):
        """
        Resolve shorthand inputs (strings/dicts) for proceduretype and reagentrole
        into actual model instances before setting attributes. This allows callers
        to pass names like 'Omega Bacterial Extraction' and have the association
        properly wired.
        """
        date_analyzed = kwargs.pop('date_analyzed', None)
        procedure = kwargs.pop('procedure', None)
        sampleprocedureassociation = kwargs.pop('sampleprocedureassociation', None)
        image = kwargs.pop('image', None)
        resultstype = kwargs.pop('resultstype', None)
        result = kwargs.pop('result', None)
        # Call SQLAlchemy/dataclass init first to avoid missing internal setup
        super().__init__(*args, **kwargs)
        # Resolve procedure
        if procedure is not None:
            try:
                self.procedure = procedure
            except Exception:
                logger.error(f"Couldn't set procedure to {procedure} for {self.__class__.__qualname__} with name {self.name}")
        # Resolve date_analyzed
        if date_analyzed is not None:
            try:
                self.date_analyzed = date_analyzed
            except Exception:
                logger.error(f"Couldn't set date_analyzed to {date_analyzed} for {self.__class__.__qualname__} with name {self.name}")
        # Resolve sampleprocedureassociation
        if sampleprocedureassociation is not None:
            try:
                self.sampleprocedureassociation = sampleprocedureassociation
            except Exception:
                logger.error(f"Couldn't set sampleprocedureassociation to {sampleprocedureassociation} for {self.__class__.__qualname__} with name {self.name}")
        # Resolve image
        if image is not None:
            try:
                self.image = image
            except Exception:
                pass
        # Resolve resultstype
        if resultstype is not None:
            try:
                self.resultstype = resultstype
            except Exception:
                logger.error(f"Couldn't set resultstype to {resultstype} for {self.__class__.__qualname__} with name {self.name}")
        # Resolve result
        if result is not None:
            try:
                self.result = result
            except Exception:
                logger.error(f"Couldn't set result to {result} for {self.__class__.__qualname__} with name {self.name}")

    # TODO: Enable query from sample_association in addition to procedure

    @hybrid_property
    def result(self) -> dict:
        """
        Get the result contents of this Results object.

        :return: self._result
        :rtype: dict
        """
        return self._result
    
    @result.setter
    def result(self, value: str | dict):
        """
        Set the result contents of this object.

        :param value: The results from a parser, input string, etc.
        :type value: str | dict
        """
        if isinstance(value, str):
            logger.error(f"Got string {value}")
            try:
                value = jloads(value)
            except JSONDecodeError as e:
                logger.exception(f"Error decoding JSON: {e}")
        match value:
            case dict():
                self._result = value
            case _:
                logger.error(f"Unmatched value for {self.__class__.__qualname__}._result: {type(value)}")
        
    @hybrid_property
    def name(self) -> str:
        """
        Get the name of this results object.

        :return: procedure.name - resultstype.name
        :rtype: str
        """
        try:
            assoc = self.procedure.name
        except AttributeError:
            assoc = "Unassigned Procedure Association"
        try:
            resultstype = self.resultstype.name
        except AttributeError:
            resultstype = "Unassigned ResultsType"
        return f"{assoc} - {resultstype}"
    
    @name.expression
    def name(cls):
        """
        Generate the SQL expression for the results name.

        This expression concatenates the related procedure name,
        results type name query filtering and ordering.

        :param cls: Results model class.
        :type cls: type[Results]
        :return: SQL expression yielding the formatted results name.
        :rtype: sqlalchemy.sql.elements.ClauseElement
        """
        procedure_subquery = (
            select(Procedure.name)
            .where(Procedure.id==cls.procedure_id)
            .correlate(cls)
            .scalar_subquery()
        )
        resultstype_subquery = (
            select(ResultsType.name)
            .where(ResultsType.id==cls.resultstype_id)
            .correlate(cls)
            .scalar_subquery()
        )
        # NOTE: Can't use f strings for this.
        return procedure_subquery + " - " + resultstype_subquery

    @hybrid_property
    def date_analyzed(self) -> datetime | None:
        """
        Get the date these results were analyzed. Defaults to None

        :return: Datetime these results were analyzed.
        :rtype: datetime | None
        """
        return self._date_analyzed if self._date_analyzed else None
    
    @date_analyzed.setter
    def date_analyzed(self, value: dict | SourcedField | str | datetime | date | int | None):
        """
        Set the date these results were analyzed. Uses validators.shared.parse_optional_datetime.

        :param value: Datetime these results were analyzed.
        :type value: dict | SourcedField | str | datetime | date | int | None
        """
        self._date_analyzed = parse_optional_datetime(value)

    @hybrid_property
    def resultstype(self):
        """
        Get the results type of these results. Defaults to "Unassigned ResultsType".

        :return: Results type as an object, or default string.
        :rtype: ResultsType | str
        """
        return self._resultstype or "Unassigned ResultsType"

    @resultstype.setter
    def resultstype(self, value: str | dict | PydResultsType | ResultsType):
        """
        Set the results type of these results by parsing an input object.

        :param value: Object to be parsed.
        :type value: str | dict | PydResultsType | ResultsType
        """
        from backend.validators.pydant import PydResultsType
        match value:
            case str():
                output = ResultsType.query(name=value, limit=1)
            case dict():
                output = ResultsType.query_or_create(**value)
            case PydResultsType():
                output = value.to_sql(update=False)
            case ResultsType():
                output = value
            case _:
                logger.error(f"Unmatched value {value} for {self.__class__.__qualname__}._resultstype")
                return
        if isinstance(output, tuple):
            output = output[0]
        if isinstance(output, ResultsType):
            self._resultstype = output
        else:
            logger.error(f"Could not set {self.__class__.__qualname__}._resultstype to {type(output)}")

    @hybrid_property
    def procedure(self):
        """
        Get the procedure associated with these results.

        :return: Associated procedure object.
        :rtype: Procedure
        """
        return self._procedure

    @procedure.setter
    def procedure(self, value: str | dict | PydProcedure | Procedure):
        """
        Set the procedure for these results by parsing an input object.

        :param value: Input object.
        :type value: str | dict | PydProcedure | Procedure
        """
        from backend.validators.pydant import PydProcedure
        match value:
            case str():
                output = Procedure.query(name=value, limit=1)
            case dict():
                output = Procedure.query_or_create(**value)
            case PydProcedure():
                output = value.to_sql(update=False)
            case Procedure():
                output = value
            case _:
                logger.error(f"Unmatched value {value} for procedure")
                return
        if isinstance(output, tuple):
            output = output[0]
        if isinstance(output, Procedure):
            self._procedure = output
        else:
            logger.error(f"Could not set {self.__class__.__qualname__}._procedure to {type(output)}")

    @hybrid_property
    def sampleprocedureassociation(self):
        """
        Get the sample/procedure association these results are attached to. Defaults to None.

        :return: sample/procedure association if any.
        :rtype: ProcedureSampleAssociation
        """
        return self._sampleprocedureassociation or None

    @sampleprocedureassociation.setter
    def sampleprocedureassociation(self, value: str | dict | PydSample | Sample | PydProcedureSampleAssociation | ProcedureSampleAssociation):
        """
        Set the sample/procedure association these results are attached to
        Input objects that are sample only will use self.procedure to set.

        :param value: The input ProcedureSampleAssociation or Sample object.
        :type value: str | dict | PydSample | Sample | PydProcedureSampleAssociation | ProcedureSampleAssociation
        """
        from backend.validators.pydant import PydProcedureSampleAssociation, PydSample
        from backend.db.models import ProcedureSampleAssociation, Sample
        try:
            proc = self.procedure
        except AttributeError as e:
            logger.critical(f"Could not get procedure for setting association in {self}.")
            raise e
        match value:
            case str():
                output = ProcedureSampleAssociation.query(sample=value, procedure=proc, limit=1)
            case dict():
                output = ProcedureSampleAssociation.query_or_create(**value)
            case PydSample() | Sample():
                output = ProcedureSampleAssociation(sample=value, procedure=proc)
            case PydProcedureSampleAssociation():
                output = value.to_sql(update=False)
            case ProcedureSampleAssociation():
                output = value
            case _:
                logger.error(f"Unmatched value {value} for {self.__class__.__qualname__}._sampleprocedureassociation")
                return
        if isinstance(output, tuple):
            output = output[0]
        if isinstance(output, ProcedureSampleAssociation):
            self._sampleprocedureassociation = output
            self.is_sample = 1
            self.assoc_id = output.id
            try:
                self.procedure = output.procedure
            except Exception as e:
                logger.exception(f"Problem setting procedure from sampleprocedureassociation: {e}")
        else:
            logger.error(f"Could not set {self.__class__.__qualname__}._sampleprocedureassociation to {output} of type {type(output)}")
    
    @property
    def sample_id(self) -> str | None:
        """
        Get the sample id of the sample these results are attached to (if any).

        :return: Sample id
        :rtype: str | None
        """
        if self.assoc_id:
            try:
                return self.sampleprocedureassociation.sample.sample_id
            except AttributeError:
                return None
        else:
            return None

    @property
    def img_zip_path(self) -> Path | None:
        """
        Gets the img_zip_path of the parent ResultsType.

        :return: ResultsType.img_zip_path if self.resultstype is not None.
        :rtype: Path | None
        """
        rt = self.resultstype
        if not isinstance(rt, ResultsType):
            return None
        else:
            return self.resultstype.img_zip_path

    @property
    def image(self) -> bytes | None:
        """
        Get the image associated with these results (if any).

        :return: image as bytes
        :rtype: bytes
        """
        if not self._img:
            return None
        else:
            dir = self.img_zip_path
        if not dir:
            return None
        try:
            assert dir.exists()
        except AssertionError:
            logger.error(f"The zip directory {dir} does not exist.")
            return None
        with ZipFile(dir) as zf:
            with zf.open(self._img) as f:
                return f.read()

    @image.setter
    def image(self, value: str | Path | bytes):
        """
        Set the image associated with these results: adds it to the results type's image zip.

        :param value: The location of the input image, or the image itself as PNG bytes (GelManager).
        :type value: str | Path | bytes
        """
        if isinstance(value, str):
            value = Path(value).absolute()
        if not isinstance(value, (Path, bytes)):
            raise ValueError(f"Path or PNG bytes required, not {type(value).__name__}.")
        dir = self.img_zip_path
        if not dir:
            raise ValueError("No image zip file available.")
        dir.parent.mkdir(parents=True, exist_ok=True)
        # NOTE: Append ("a"), not "w": the zip holds every image of this results type, and "w" emptied it first.
        # A timestamp keeps names unique, since a zip can hold two entries with the same name.
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        with ZipFile(dir, "a", ZIP_DEFLATED) as zf:
            if isinstance(value, bytes):
                image_name = f"{stamp}.png"
                zf.writestr(image_name, value)
            else:
                image_name = f"{value.name} - {stamp}"
                zf.write(value, arcname=image_name)
        self._img = image_name

    @hybrid_property
    def is_sample(self) -> bool:
        """
        Is this a sample result?

        :return: True if self._is_sample is True or if self.assoc_id is set.
        :rtype: bool
        """
        # A little too complex for booleanize, so just handle it here. If _is_sample is set, use that. Otherwise, if assoc_id is set, assume it's a sample.
        if self._is_sample is not None:
            return bool(self._is_sample)
        else:
            return self.assoc_id is not None
        
    @is_sample.setter
    def is_sample(self, value: int | bool | str | None):
        """
        Sets whether or not this is a sample result as 1 or 0. Uses validators.shared.booleanize.

        :param value: True if this is a sample result, otherwise false.
        :type value: int | bool | str | None
        """
        self._is_sample = booleanize(value, Booleanize.INTEGER)

    # NOTE: Keys a setter adds to the payload after parsing (ProcedureSampleAssociation.results adds sample_id),
    #  ignored when comparing payloads so they can't make a re-import look new.
    _fingerprint_ignore = frozenset({"sample_id"})
    #: Set by save() when it skipped these results as a duplicate. Plain attribute, not a column.
    skipped_as_duplicate = False
   
    @classmethod
    def _payload_key(cls, result: dict | None) -> str:
        """
        The result payload as a canonical string, for comparing a new payload with a stored (JSON round-tripped) one.
        """
        from json import dumps
        payload = {k: v for k, v in (result or {}).items() if k not in cls._fingerprint_ignore}
        return dumps(payload, sort_keys=True, default=str)

    def duplicate_of(self) -> "Results | None":
        """
        The stored Results this one repeats, if any: the same target (sample association, or the procedure itself
        for procedure-level results), the same results type and the same payload. date_analyzed is left out on
        purpose: Qubit and Gel fill it with now() when the file has none, so a re-import would never match on it.

        :return: The existing row, or None.
        :rtype: Results | None
        """
        session = self.__database_session__
        resultstype = self._resultstype
        assoc = self._sampleprocedureassociation
        procedure = self._procedure
        if resultstype is None or resultstype.id is None:
            return None
        # NOTE: no_autoflush, or the query would INSERT this pending row first and then find it.
        with session.no_autoflush:
            query = session.query(Results).filter(Results.resultstype_id == resultstype.id)
            if assoc is not None:
                if assoc.id is None:
                    return None
                query = query.filter(Results.assoc_id == assoc.id)
            elif procedure is not None and procedure.id is not None:
                query = query.filter(Results.procedure_id == procedure.id, Results.assoc_id.is_(None))
            else:
                return None
            if self.id is not None:
                query = query.filter(Results.id != self.id)
            key = self._payload_key(self.result)
            return next((row for row in query if self._payload_key(row.result) == key), None)
   
    def discard(self) -> None:
        """
        Drops this unsaved Results: unhooks it from its procedure, association and results type (the backrefs put
        it in their collections, and cascade would save it at the next commit), and takes it out of the session.
        """
        for parent in (self._procedure, self._sampleprocedureassociation, self._resultstype):
            if parent is not None and self in parent._results:
                parent._results.remove(self)
        session = self.__database_session__
        if self in session:
            session.expunge(self)

    def save(self, allow_duplicate: bool = False):
        """
        Saves these results unless the same results are already stored (see duplicate_of), in which case this
        unsaved copy is discarded.

        :param allow_duplicate: Save even if an identical result exists.
        :return: Report from BaseClass.save, or None if skipped.
        """
        if not allow_duplicate and self.id is None:
            existing = self.duplicate_of()
            if existing is not None:
                logger.warning(f"Skipping duplicate of Results {existing.id} ({self.name}, sample: {self.sample_id}).")
                self.discard()
                self.skipped_as_duplicate = True
                return None
        return super().save()

    @property
    def proceduretype(self):
        """
        Gets the proceduretype of the associated procedure.

        :return: self.procedure.proceduretype
        :rtype: ProcedureType
        """
        return self.procedure.proceduretype

    @property
    def write_sheet_name(self) -> str:
        """
        Constructs the Excel sheetname this will be written to.

        :return: f"{self.proceduretype.name[:10]} {self.resultstype.name[:10]}"
        :rtype: str
        """
        return f"{self.proceduretype.name[:10]} {self.resultstype.name[:10]}"

    def to_pydantic(self, pyd_model_name: str | None = None, **kwargs) -> PydResults:
        """
        Converts this object into a PydResults object.

        :return: This object as its PydResults equivalent.
        :rtype: PydResults
        """
        output = super().to_pydantic(pyd_model_name=pyd_model_name, **kwargs)
        # id is needed here due to duplication problems when procedure is edited.
        output.id = self.id
        if bool(self.sample_id):
            output.sample_id = self.sample_id
            output.sample = self.sampleprocedureassociation.sample.sample_id
        if self.result:
            for k, v in self.result.items():
                setattr(output, k, v)
        output.resultstype = self.resultstype.to_pydantic() if hasattr(self.resultstype, "to_pydantic") else self.resultstype
        return output


class ResultsTally(object):
    """
    Counts what happened to each Results saved during one import, for a single message at the end
    (one alert per sample would be dozens of pop-ups).
    """

    def __init__(self):
        self.saved = 0
        self.skipped = 0
        self.failed = 0

    def save(self, result: Results) -> None:
        """
        Saves result and counts it as saved, skipped (already stored) or failed.
        """
        result.save()
        if result.skipped_as_duplicate:
            self.skipped += 1
        elif result.id is not None:
            self.saved += 1
        else:
            self.failed += 1

    def message(self, resultstype_name: str) -> str:
        """
        e.g. "Diomni PCR: 3 results added, 94 already stored and skipped."
        """
        if not (self.saved or self.skipped or self.failed):
            return f"{resultstype_name}: no results added."
        parts = [f"{self.saved} result{'s' if self.saved != 1 else ''} added"]
        if self.skipped:
            parts.append(f"{self.skipped} already stored and skipped")
        if self.failed:
            parts.append(f"{self.failed} could not be saved (see the log)")
        return f"{resultstype_name}: {', '.join(parts)}."


class ProcedureTypeResultsTypeAssociation(BaseClass):
    """
    Junction model associating procedure types with results types while carrying
    parser/writer configuration needed to interpret results sheets.
    """
    proceduretype_id = Column(INTEGER, ForeignKey("_proceduretype.id"), primary_key=True)  #: id of associated procedure
    resultstype_id = Column(INTEGER, ForeignKey("_resultstype.id"), primary_key=True)  #: id of associated resultstype
    _proceduretype = relationship(ProcedureType, back_populates="proceduretyperesultstypeassociation")
    _resultstype = relationship("ResultsType", back_populates="resultstypeproceduretypeassociation")
    _info_exclude_order = Column(JSON) #: Exclude order used by the results info writer.
    _sample_exclude_order = Column(JSON) #: Exclude order used by the results sample writer.
    _parser_kwargs = Column(JSON) #: Settings used by the results parser.
    _detail_kwargs = Column(JSON) #: Settings used when displaying plate map in details.
    _saved_settings = Column(JSON)

    # NOTE: How far back discover_fields looks for result keys (as the submission / procedure type lists do).
    discovery_days = 30

    @classproperty
    def aliases(cls) -> List[str]:
        """
        Gets all names this class can be known by.

        :return: super().aliases and hardcoded aliases.
        :rtype: List[str]
        """
        return super().aliases + ["resultstypeproceduretypeassociation"]

    def __init__(self, *args, **kwargs):
        proceduretype = kwargs.pop("proceduretype", None)
        resultstype = kwargs.pop("resultstype", None)
        super().__init__(*args, **kwargs)
        if proceduretype is not None:
            try:
                self.proceduretype = proceduretype
            except Exception:
                logger.error(f"Couldn't set proceduretype to {proceduretype} for {self.__class__.__qualname__} with resultstype {resultstype}")
        if resultstype is not None:
            try:
                self.resultstype = resultstype
            except Exception:
                logger.error(f"Couldn't set resultstype to {resultstype} for {self.__class__.__qualname__} with proceduretype {proceduretype}")

    @hybrid_property
    def name(self) -> str:
        """
        Gets the constructed name of this object.

        :return: f"{self.proceduretype.name}->{self.resultstype.name}"
        :rtype: str
        """
        try:
            resultstype = self.resultstype.name
        except AttributeError:
            resultstype = "Unassigned ResultsType"
        try:
            proceduretype = self.proceduretype.name
        except AttributeError:
            proceduretype = "Unassigned ProcedureType"
        return f"{proceduretype}->{resultstype}"

    @name.expression
    def name(cls):
        """
        Generate the SQL expression for the ProcessVersion name.

        This expression concatenates the related procedure type name,
        results type name query filtering and ordering.

        :param cls: ProcedureTypeResultsTypeAssociation model class.
        :type cls: type[ProcedureTypeResultsTypeAssociation]
        :return: SQL expression yielding the formatted ProcedureTypeResultsTypeAssociation name.
        :rtype: sqlalchemy.sql.elements.ClauseElement
        """
        proceduretype_subquery = (
            select(ProcedureType.name)
            .where(ProcedureType.id==cls.proceduretype_id)
            .correlate(cls)
            .scalar_subquery()
        )
        resultstype_subquery = (
            select(ResultsType.name)
            .where(ResultsType.id==cls.resultstype_id)
            .correlate(cls)
            .scalar_subquery()
        )
        # NOTE: Can't use f strings for this.
        return proceduretype_subquery + "->" + resultstype_subquery

    @hybrid_property
    def proceduretype(self):
        """
        Gets the procedure type associated with this relationship.

        :return: self._proceduretype
        :rtype: ProcedureType
        """
        return self._proceduretype

    @proceduretype.setter
    def proceduretype(self, value: str | dict | PydProcedureType | ProcedureType):
        """
        Sets procedure type of this relationship by parsing an input object.

        :param value: The input object.
        :type value: str | dict | PydProcedureType | ProcedureType
        """
        from backend.validators.pydant import PydProcedureType
        match value:
            case str():
                output = ProcedureType.query(name=value, limit=1)
            case dict():
                output = ProcedureType.query_or_create(**value)
            case PydProcedureType():
                output = value.to_sql(update=False)
            case ProcedureType():
                output = value
            case _:
                logger.error(f"Unmatched value {value} for {self.__class__.__qualname__}.proceduretype")
                return
        if isinstance(output, tuple):
            output = output[0]
        if isinstance(output, ProcedureType):
            self._proceduretype = output
        else:
            logger.error(f"Could not set {self.__class__.__qualname__}._proceduretype to {type(output)}")

    @hybrid_property
    def resultstype(self):
        """
        Gets the results type associated with this relationship.

        :return: self._resultstype
        :rtype: ResultsType
        """
        return self._resultstype

    @resultstype.setter
    def resultstype(self, value: str | dict | PydResultsType | ResultsType):
        """
        Sets results type of this relationship by parsing an input object.

        :param value: The input object.
        :type value: str | dict | PydResultsType | ResultsType
        """
        from backend.validators.pydant import PydResultsType
        match value:
            case str():
                output = ResultsType.query(name=value, limit=1)
            case dict():
                output = ResultsType.query_or_create(**value)
            case PydResultsType():
                output = value.to_sql(update=False)
            case ResultsType():
                output = value
            case _:
                logger.error(f"Unmatched value {value} for {self.__class__.__qualname__}.resultstype")
                return
        if isinstance(output, tuple):
            output = output[0]
        if isinstance(output, ResultsType):
            self._resultstype = output
        else:
            logger.error(f"Could not set {self.__class__.__qualname__}._resultstype to {type(output)}")

    @property
    def parser_kwargs(self) -> dict:
        """
        Get any kwargs that should be fed into the parser when reading this results type.

        :return: self._parser_kwargs or {}
        :rtype: dict 
        """
        return self._parser_kwargs or {}

    @property
    def info_exclude_order(self) -> list:
        """
        Get any kwargs that should be fed into the writer when reading this results type.

        :return: self._writer_kwargs or {}
        :rtype: dict 
        """
        return self._info_exclude_order or []

    @info_exclude_order.setter
    def info_exclude_order(self, value: list):
        """
        Sets exclude/order for this field. Uses validate_write_exclude for validation.

        :param value: List of {"details": bool, "index": int, "name": str, "writer": bool}.
        :type value: List[dict]
        """
        value = list(value or [])
        self.validate_write_exclude(value)
        self._info_exclude_order = value

    @property
    def sample_exclude_order(self) -> list:
        """
        Get any kwargs that should be fed into the writer when reading this results type.

        :return: self._writer_kwargs or {}
        :rtype: dict 
        """
        return self._sample_exclude_order or []

    def discover_fields(self, kind: Literal["info", "sample"], days: int | None = None) -> List[str]:
        """
        Field names found in this procedure type's recent results of this results type: for "info", the keys of the
        procedure-level results (as export_info writes them); for "sample", the columns of the sample-level tables
        (PydResults.export_columns, so the list offers exactly what the export can write).
        """
        from backend.validators.pydant import PydResults
        start = date.today() - timedelta(days=days if days is not None else self.discovery_days)
        procedures = iterable_enforcer(Procedure.query(start_date=start, proceduretype=self.proceduretype.name))
        # NOTE: query returns None when nothing matches, or the object itself when exactly one does.
        # if not isinstance(procedures, list):
        #     procedures = [procedures] if procedures is not None else []
        name = self.resultstype.name
        found = {}
        for procedure in procedures:
            if kind == "info":
                for result in procedure.info_results.get(name, []):
                    found.update(dict.fromkeys(result.export_info or {}))
            else:
                found.update(dict.fromkeys(PydResults.export_columns(procedure.sample_results.get(name, []))))
        return list(found)

    def order_items(self, kind: Literal["info", "sample"], days: int | None = None, stored: List[dict] | None = None) -> List[dict]:
        """
        The info or sample order list for the manager: the stored items in their stored order, then fields found in
        recent results that aren't stored yet (shown on details and written to the export until changed), with
        index renumbered from the position.
        """
        if stored is None:
            stored = self.info_exclude_order if kind == "info" else self.sample_exclude_order
        seen = set()
        # NOTE: Collapse names stored more than once (first one wins).
        items = [dict(item) for item in stored if not (item['name'] in seen or seen.add(item['name']))]
        items += [dict(name=name, details=True, writer=True) for name in self.discover_fields(kind, days) if name not in seen]
        return [dict(item, index=ii) for ii, item in enumerate(items)]
   
    @sample_exclude_order.setter
    def sample_exclude_order(self, value: list):
        """
        Sets exclude/order for this field. Uses validate_write_exclude for validation.

        :param value: List of {"details": bool, "index": int, "name": str, "writer": bool}.
        :type value: List[dict]
        """
        value = list(value or [])
        self.validate_write_exclude(value)
        self._sample_exclude_order = value

    @property
    def detail_kwargs(self) -> dict:
        """
        Get any kwargs that should be fed into the details display when presenting this results type.

        :return: self._detail_kwargs or {}
        :rtype: dict 
        """
        return self._detail_kwargs or {}

    @hybrid_property
    def saved_settings(self) -> dict:
        """
        Get any saved settings for this results type. (Depreciated)

        :return: self._writer_kwargs or {}
        :rtype: dict 
        """
        return self._saved_settings or {}

    @saved_settings.setter
    def saved_settings(self, value: dict):
        """
        Sets saved settings for this results type. (Depreciated)

        :param value: Incoming saved settings.
        :type value: dict
        """
        if isinstance(value, dict):
            self._saved_settings = value
        else:
            raise ValueError(f"Unmatched type {type(value)} for {self.__class__.__qualname__}._saved_settings")

    @property
    def manager(self) -> DefaultResultsManager:
        """
        Gets the manager for editting this object.

        :return: {self.resultstype.name}Manager
        :rtype: DefaultResultsManager
        """
        from backend.excel.managers import results
        name = self.resultstype.name
        return getattr(results, f"{name.replace(' ', '')}Manager")


class ResultsType(BaseClass):

    id = Column(INTEGER, primary_key=True)  #: primary key
    name = Column(String(64), nullable=False, unique=True)
    _results = relationship("Results", back_populates="_resultstype", cascade="all, delete-orphan")
    _img_zip_path = Column(String(1024))
    _proceduretype = association_proxy("resultstypeproceduretypeassociation", "_proceduretype",
                                        creator = lambda proceduretype: ProcedureTypeResultsTypeAssociation(proceduretype=proceduretype))
    resultstypeproceduretypeassociation = relationship(
        "ProcedureTypeResultsTypeAssociation",
        back_populates="_resultstype",
        cascade="all, delete-orphan"
    )
    
    def __init__(self, *args, **kwargs):
        """
        Resolve shorthand inputs (strings/dicts) for proceduretype and reagentrole
        into actual model instances before setting attributes. This allows callers
        to pass names like 'Omega Bacterial Extraction' and have the association
        properly wired.
        """
        results = kwargs.pop('results', None)
        proceduretype = kwargs.pop('proceduretype', None)
        # Call SQLAlchemy/dataclass init first to avoid missing internal setup
        super().__init__(*args, **kwargs)
        # Resolve proceduretype
        if proceduretype is not None:
            try:
                self.proceduretype = proceduretype
            except Exception:
                # fallback: store in misc_info if setter fails
                logger.error(f"Couldn't set proceduretype to {proceduretype} for {self.__class__.__qualname__} with name {self.name}")
        # Resolve results
        if results is not None:
            try:
                self.results = results
            except Exception:
                logger.error(f"Couldn't set results to {results} for {self.__class__.__qualname__} with name {self.name}")

    @hybrid_property
    def img_zip_path(self) -> Path:
        """
        Gets the path of image zip file for this object.

        :return: A path object of a string stored in _img_zip_path or self.__class__.__directory_path__.joinpath(f"{self.name} Images.zip")
        :rtype: Path
        """
        if isinstance(self._img_zip_path, str):
            return Path(self._img_zip_path).absolute()
        elif isinstance(self._img_zip_path, Path):
            return self._img_zip_path
        else:
            return self.__class__.__directory_path__.joinpath(f"{self.name} Images.zip")

    @img_zip_path.setter
    def img_zip_path(self, value: Path | str | None):
        """
        Sets the path for image zip file for this object as a str. 

        :param value: The path to the zip archive. If None defaults to self.__class__.__directory_path__.joinpath(f"{self.name} Images.zip")
        :type value: Path | str | None
        """
        if not value:
            value = self.__class__.__directory_path__.joinpath(f"{self.name} Images.zip")
        if isinstance(value, str):
            value = Path(value)
        value.touch(exist_ok=True)
        try:
            self._img_zip_path = value.relative_to(self.__class__.__directory_path__).__str__
        except ValueError as e:
            # value must be a subdirectory of __directory_path__ or a ValueError will be raised.
            raise e
            
    @hybrid_property
    def proceduretype(self):
        """
        Gets the procedure types associated with this ResultsType.

        :return: self._proceduretype
        :rtype: ProcedureType 
        """
        return self._proceduretype

    @proceduretype.setter
    def proceduretype(self, value: str | dict | PydProcedureType | ProcedureType | ProcedureTypeResultsTypeAssociation):
        """
        Set the procedure type associated with this ResultsType by parsing an input object.

        :param value: Input object.
        :type value: str | dict | PydProcedureType | ProcedureType | ProcedureTypeResultsTypeAssociation
        """
        from backend.validators.pydant import PydProcedureType
        # if value is None:
        #     value = []
        # if not isinstance(value, list):
        #     value = [value]
        value = iterable_enforcer(value, pass_dict=False)
        list_ = []
        for item in value:
            match item:
                case str():
                    output = ProcedureType.query(name=item, limit=1)
                case dict():
                    output = ProcedureType.query_or_create(**item)
                case PydProcedureType():
                    output = item.to_sql(update=False)
                case ProcedureType():
                    output = item
                case ProcedureTypeResultsTypeAssociation():
                    output = item
                case _:
                    logger.error(f"Unmatched value {item} for {self.__class__.__qualname__}._proceduretype")
                    continue
            if isinstance(output, tuple):
                output = output[0]
            if isinstance(output, ProcedureType):
                assoc = ProcedureTypeResultsTypeAssociation(proceduretype=output, resultstype=self)
                if assoc not in list_:
                    list_.append(assoc)
            elif isinstance(output, ProcedureTypeResultsTypeAssociation):
                if output not in list_:
                    list_.append(output)
            else:
                logger.error(f"Could not add {type(output)} to {self.__class__.__qualname__}._proceduretype")
        self.proceduretyperesultstypeassociation = list_

    @hybrid_property
    def results(self):
        """
        Get the results objects associated with this ResultsType.

        :return: self._results
        :rtype: Results
        """
        return self._results

    @results.setter
    def results(self, value: List[str | dict | PydResults | Results]):
        """
        Sets results instances associated with this ResultsType by parsing a list of input objects.

        :param value: List of input objects.
        :type value: List[str | dict | PydResults | Results]
        """
        from backend.validators.pydant import PydResults
        from backend.db.models import Results
        # if value is None:
        #     value = []
        # if not isinstance(value, list):
        #     value = [value]
        value = iterable_enforcer(value, pass_dict=False)
        list_ = []
        for item in value:
            match item:
                case str():
                    output = Results.query(name=item, limit=1)
                case dict():
                    output = Results.query_or_create(**item)
                case PydResults():
                    output = item.to_sql()
                case Results():
                    output = item
                case _:
                    logger.error(f"Unmatched value {item} for {self.__class__.__qualname__}._results")
                    continue
            if isinstance(output, tuple):
                output = output[0]
            if isinstance(output, Results):
                list_.append(output)
            else:
                logger.error(f"Could not add {type(output)} to {self.__class__.__qualname__}_results")
        self._results = list_

    def to_pydantic(self, pyd_model_name: str | None = None, **kwargs) -> PydResultsType:
        """
        Converts this ResultsType to PydResultsType.

        :param pyd_model_name: The name of the Pyd object to be used in the conversion. Defaults to None.
        :param type: str | None
        :return: BaseClass.to_pydantic(pyd_model_name, **kwargs)
        """
        return super().to_pydantic(pyd_model_name, **kwargs)

    def load_proceduretypeassoc_settings(self, proceduretype: str | ProcedureType, mode: ResultsMode = ResultsMode.PARSE) -> dict:
        """
        Gets the parser/writer settings for the association between this ResultsType and the given ProcedureType.

        :param proceduretype: The procedure type of interest.
        :type proceduretype: str | ProcedureType
        :return: ProcedureTypeResultsTypeAssociation.{mode.value}_kwargs
        :rtype: dict
        """
        proceduretype = proceduretype.name if isinstance(proceduretype, ProcedureType) else proceduretype
        assoc: ProcedureTypeResultsTypeAssociation = next((pt for pt in self.resultstypeproceduretypeassociation if pt.proceduretype.name == proceduretype), None)
        return getattr(assoc, mode.value, {}) if assoc else {}

    def load_saved_settings(self, proceduretype: str | ProcedureType | None= None) -> dict:
        """
        Gets the settings for the association between this ResultsType and the given ProcedureType.
        
        :return: ProcedureTypeResultsTypeAssociation.saved_settings
        :rtype: dict
        """
        proceduretype = proceduretype.name if isinstance(proceduretype, ProcedureType) else proceduretype
        output = {}
        if proceduretype is None:
            for pt_assoc in self.resultstypeproceduretypeassociation:
                pt_name = pt_assoc.proceduretype.name
                output[pt_name] = pt_assoc.saved_settings
        else:
            pt_assoc = next((pt for pt in self.resultstypeproceduretypeassociation if pt.proceduretype.name == proceduretype), None)
            if pt_assoc:
                output[proceduretype] = pt_assoc.saved_settings
        return output
    

from .equipment import *
from .reagents import *


__all__ = ["Discount", "SubmissionType", "ProcedureType", "Procedure", "Results", "ResultsType",
           "ProcedureTypeResultsTypeAssociation",
           "EquipmentRole", "Equipment", "EquipmentRoleEquipmentAssociation", "Process", "ProcessVersion", 
           "Tips", "TipsLot", "ProcedureEquipmentTipslotAssociation", "ProcedureEquipmentAssociation", "ProcedureTypeEquipmentRoleAssociation",
           "equipmentroleequipmentassociation_process", "process_tips",
           "ReagentRole", "Reagent", "ReagentLot", "ReagentRoleReagentAssociation", "ProcedureTypeReagentRoleAssociation", "ProcedureReagentLotAssociation", "ResultsTally"]
