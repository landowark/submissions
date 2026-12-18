"""
Contains miscellaenous functions used by both frontend and backend.
"""
from __future__ import annotations
from io import TextIOWrapper
from logging import LogRecord, handlers, Logger, Formatter, WARNING, INFO, DEBUG, CRITICAL, ERROR, getLogger, StreamHandler

from markupsafe import Markup
logger = getLogger(f"submissions.{__name__}")
from html import escape as html_escape
from itertools import chain
from pandas import DataFrame, isnull as pdisnull
from numpy import nan as npnan, isnat as npisnat, isnan as npisnan
from getpass import getuser
from platform import system
from stat import S_IWGRP
from os import stat as osstat, chmod, umask
from yaml import dump as ydump
from re import sub as rsub, match as rmatch, IGNORECASE
from time import perf_counter
from importlib import import_module
from collections import OrderedDict
from datetime import date, datetime, timedelta
from json import JSONDecodeError, dumps as jdumps, loads as jloads
from pprint import pformat
from threading import Thread
from inspect import getmembers, isfunction, stack, currentframe
from dateutil.easter import easter
from jinja2 import Environment
from pathlib import Path
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.ext.associationproxy import _AssociationList
from contextlib import contextmanager
from sqlalchemy import create_engine, text, inspect as sqla_inspect
from pydantic import ValidationError, field_validator, BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict, PydanticBaseSettingsSource, YamlConfigSettingsSource
from typing import Any, Tuple, Literal, List, Generator, Callable, TypeVar
from __init__ import project_path
from configparser import ConfigParser
from sqlalchemy.exc import IntegrityError as sqlalcIntegrityError
from pytz import timezone as tz
from functools import wraps
from collections.abc import Iterable
from enum import Enum
import builtins, sys, re, htpy as h

builtins.pformat = pformat

timezone = tz("America/Winnipeg")

logger.info(f"Package dir: {project_path}")

if system() == "Windows":
    os_config_dir = "AppData/local"
    logger.info(f"Got platform Windows, config_dir: {os_config_dir}")
else:
    os_config_dir = ".config"
    logger.info(f"Got platform {system()}, config_dir: {os_config_dir}")

main_aux_dir = Path.home().joinpath(f"{os_config_dir}/procedure")

CONFIGDIR = main_aux_dir.joinpath("config")
LOGDIR = main_aux_dir.joinpath("logs")

# NOTE: Sets background for uneditable comboboxes and date edits.
main_form_style = '''
                        QComboBox:!editable, QDateEdit {
                            background-color:light gray;
                        }
                '''

page_size = 250

F = TypeVar("F", bound=Callable[..., Any])
_MAX = 300  # per-value repr cap

def _safe_repr(obj: Any, max_len: int = _MAX) -> str:
    """
    repr that never raises and never runs away.
    
    :param obj: input object
    :type obj: Any
    :param max_len: Maximum length of output string. Defaults to _MAX (300)
    :type max_len: int
    :returns: Object name truncated to appropriate length.
    """
    try:
        r = repr(obj)
    except Exception as e:                       # a broken __repr__ won't break tracing
        return f"<unreprable {type(obj).__name__}: {e!r}>"
    return r if len(r) <= max_len else f"{r[:max_len]}...(+{len(r) - max_len})"


def trace(func: F | None = None, *, level: int = DEBUG,
          args: bool = True, result: bool = True, timing: bool = True,
          max_len: int = _MAX) -> Any:
    """
    Log entry args, exit value + elapsed, and exceptions (with traceback).
    
    :param func: function to be traced. Defaults to None.
    :type func: F | None
    :param level: logging level. Defaults to DEBUG.
    :type level: int
    :param args: whether to log the function arguments. Defaults to True.
    :type args: bool
    :param result: whether to log the return value. Defaults to True.
    :type result: bool
    :param timing: whether to log the elapsed time. Defaults to True.
    :type timing: bool
    :param max_len: Maximum length of output string. Defaults to _MAX (300).
    :type max_len: int
    """
    def decorator(fn: F) -> F:
        log = getLogger(fn.__module__)   # attributes lines to the DEFINING module
        qual = fn.__qualname__

        @wraps(fn)
        def wrapper(*a: Any, **kw: Any) -> Any:
            on = log.isEnabledFor(level)
            if on and args:
                sig = ", ".join([_safe_repr(x, max_len) for x in a] +
                                [f"{k}={_safe_repr(v, max_len)}" for k, v in kw.items()])
                log.log(level, "call %s(%s)", qual, sig)
            elif on:
                log.log(level, "call %s(...)", qual)
            t0 = perf_counter()
            try:
                out = fn(*a, **kw)
            except Exception:
                log.log(level, "raise %s after %.1fms", qual,
                        (perf_counter() - t0) * 1000, exc_info=True)
                raise                            # this is the traceback you're currently losing
            if on:
                ms = (perf_counter() - t0) * 1000
                if result and timing: log.log(level, "ret  %s = %s  [%.1fms]", qual, _safe_repr(out, max_len), ms)
                elif result:          log.log(level, "ret  %s = %s", qual, _safe_repr(out, max_len))
                elif timing:          log.log(level, "ret  %s  [%.1fms]", qual, ms)
            return out
        return wrapper  # type: ignore[return-value]
    return decorator(func) if func is not None else decorator


def divide_chunks(input_list: list, chunk_count: int) -> Generator[Any, Any, None]:
    """
    Divides a list into {chunk_count} equal parts

    :param input_list: Initials list
    :type input_list:  list
    :param chunk_count: size of each chunk
    :type chunk_count: int
    :returns: Generator containing sublists
    :rtype: Generator[Any, Any, None]
    """
    k, m = divmod(len(input_list), chunk_count)
    return (input_list[i * k + min(i, m):(i + 1) * k + min(i + 1, m)] for i in range(chunk_count))


def get_unique_values_in_df_column(df: DataFrame, column_name: str) -> list:
    """
    get all unique values in a dataframe column by name

    :param df: input dataframe
    :type df: DataFrame
    :param column_name: name of column of interest
    :type columun_name:
    :returns: sorted(df[column_name].unique())
    :rtype: list
    """
    return sorted(df[column_name].unique())


def check_not_nan(cell_contents) -> bool:
    """
    Check to ensure excel sheet cell contents are not blank.

    :param cell_contents: The contents of the cell in question.
    :type cell_contents: _type_
    :returns: True if cell has value, else, false.
    :rtype: bool
    """
    # NOTE: check for nan as a string first
    exclude = ['unnamed:', 'blank', 'void', 'nat', 'nan', "", "none"]
    try:
        if cell_contents.lower() in exclude:
            cell_contents = npnan
    except (TypeError, AttributeError):
        pass
    try:
        if npisnat(cell_contents):
            cell_contents = npnan
    except TypeError as e:
        # logger.exception(f"Cell contents {cell_contents} not value for isnat")
        pass
    try:
        if pdisnull(cell_contents):
            cell_contents = npnan
    except ValueError:
        # logger.exception(f"Cell contents {cell_contents} not value for isnull")
        pass
    try:
        return not npisnan(cell_contents)
    except TypeError:
        # logger.exception(f"Cell contents {cell_contents} not value for isnan")
        return True
    except Exception as e:
        # logger.exception(f"Check encountered unknown error: {type(e).__name__} - {e}")
        return False


def convert_nans_to_nones(input_str: str) -> str | None:
    """
    Get rid of various "nan", "NAN", "NaN", etc/

    :input_str: input string
    :type input_str: str
    :returns: Filtered output
    :rtype: str
    """
    if check_not_nan(input_str):
        return input_str
    return None


def get_first_blank_df_row(df: DataFrame) -> int:
    """
    For some reason I need a whole function for this.

    :param df: Input dataframe.
    :type df: DataFrame
    :returns: df.shape[0] + 1 (Index of the row after the last used row.)
    :rtype: int
    """
    return df.shape[0] + 1


def unc_to_mapped_drive_native(unc_path) -> str:
    """
    Converts a filepath from UNC network path to windows filepath.

    :param unc_path: Input UNC file path.
    :type: str
    :returns: Fixed filepath
    :rtype: str
    """
    network_path = unc_path
    generic_pattern = r"^\\\\[^\\]+\\([^\\]+)\\"
    fixed_path = re.sub(generic_pattern, lambda m: f"{m.group(1)}:\\", network_path)
    return fixed_path


def timer(func: function):
    """
    Performs timing of wrapped function

    :param func: incoming function
    :type func:  function
    """

    @wraps(func)
    def wrapper(*args, **kwargs):
        start_time = perf_counter()
        value = func(*args, **kwargs)
        end_time = perf_counter()
        run_time = end_time - start_time
        print(f"Finished {func.__name__}() in {run_time:.4f} secs")
        return value
    return wrapper


def check_if_app() -> bool:
    """
    Checks if the program is running from pyinstaller compiled

    :returns: True if running from pyinstaller. Else False.
    :rtype: bool
    """
    if getattr(sys, 'frozen', False):
        return True
    else:
        return False


def clean_string(text: str) -> str:
    """
    Strips out whitespace and all non-alphanumeric symbols.

    :param text: Input string.
    :type text: str
    :returns: rsub(r'[^a-zA-Z0-9]', '', text)
    :rtype: str 
    """
    if not isinstance(text, str):
        return text
    # Replaces any non-letter and non-number character with an empty string
    return rsub(r'[^a-zA-Z0-9]', '', text)


# `replace_or_prepend_prefix` implemented later in this file; the
# later definition treats the incoming `old_prefix` as a raw regex
# string, compiles it anchored to the start, and uses it for matching.

# Logging formatters

class GroupWriteRotatingFileHandler(handlers.RotatingFileHandler):

    def doRollover(self):
        """
        Override base class method to make the new log file group writable.
        """
        # NOTE: Rotate the file first.
        handlers.RotatingFileHandler.doRollover(self)
        # NOTE: Add group write to the current permissions.
        currMode = osstat(self.baseFilename).st_mode
        chmod(self.baseFilename, currMode | S_IWGRP)

    def _open(self) -> TextIOWrapper:
        prevumask = umask(0o002)
        rtv = handlers.RotatingFileHandler._open(self)
        umask(prevumask)
        return rtv


class CustomFormatter(Formatter):
    class bcolors:
        HEADER = '\033[95m'
        OKBLUE = '\033[94m'
        OKCYAN = '\033[96m'
        OKGREEN = '\033[92m'
        WARNING = '\033[93m'
        FAIL = '\033[91m'
        ENDC = '\033[0m'
        BOLD = '\033[1m'
        UNDERLINE = '\033[4m'

    log_format = "%(asctime)s - %(name)s - %(lineno)d - %(levelname)s - %(message)s"

    FORMATS = {
        DEBUG: bcolors.ENDC + log_format + bcolors.ENDC,
        INFO: bcolors.ENDC + log_format + bcolors.ENDC,
        WARNING: bcolors.WARNING + log_format + bcolors.ENDC,
        ERROR: bcolors.FAIL + log_format + bcolors.ENDC,
        CRITICAL: bcolors.FAIL + log_format + bcolors.ENDC
    }

    def format(self, record: LogRecord) -> str:
        """
        Apply formatting to the record.

        :param record: Input logging record
        :type record: LogRecord
        :returns: Formatted record.
        :rtype: str
        """
        if check_if_app():
            log_fmt = self.log_format
        else:
            log_fmt = self.FORMATS.get(record.levelno)
        formatter = Formatter(log_fmt)
        return formatter.format(record)


class CustomLogger(Logger):

    def __init__(self, name: str = "procedure", level=DEBUG):
        if check_if_app():
           level = INFO 
        super().__init__(name, level)
        self.extra_info = None
        self.propagate = False
        ch = StreamHandler(stream=sys.stdout)
        ch.name = "Stream"
        ch.setLevel(self.level)
        # NOTE: create formatter and add it to the handlers
        ch.setFormatter(CustomFormatter())
        # NOTE: add the handlers to the logger
        self.addHandler(ch)
        sys.excepthook = self.handle_exception

    def info(self, msg, *args, xtra=None, **kwargs):
        extra_info = xtra if xtra is not None else self.extra_info
        super().info(msg, *args, extra=extra_info, **kwargs)

    @classmethod
    def handle_exception(cls, exc_type, exc_value, exc_traceback):
        """
        System won't halt after error, except KeyboardInterrupt

        :param exc_type: Exception type.
        :param exc_value: Exception value.
        :param exc_traceback: Traceback of the exception.
        """
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_traceback)
            return
        logger.critical("Uncaught exception", exc_info=(exc_type, exc_value, exc_traceback))


class GlobalLoggerProxy:
    def __getattr__(self, item):
        # Find the __name__ of the file currently calling the logger
        frame = currentframe().f_back
        module_name = frame.f_globals.get('__name__', '__main__')
        actual_logger = getLogger(f"submissions.{module_name}")
        return getattr(actual_logger, item)


def convert_well_to_row_column(input_str: str) -> Tuple[int | None, int | None]:
    """
    Converts alphanumeric coordinates to 1-based row and column integers.
    Will still return a row index if the column numbers are missing.
    
    :param input_str: Input string. Ex. "AA10" or "AA"
    :type input_str: str
    :returns: (row: int, column: int)
    :rtype: Tuple[int | None, int | None]
    """
    clean_str = input_str.strip()
    if not clean_str:
        return None, None
    # Match starting letters and optional trailing digits
    match = rmatch(r"^([A-Za-z]+)([0-9]*)$", clean_str, flags=IGNORECASE)
    if not match:
        return None, None
    row_str, col_str = match.groups()
    # Convert arbitrary row letters to a 1-based index (A=1, B=2, AA=27)
    row = 0
    for char in row_str.upper():
        row = row * 26 + (ord(char) - ord('A') + 1)
    # Safely convert column if digits exist
    column = int(col_str) if col_str else None
    return row, column


def convert_row_column_to_well(row: int, column: int|None=None) -> str | None:
    """
    Converts 1-based integer row and column coordinates back to an alphanumeric string with Excel formatting.
    
    :param row: 1-based row index (e.g., 1, 27).
    :type row: int
    :param column: 1-based column index (e.g., 2, 10). Defaults to None
    :type column: int | None
    :returns: Alphanumeric coordinate string (e.g., "A2", "AA10"), or None if inputs are invalid.
    :rtype: str | None: 
    """
    if not isinstance(row, int):
        return None
    # Guard against invalid 1-based indices
    if row <= 0:
        return None
    if column is None or column <= 0:
        column = ""
    # Convert row integer back to Excel-style letters (base-26)
    row_str = ""
    while row > 0:
        row, remainder = divmod(row - 1, 26)
        row_str = chr(65 + remainder) + row_str
    return f"{row_str}{column}"


def list_str_comparator(target_str: str, list_: List[str], mode: Literal["starts_with", "contains"] = "starts_with") -> bool:
    """
    If target string starts with/contains any string in a list, return true.

    :param target_str: String to be tested against list.
    :type target_str: str
    :param list_: List of the tests to be run.
    :type list_: List[str]
    :param mode: comparisons to be run. Defaults to "starts_with".
    :type mode: Literal["starts_with", "contains"] = "starts_with"
    :returns: whether target string starts with/contains any string in the list.
    :rtype: bool
    
    """
    match mode:
        case "starts_with":
            if any([target_str.startswith(item) for item in list_]):
                return True
            else:
                return False
        case _:
            if any([item in target_str for item in list_]):
                return True
            else:
                return False


def find_paths_to_value(target_key: str, data: dict) -> Generator[Tuple[dict, list], None, None]:
        
    """Iterates through a nested dictionary.
    
    Once a match is found, the function locks into that top-level key
    and yields the entire dictionary container that holds the target_key,
    along with the path leading to that container.

    :param target_key: The key of interest.
    :type target_key: str
    :param data: The dictionary to search.
    :type data: dict
    """
    for top_key, top_value in data.items():
        # Inner helper to perform standard recursive search
        def _search(current_data, current_path):
            if isinstance(current_data, dict):
                for k, v in current_data.items():
                    # If target is found, yield the current parent dictionary
                    if k == target_key:
                        yield current_data, current_path
                    next_path = current_path + [k]
                    yield from _search(v, next_path)
        # Initialize the generator for the current top-level branch
        branch_generator = _search(top_value, [top_key])
        try:
            # Check if the branch contains at least one match
            first_match = next(branch_generator)
            yield first_match
            # Yield all remaining containers matching the target in this branch
            yield from branch_generator
            # Stop searching any other top-level keys
            break 
        except StopIteration:
            # No match in this branch, move to the next top-level key
            continue


def convert_strings(data) -> Any:
    """
    Converts string (and dicts, lists of strings) to floats, ints or leaves as string.

    :param data: Input data.
    :type data: Any
    :returns: Input data in the same format, but with converted strings.
    :rtype: Any
    """
    if isinstance(data, dict):
        return {k: convert_strings(v) for k, v in data.items()}
    elif isinstance(data, list):
        return [convert_strings(item) for item in data]
    elif isinstance(data, str):
        try:
            if "." in data:
                return float(data)
            return int(data)
        except ValueError:
            return data
    return data

# def get_dict_value_lineage(data: dict, key: str = "cq", sep: str = " > ", _lineage: tuple = ()) -> List[tuple]:
#     """Recursively find every `key` in nested dicts; return 'parent > child > key: value' strings."""
#     out = []
#     for k, v in data.items():
#         if isinstance(v, dict):
#             out.extend(get_dict_value_lineage(v, key, sep, _lineage + (k,)))
#         elif k == key:
#             out.append((sep.join(_lineage + (k,)), v))
#     return out


def get_prioritized_dict_prefix(data: dict, target_prefixes: List[str]) -> dict:
    """
    Recursively processes a nested dictionary, moving keys that start with any 
    of the specified prefixes to the top level of their respective dictionaries.

    :param data: Dictionary to be sorted.
    :type data: dict
    :param target_prefixes: List of wanted prefixes to move in order.
    :type target_prefixes: List[str]
    :returns: Sorted dictionary.
    :rtype: dict
    """
    # Base case: if it is a list, process any dictionaries inside it
    if isinstance(data, list):
        return [get_prioritized_dict_prefix(item, target_prefixes) for item in data]
    # Base case: if it is not a dictionary, return it as-is
    if not isinstance(data, dict):
        return data
    # 1. First, recursively process all nested items
    processed_data = {}
    for key, value in data.items():
        processed_data[key] = get_prioritized_dict_prefix(value, target_prefixes)
    # 2. Rebuild the current level dictionary with prioritized keys at the top
    new_dict = {}
    # Track which keys we have already moved to avoid duplicates
    moved_keys = set()
    # Move matching keys to the top in the order of the target_prefixes list
    for prefix in target_prefixes:
        for key in processed_data:
            if key not in moved_keys and str(key).startswith(prefix):
                new_dict[key] = processed_data[key]
                moved_keys.add(key)
    # Append all remaining unmoved keys
    for key, value in processed_data.items():
        if key not in moved_keys:
            new_dict[key] = value
    return new_dict


# def sort_dict_by_list(dictionary: dict, order_list: list) -> dict:
#     output = OrderedDict()
#     for item in order_list:
#         try:
#             output[item] = dictionary[item]
#         except KeyError:
#             continue
#     for k, v in dictionary.items():
#         if k in output:
#             continue
#         output[k] = v
#     return output


def setup_lookup(func):
    """
    Checks to make sure all args are allowed

    :param func: wrapped function
    :type func: _type_
    """

    @wraps(func)
    def wrapper(*args, **kwargs):
        from backend.validators import SourcedField
        sanitized_kwargs = {}
        for k, v in locals()['kwargs'].items():
            match v:
                case dict():
                    if not v:
                        continue
                    try:
                        sanitized_kwargs[k] = v['value']
                    except KeyError:
                        raise ValueError(f"Could not sanitize dictionary {v} in query. Make sure you parse it first.")
                case SourcedField():
                    try: 
                        sanitized_kwargs[k] = v.value
                    except AttributeError:
                        raise AttributeError(f"Could not sanitize SourcedField {v} in query. Make sure you parse it first.")
                case _:
                    sanitized_kwargs[k] = v
        if set(sanitized_kwargs.keys()) & set(["name", "id"]):
            sanitized_kwargs['limit'] = 1
        return func(*args, **sanitized_kwargs)
    return wrapper


class AlertStatus(str, Enum):
    """
    Deliberately uses the exact PyQt6 QMessageBox.Icon member names as values,
    so AlertPop can resolve an icon with getattr(QMessageBox.Icon, status.value)
    without re-validating the string at the point of use.
    """
    NO_ICON = "NoIcon"
    QUESTION = "Question"
    INFORMATION = "Information"
    WARNING = "Warning"
    CRITICAL = "Critical"


class Alert(BaseModel, arbitrary_types_allowed=True):
    """
    Pydantic object to handle alerts
    """

    owner: str = Field(default="", validate_default=True)
    code: int = Field(default=0)
    msg: str | Exception
    status: AlertStatus = Field(default=AlertStatus.NO_ICON.value)

    @field_validator('status', mode='before')
    @classmethod
    def to_title(cls, value: AlertStatus | str) -> AlertStatus:
        # NOTE: still accepts old-style strings ("warning", "Critical", etc.)
        # for backward compatibility with existing call sites, but now
        # validates against real AlertStatus members instead of blindly
        # .title()-casing whatever comes in.
        if isinstance(value, AlertStatus):
            return value.value
        normalized = str(value).strip().lower().replace(" ", "")
        try:
            return next(s for s in AlertStatus if s.value.lower() == normalized)
        except StopIteration:
            raise ValueError(
                f"{value!r} is not a valid AlertStatus. "
                f"Choose one of: {[s.value for s in AlertStatus]}"
            )

    @field_validator('msg')
    @classmethod
    def set_message(cls, value):
        if isinstance(value, Exception):
            value = cls.parse_exception_to_message(value=value)
        return value

    @classmethod
    def parse_exception_to_message(cls, value: Exception) -> str:
        """
        Converts an except to a human-readable error message for display.

        Args:
            value (Exception): Input exception

        Returns:
            str: Output message for display

        """
        match value:
            case sqlalcIntegrityError():
                origin = value.orig.__str__().lower()
                logger.error(f"Exception origin: {origin}")
                if "unique constraint failed:" in origin:
                    field = " ".join(origin.split(".")[1:]).replace("_", " ").upper()
                    value = f"{field} doesn't have a unique value.\nIt must be changed."
                else:
                    value = f"Got unknown integrity error: {value}"
            case _:
                value = f"Got generic error: {value}"
        return value

    def __repr__(self) -> str:
        return f"Alert({self.owner})"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.owner = stack()[1].function

   
class Report(BaseModel):
    results: List[Alert] = Field(default=[])

    def __repr__(self):
        return f"<Report(result_count:{len(self.results)})>"

    def __str__(self):
        return f"<Report(result_count:{len(self.results)})>"

    def add_result(self, result: Alert | Report | None):
        """
        Takes a result object or all results in another report and adds them to this one.

        :param result: Results to be added.
        :type result:  Alert | Report | None
        """
        match result:
            case Alert():
                logger.info(f"Adding {result} to results.")
                try:
                    self.results.append(result)
                except AttributeError:
                    logger.error(f"Problem adding result.")
            case Report():
                for res in result.results:
                    logger.info(f"Adding {res} from {result} to results.")
                    self.results.append(res)
            case _:
                logger.error(f"Unknown variable type: {type(result)} for <Alert> entry into <Report>")


def is_developer() -> bool:
    """
    Checks if user is in list of super users

    :returns: True if yes, False if no.
    :rtype: bool
    """
    try:
        check = getuser() in ctx.super_users
    except (ValueError, AttributeError, TypeError):
        check = False
    return check


def is_power_user() -> bool:
    """
    Checks if user is in list of power users

    :returns: True if yes, False if no.
    :rtype: bool
    """
    try:
        check = getuser() in ctx.power_users
    except (ValueError, AttributeError, TypeError):
        check = False
    return check


def check_authorization(func):
    """
    Decorator to check if user is authorized to access function

    :param func: Function to be used.
    :type func: function
    """

    @wraps(func)
    @report_result
    def wrapper(*args, **kwargs):
        logger.info(f"Checking authorization")
        error_msg = f"User {getuser()} is not authorized for this function."
        auth_func = is_power_user
        if auth_func():
            return func(*args, **kwargs)
        else:
            logger.error(error_msg)
            report = Report()
            report.add_result(
                Alert(owner=func.__str__(), code=1, msg=error_msg, status=AlertStatus.WARNING.value))
            return report, kwargs
    return wrapper


def under_development(func):
    """
    Decorator to check if user is authorized to access function

    :param func: Function to be used.
    :type func: function
    """

    @wraps(func)
    @report_result
    def wrapper(*args, **kwargs):
        logger.warning(f"This feature is under development")
        if is_developer():
            return func(*args, **kwargs)
        else:
            error_msg = f"User {getuser()} is not authorized for this function."
            logger.error(error_msg)
            report = Report()
            report.add_result(
                Alert(owner=func.__str__(), code=1, msg=error_msg, status=AlertStatus.WARNING.value))
            return report
    return wrapper


def _log_alert_handler(alert: Alert) -> None:
    logger.warning(f"{alert.owner}: {alert.msg}")

# NOTE: How report_result shows alerts. Defaults to a Qt AlertPop; the web UI swaps it via set_alert_handler.
alert_handler = _log_alert_handler


def set_alert_handler(handler) -> None:
    """
    Replaces how report_result shows alerts, e.g. with a pywebview window alert.

    :param handler: Called with each Alert.
    :type handler: Callable[[Alert], None]
    """
    global alert_handler
    alert_handler = handler


def report_result(func):
    """
    Decorator to display any reports returned from a function.

    :param func: Function being decorated
    :type func: function
    """

    @wraps(func)
    def wrapper(*args, **kwargs):
        output = func(*args, **kwargs)
        match output:
            case Report():
                report = output
            case tuple():
                report = next((item for item in output if isinstance(item, Report)), None)
            case _:
                report = Report()
        try:
            results = report.results
        except AttributeError:
            logger.error("No results available")
            results = []
        for result in results:
            try:
                if "testing" in args:
                    return report
                alert_handler(result)
            except Exception as e:
                logger.error(f"Problem reporting due to {e}")
                logger.exception(result.msg)
        if output:
            logger.info(f"Report result being called by {func.__name__}")
            if is_iterable(output):
                true_output = tuple(item for item in output if not isinstance(item, Report))
                if len(true_output) == 1:
                    true_output = true_output[0]
            else:
                if isinstance(output, Report):
                    true_output = None
                else:
                    true_output = output
        else:
            true_output = None
        return true_output
    return wrapper


def is_iterable(object: Any) -> bool:
    """
    Checks if an object is iterable.

    :param object: object
    :type object: Any
    :returns: True is object is iterable and not a str or Report.
    :rype: bool
    """
    # match object:
    #     case str():  #: I don't want to iterate strings, so hardcoding that
    #         return False
    #     case Report():
    #         return False
    #     case _:
    #         try:
    #             check = bool(iter(object))
    #         except TypeError:
    #             check = False
    #         return check
    if isinstance(object, str):
        return False
    if issubclass(object.__class__, BaseModel):
        return False
    return True if hasattr(object, "__iter__") else False


def create_holidays_for_year(year: int | None = None) -> List[date]:
    """
    Gives stat holidays for the input year.

    :params year: The input year as an integer. Defaults to None.
    :type year:  int | None
    :returns: List of dates that are holidays in the given year. 
    :rtype: List[date]
    """
    def find_nth_monday(year, month, occurrence: int | None = None, day: int | None = None) -> date:
        """
        Gets the nth (eg 2nd) monday of the given month.

        Args:
            year (int): The year the month occurs in.
            month (int): The month of interest.
            occurrence (int): The n in nth.
            day (int): The day of the month to start after.

        Returns:
            date
        """
        if not occurrence:
            occurrence = 1
        if not day:
            day = occurrence * 7
        max_days = (date(2012, month + 1, 1) - date(2012, month, 1)).days
        if day > max_days:
            day = max_days
        try:
            d = datetime(year, int(month), day=day)
        except ValueError:
            return
        offset = -d.weekday()  # weekday == 0 means Monday
        output = d + timedelta(offset)
        return output.date()
    if not year:
        year = date.today().year
    # NOTE: Static holidays. Includes New Year's day for next year.
    holidays = [date(year, 1, 1), date(year, 7, 1), date(year, 9, 30),
                date(year, 11, 11), date(year, 12, 25), date(year, 12, 26),
                date(year + 1, 1, 1)]
    # NOTE: Labour Day
    holidays.append(find_nth_monday(year, 9))
    # NOTE: Thanksgiving
    holidays.append(find_nth_monday(year, 10, occurrence=2))
    # NOTE: Victoria Day
    holidays.append(find_nth_monday(year, 5, day=25))
    # NOTE: Easter, etc
    holidays.append(easter(year) - timedelta(days=2))
    holidays.append(easter(year) + timedelta(days=1))
    return sorted(holidays)


def flatten_list(input_list: list) -> list:
    """
    Takes nested lists and returns a single flat list.

    :param input_list: input nested list.
    :type input_list: list
    :returns: Single level list.
    :rtype: list
    """
    return list(chain.from_iterable(input_list))

def list_names(result) -> list[str]:
    """
    Names from a BaseClass.query() result, which is a single object (not a list) on exactly one match.
    """
    if result is None:
        return []
    result = iterable_enforcer(result, pass_dict=False)
    # if not isinstance(result, list):
    #     result = [result]
    return [item.name for item in result]

def lookup_first(class_, name) -> List[str]:
    """
    All names of a model, with the one matching value first, as the Qt combo boxes order them.

    :param class_: Class to perform query on.
    :type class_: BaseClass
    :param name: Name of object of interest.
    :type name: str
    :returns: List of names with name of interest moved to the beginning if found.
    :rtype: List[str]
    """
    names = list_names(class_.query())
    try:
        found = class_.query(name=name, limit=1)
    except AttributeError:
        found = None
    if found:
        names = [str(found.name)] + [name for name in names if name != str(found.name)]
    return names

def handle_keys(key:str) -> str:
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
    # Acronyms that will be improperly formatted 
    post_title_filters = (" Id", "Ww", "Rsl", "Pcr")
    for filter in post_title_filters:
        key = key.replace(filter, filter.capitalize())
    # key = key.replace(" Id", " ID")
    # key = key.replace("Ww", "WW")
    # key = key.replace("Rsl", "RSL")
    # key = key.replace("Pcr", "PCR")
    key = " ".join(key.split())
    return key


def handle_results(value: dict | bool | str | datetime | date | None, html: bool=True, keep_iso: bool = False) -> str | None:
    """
    For formating various output types into a more html friendly format.

    :param input_value: The input object.
    :type input_value: dict | bool | str | datetime | date | None
    """
    from backend.validators import SourcedField
    # If input is a dictionary, attempt to get value.
    # If value not found it will be picked up by jsondump below in case _.
    if isinstance(value, dict):
        value = value.get("value", value)
    if isinstance(value, (h.Element, h.Fragment)): 
        return value
    match value:
        case SourcedField():
            output = handle_results(value=value.value, html=html, keep_iso=keep_iso)
        case list():
            # NOTE: html and keep_iso must be passed on: without them, html=False (Excel) still got <br>, <pre> and
            #  escaped text inside list and SourcedField values.
            # output = ("<br>" if html else "\n").join(handle_results(item, html=html, keep_iso=keep_iso) or "" for item in value)
            output = "\n".join(handle_results(item, html=html, keep_iso=keep_iso) or "" for item in value)
        case bool():
            output = str(value).title()
        case str() | int() | float():
            output = str(value)
            # if html:
            #     output = Markup(output)
        case datetime() | date():
            if isinstance(value, date) and not isinstance(value, datetime):
                value = datetime.combine(value, datetime.min.time())
            output = value.replace(tzinfo=None).isoformat(timespec='minutes')
            if not html:
                output = output.split("T")[0]
            elif not keep_iso:
                output = output.split("T")[0]
        case None:
            output = html_escape("NA")
        case _:
            logger.warning(f"\n\nGot unusual input_value: {value} of type {type(value)}\n\n")
            if value is None:
                return None
            try:
                output = jdumps(value, indent=4)
            except (TypeError, ValueError):
                logger.error(f"Could not convert {value} to json for display. Displaying as string instead.")
                output = str(value)
            if html:
                output = f"<pre>{html_escape(output)}</pre>"
    output = rsub(r'[{}]|&quot;|,', '', output)
    return output


def iterable_enforcer(value, pass_dict: bool = True) -> list | dict | _AssociationList:
    """
    Converts none iterable values into lists.

    :param value: Input value.
    :type value: Any
    :param pass_dict: If True will allow dicts to be returned, else dicts converted to [dict]
    :type pass_dict: bool
    :returns: value as iterable.
    :rtype: list | dict
    """
    if value is None:
        return []
    if isinstance(value, Iterable):
        match value:
            case dict():
                if pass_dict:
                    return value
                else:
                    return [value]
            case list() | _AssociationList():
                return value
            # NOTE: Using list(str) will procedure a list of characters in that string.
            case _ if not isinstance(value, str):
                return list(value)
            case _:
                pass
    return [value]

def is_internal_attr_key(key: str) -> bool:
    """
    True if `key` looks like SQLAlchemy/ORM-internal bookkeeping rather than
    real data - e.g. association_proxy's per-instance cache attributes like
    "_AssociationProxy_<target>_<id>". SQLAlchemy setattr()'s these directly;
    they must never be captured into _misc_info.

    :params key: Name of attribute in question.
    :type key: str
    :returns: If this looks like an iternal ORM attribute
    :rtype: bool
    """
    return isinstance(key, str) and key.startswith("_") and any(m in key for m in ("AssociationProxy", "sa_instance_state", "_sa_"))


class DictMode(Enum):
    POP = "pop"
    RETURN = "return"
    INDEX = "index"    


def find_first_matching_dict(list_of_dicts: List[dict], key: str, value_to_match: Any, mode: DictMode = DictMode.POP) -> dict | Tuple[int, dict]:
    """
    Removes and returns the first dictionary in the list where
    the specified key's value matches the value_to_match.

    :param list_of_dicts: The list of dictionaries to search.
    :type list_of_dicts: List[dict]
    :param key: The dictionary key to check the value against.
    :type key: str
    :param value_to_match: The value to match for the given key.
    :type value_to_match: Any
    :returns: The popped dictionary, or None if no match is found.
    :rtype: dict | Tuple[int, dict]
    """
    from backend.validators.pydant import PydBaseClass
    from backend.db.models import BaseClass
    for index, d in enumerate(list_of_dicts):
        match d:
            case dict():
                d_value = d.get(key)
            case _ if issubclass(d.__class__, PydBaseClass):
                d_value = getattr(d, key)
            case _ if issubclass(d.__class__, BaseClass):
                d_value = getattr(d, key)
            case _ if hasattr(d, "__dict__") or hasattr(d, key): # <--- Set for test purposes
                d_value = getattr(d, key)
            case str() | int() | float() | bool():
                d_value = d
            case _:
                raise ValueError(f"Unmatched value {type(d)}")
        if d_value == value_to_match:
            if mode.value == "pop":
                # Pop and return the dictionary at the found index
                return index, list_of_dicts.pop(index)
            elif mode.value == "return":
                return d
            elif mode.value == "index":
                return index, d
            else:
                pass
    # Return None if no matching dictionary is found
    raise StopIteration(f"Could not find {key} value")


def bubble_to_top_of_list(list_: list, value_to_match: Any, key: str | None = None) -> list:
    """
    Moves the first primitive or dictionary in the list where the specified key's value matches
    the value_to_match to the top of the list.

    :param list_: The list of objects to search.
    :type list_: list
    :param key: The dictionary key to check the value against.
    :type key: str
    :param value_to_match: The value to match for the given key.
    :type value_to_match: Any
    :returns: The sorted list.
    :rtype: list
    """
    if value_to_match is None:
        return list_
    from backend.validators.pydant import PydBaseClass
    from backend.db.models import BaseClass
    if all(isinstance(item, dict) for item in list_) or all(issubclass(item.__class__, (BaseClass, PydBaseClass)) for item in list_):
        try:
            _, matching_dict = find_first_matching_dict(list_, key, value_to_match, mode=DictMode.POP)
            # Insert the matching dictionary at the top of the list
            list_.insert(0, matching_dict)
        except StopIteration:
            logger.warning(f"No matching dictionary found for {key}={value_to_match}. List remains unchanged.")
    elif all(isinstance(item, (str, int, float, bool)) for item in list_):
        if value_to_match in list_:
            list_.remove(value_to_match)
            list_.insert(0, value_to_match)
    return list_


class IndexDirection(Enum):
    COL = "col"
    ROW = "row"


class TimeFill(Enum):
    MIN = datetime.min.time
    MAX = datetime.max.time


class ResultsMode(Enum):
    PARSE = "parser_kwargs"
    WRITE = "writer_kwargs"
    DETAIL = "detail_kwargs"


# def ensure_list(v: Any) -> List:
#     if isinstance(v, (Generator, filter, map)):
#         return list(v)
#     return v


def merge_dicts(dict_list: List[dict]) -> dict:
    """
    Merges multiple dictionaries into a single dictionary.

    :param dict_list: Input dictionaries
    :type dict_list: List[dict]
    :returns: Merged dictionary.
    :rtype: dict
    """
    merged = {}
    for d in dict_list:
        if not isinstance(d, dict):
            raise TypeError(f"Expected dict, got {type(d).__name__}")
        for key, value in d.items():
            if key not in merged:
                merged[key] = value
                continue
            existing = merged[key]
            if isinstance(existing, list) and isinstance(value, list):
                merged[key] = existing + value
            else:
                merged[key] = value
    return merged


def replace_or_prepend_prefix(s: str, old_prefix: str, new_prefix: str, flags: int = 0) -> str:
    """
    Treat `old_prefix` as a raw regex string, compile it anchored to the start of the
    input, and if it matches replace the matched prefix with `new_prefix`.
    If `old_prefix` is empty or doesn't match, simply prepend `new_prefix`.

    :param s: original string
    :param old_prefix: raw regex string (will be compiled as r'^{old_prefix}')
    :param new_prefix: replacement or prefix to prepend
    :param flags: optional `re` flags (e.g. `re.IGNORECASE`)
    :returns: Modified string with prefix replaced or prepended.
    :rtype: str
    """
    if not isinstance(s, str):
        return s
    if not old_prefix:
        return new_prefix + s
    try:
        pattern = re.compile(rf'^{old_prefix}', flags)
    except re.error:
        # If compilation fails, fall back to literal prefix matching
        esc = re.escape(old_prefix)
        pattern = re.compile(rf'^{esc}')
    m = pattern.match(s)
    if m:
        return new_prefix + s[m.end():]
    return new_prefix + s


def sort_by_attr_or_key(items: list, field_path: str, reverse=False):
    """
    Sorts a list of objects or dicts by attributes or keys.
    """
    def resolve(item, path):
        current = item
        for part in path.split("."):
            if isinstance(current, dict):
                if part not in current:
                    return None
                current = current[part]
            else:
                current = getattr(current, part, None)
                if current is None:
                    return None
        return current
    return sorted(items, key=lambda item: resolve(item, field_path), reverse=reverse)


class classproperty(property):
    """
    Allows for properties on classes as well as objects.
    """
    def __init__(self, f):
        self.f = f

    def __get__(self, obj, cls=None):
        if cls is None:
            cls = type(obj)
        return self.f(cls)


# NOTE: Monkey patching... hooray!
builtins.classproperty = classproperty


class DotDict(dict):
    """A helper to allow dot notation on dictionaries while supporting standard dict syntax."""
    
    def __getattr__(self, name: str) -> Any:
        try:
            value = self[name]
            # Recursively wrap nested dicts so they also support dot notation
            return DotDict(value) if isinstance(value, dict) else value
        except KeyError:
            raise AttributeError(f"No attribute named '{name}'")
    
    def __setattr__(self, name: str, value: Any) -> None:
        # Allows setting values via dot notation: d.key = value
        self[name] = value
    
    def __delattr__(self, name: str) -> None:
        # Allows deleting values via dot notation: del d.key
        try:
            del self[name]
        except KeyError:
            raise AttributeError(f"No attribute named '{name}'")


class AlembicModes(Enum):
        PATH = "path"
        SCHEMA = "schema"
        USER = "user"
        PASS = "pass"


class Settings(BaseSettings, extra="allow"):
    """
    Pydantic model to hold settings

    Raises:
        FileNotFoundError: Error if database not found.

    """
    database: DotDict = Field(default_factory=DotDict)
    directories: DotDict = Field(default_factory=DotDict)
    package: Any | None = None
    logging_enabled: bool = Field(default=False)
    static: Path = Field(default=Path(__file__).parents[1].joinpath("webui", "static"), validate_default=True)

    def __getattr__(self, name: str) -> Any:
        # Use the public model_extra API
        extra = self.model_extra
        if extra and name in extra:
            value = extra[name]
            # Wrap dictionaries so something like user_data.email works
            return DotDict(value) if isinstance(value, dict) else value
        raise AttributeError(f"'{type(self).__name__}' object has no attribute '{name}'")

    @classproperty
    def main_aux_dir(cls):
        """
        The path of the main directory used by the program.
        """
        if system() == "Windows":
            os_config_dir = "AppData/local"
        else:
            os_config_dir = ".config"
        return Path.home().joinpath(f"{os_config_dir}/submissions_tng")

    @classproperty
    def configdir(cls):
        """
        Path of the config directory. (appended onto main_aux_dir)
        """
        return cls.main_aux_dir.joinpath("config")

    @classproperty
    def logdir(cls):
        """
        Path of the log directory. (appended onto main_aux_dir)
        """
        return cls.main_aux_dir.joinpath("logs")

    @classproperty
    def jinja_env(cls):
        """
        The main jinja2 environment (largely depreciated).
        """
        return Environment()

    def __new__(cls, *args, **kwargs):
        settings_path = kwargs.get("settings_path", None)
        if isinstance(settings_path, str):
                settings_path = Path(settings_path)
        if settings_path is None:
            # NOTE: Check user .config/procedure directory
            if cls.configdir.joinpath("config.yml").exists():
                settings_path = cls.configdir.joinpath("config.yml")
            # NOTE: Check user .procedure directory
            elif Path.home().joinpath(".submissions_tng", "config.yml").exists():
                settings_path = Path.home().joinpath(".submissions_tng", "config.yml")
            # NOTE: finally look in the local config
            else:
                if check_if_app():
                    settings_path = Path(sys._MEIPASS).joinpath("files", "config.yml")
                else:
                    settings_path = project_path.joinpath('src', 'config.yml')
        else:
            # NOTE: check if user defined path is directory
            if settings_path.is_dir():
                settings_path = settings_path.joinpath("config.yml")
            # NOTE: check if user defined path is file
            elif settings_path.is_file():
                settings_path = settings_path
            else:
                raise FileNotFoundError(f"{settings_path} not found.")
        # NOTE: how to load default settings into this?
        print(f"Loading settings from {settings_path}")
        cls.model_config = SettingsConfigDict(yaml_file=settings_path, yaml_file_encoding='utf-8', extra="allow")
        return super().__new__(cls, **kwargs)

    @classmethod
    def settings_customise_sources(
            cls,
            settings_cls: type[BaseSettings],
            init_settings: PydanticBaseSettingsSource,
            env_settings: PydanticBaseSettingsSource,
            dotenv_settings: PydanticBaseSettingsSource,
            file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            YamlConfigSettingsSource(settings_cls),
            init_settings,
            env_settings,
            dotenv_settings,
            file_secret_settings,
        )
    
    @field_validator("directories", mode="before")
    @classmethod
    def enforce_directory_settings(cls, value):
        if isinstance(value, dict):
            directories = DotDict(value)
        elif isinstance(value, DotDict):
            directories = value
        else:
            raise ValidationError(f"Unsupported database model: {value}")
        return directories

    @field_validator('static')
    @classmethod
    def enforce_static_directory(cls, value):
        if check_if_app():
            value = Path(sys._MEIPASS).joinpath("files", "webui", "static")
        return value

    @field_validator("database", mode="before")
    @classmethod
    def enforce_database_settings(cls, value):
        if isinstance(value, dict):
            database = DotDict(value)
        elif isinstance(value, DotDict):
            database = value
        else:
            raise ValidationError(f"Unsupported database model: {value}")
        match database.schema:
            case "sqlite":
                value = f"/{database.path}"
                db_name = f"{database.name}.db"
                template = cls.jinja_env.from_string(
                    "{{ database.schema }}://{{ value }}/{{ db_name }}")
            case "mssql+pyodbc":
                value = database.path
                db_name = database.name
                template = cls.jinja_env.from_string(
                    "{{ database.schema }}://{{ value }}/{{ db_name }}?driver=ODBC+Driver+18+for+SQL+Server&TrustServerCertificate=yes&Trusted_Connection=yes"
                )
            case _:
                tmp = cls.jinja_env.from_string(
                    "{% if database.user %}{{ database.user }}{% if database.password %}:{{ database.password }}{% endif %}{% endif %}@{{ database.path }}")
                value = tmp.render(values=values.data)
                db_name = database.name
        database_path = template.render(database=database, value=value, db_name=db_name)
        print(f"Using {database_path} for database path")
        engine = create_engine(database_path)
        database.engine = engine
        database.session = scoped_session(sessionmaker(bind=engine))
        return database
    
    @field_validator('package', mode="before")
    @classmethod
    def import_package(cls, value):
        import __init__ as package
        if value is None:
            return package
        return value

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        try:
            del kwargs['settings_path']
        except KeyError:
            pass
        self.set_from_db()
        self.set_scripts()
        self.save()

    @contextmanager
    def db_session(self):
        """
        Handles db session operations
        """
        session = self.database.session()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            self.database.session.remove()

    def close_database(self):
        """
        Close the active database session and dispose the engine.
        """
        engine = self.database.engine
        if engine is None and self.database.session is not None:
            try:
                engine = self.database.session.get_bind()
            except Exception:
                engine = None
        if self.database.session is not None:
            try:
                self.database.session.close()
            except Exception as e:
                logger.exception(f"Error closing database session: {e}")
            finally:
                self.database.session = None
        if engine is not None:
            try:
                engine.dispose()
            except Exception as e:
                logger.exception(f"Error disposing database engine: {e}")
            finally:
                self.database.engine = None

    def load_css_file(self, filepath: Path | None = None) -> str:
        """
        Loads css from a file.

        :param filepath: Path of the css file. Defaults to None.
        :type filepath: Path | None
        :returns: Contents of css file (self.static.joinpath("app.css" if filepath was None).
        :rtype: str
        """
        if filepath is None:
            filepath = self.static.joinpath("app.css")
        with open(filepath, "r") as f:
            return f.read()

    def set_from_db(self):
        """
        Retrieves settings from database.
        """
        if 'pytest' in sys.modules:
            output = dict(power_users=['lwark', 'styson', 'ruwang'],
                          super_users=['lwark'],
                          startup_scripts=dict(hello=None),
                          teardown_scripts=dict(goodbye=None)
                          )
        else:
            session = self.database.session
            try:
                has_config = sqla_inspect(self.database.engine).has_table("_configitem")
            except AttributeError as e:
                print(f"Error getting tables: {e}")
                return
            if not has_config:
                print("Couldn't find _configitem table.")
                return
            config_items = session.execute(text("SELECT * FROM _configitem")).all()
            output = {}
            for item in config_items:
                try:
                    output[item[1]] = jloads(item[2])
                except (JSONDecodeError, TypeError):
                    output[item[1]] = item[2]
        for k, v in output.items():
            if not hasattr(self, k):
                self.__setattr__(k, v)

    def set_scripts(self):
        """
        Imports all functions from "scripts" folder, adding them to ctx scripts
        """
        
        if check_if_app():
            p = Path(sys._MEIPASS).joinpath("files", "scripts")
        else:
            p = Path(__file__).parents[2].joinpath("scripts").absolute()
        if p.__str__() not in sys.path:
            sys.path.append(p.__str__())
        # NOTE: Get all .py files that don't have __ in them.
        wanted = set()
        for attr in ("startup_scripts", "teardown_scripts"):
            try:
                wanted.update(getattr(self, attr).keys())
            except AttributeError:
                pass
        modules = [m for m in p.glob("[!__]*.py") if m.stem in wanted]
        for module in modules:
            try:
                mod = import_module(module.stem)
            except ImportError as e:
                logger.exception(f"Error loading module: {e}")
                continue
            for function in getmembers(mod, isfunction):
                name = function[0]
                func = function[1]
                # NOTE: assign function based on its name being in config: startup/teardown
                # NOTE: scripts must be registered using {name: Null} in the database
                try:
                    if name in self.startup_scripts.keys():
                        self.model_extra['startup_scripts'][name] = func
                except AttributeError as e:
                    print(f"Couldn't set startup function due to {e}")
                    pass
                try:
                    if name in self.teardown_scripts.keys():
                        self.model_extra['teardown_scripts'][name] = func
                except AttributeError as e:
                    print(f"Couldn't set teardown function due to {e}")
                    pass
        
    @timer
    def run_startup(self):
        """
        Runs startup scripts.
        """
        try:
            for script in self.startup_scripts.values():
                try:
                    logger.info(f"Running startup script: {script.__name__}")
                    thread = Thread(target=script, args=(ctx,))
                    thread.start()
                except AttributeError:
                    logger.error(f"Couldn't run startup script: {script}")
        except AttributeError:
            pass

    @timer
    def run_teardown(self):
        """
        Runs teardown scripts.
        """
        threads = []
        try:
            for script in self.teardown_scripts.values():
                try:
                    logger.info(f"Running teardown script: {script.__name__}")
                    thread = Thread(target=script, args=(ctx,))
                    thread.start()
                    threads.append(thread)
                except AttributeError:
                    logger.exception(f"Couldn't run teardown script: {script}")
        except AttributeError:
            logger.exception(f"Couldn't run teardown scripts.")
        finally:
            # NOTE: Let teardown scripts (e.g. a database backup) finish before the database is closed under them.
            for thread in threads:
                thread.join(timeout=60)
            self.close_database()
            
    @classmethod
    def get_alembic_db_path(cls, alembic_path, mode:AlembicModes = AlembicModes.PATH) -> Path | str | None:
        """
        Retrieves database variables from alembic.ini file.
        Currently unused, but will keep it around.

        :param alembic_path: Path of the alembic.ini file.
        :type alembic_path: Any
        :param mode: Variable of interest.
        :type mode: Literal['path', 'schema', 'user', 'pass']
        :returns: Path of the alembic file.
        :rtype: Path | str | None
        """
        c = ConfigParser()
        c.read(alembic_path)
        url = c['alembic']['sqlalchemy.url']
        match mode:
            case AlembicModes.PATH:
                path = rsub(r"^.*//", "", url)
                path = rsub(r"^.*@", "", path)
                return Path(path)
            case AlembicModes.SCHEMA:
                return url[:url.index(":")]
            case AlembicModes.USER:
                url = rsub(r"^.*//", "", url)
                try:
                    return url[:url.index("@")].split(":")[0]
                except (IndexError, ValueError) as e:
                    logger.exception(f"Couldn't parse url: {url}")
                    return None
            case AlembicModes.PASS:
                url = rsub(r"^.*//", "", url)
                try:
                    return url[:url.index("@")].split(":")[1]
                except (IndexError, ValueError) as e:
                    logger.exception(f"Couldn't parse url: {url}")
                    return None

    def save(self):
        """
        Saves setting file.
        """
        if not self.configdir.joinpath("config.yml").exists():
            try:
                self.configdir.mkdir(parents=True)
            except FileExistsError:
                logger.warning(f"Config directory {self.configdir} already exists.")
            try:
                self.logdir.mkdir(parents=True)
            except FileExistsError:
                logger.warning(f"Logging directory {self.configdir} already exists.")
            dicto = {}
            for k, v in self.__dict__.items():
                if k in ['package']:
                    continue
                match v:
                    case Path():
                        if v.is_dir():
                            v = v.absolute().__str__()
                        elif v.is_file():
                            v = v.parent.absolute().__str__()
                        else:
                            v = v.__str__()
                    case _:
                        pass
                dicto[k] = v
            with open(self.configdir.joinpath("config.yml"), 'w') as f:
                ydump(dicto, f)

ctx = Settings()
