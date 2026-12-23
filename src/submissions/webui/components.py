"""
Reuseable components to be used in htpy.
"""
from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
from typing import List
from pathlib import Path
from markupsafe import Markup
import htpy as h
from datetime import date, datetime, timedelta
from pandas import DataFrame
from . import css

nbsp = Markup("&nbsp;")

def _plain(node) -> str:
    # NOTE: htpy renders markupsafe.Markup; WebView2 (via pythonnet) only accepts a plain str.
    return str.__str__(str(node))

def _tab(spaces:int):
    return nbsp * spaces

def default_head(title: str):
    from . import css
    return h.head[h.meta(charset="utf-8"), h.title[title], h.style[Markup(css)]]

def _option(value):
    return h.option(value=value)[value]

# def _asset(kind: str, name: str) -> Markup:
#     """
#     The contents of templates/<kind>/<name>.<kind> (css or js), inlined as render_details_template does.
#     """
#     from tools import jinja_env
#     folder = Path(jinja_env.loader.searchpath[0])
#     return Markup(folder.joinpath(kind, f"{name}.{kind}").read_text(encoding="utf-8"))

def _text(value) -> str | None:
    # NOTE: htpy attribute values must be text; None leaves the attribute out.
    return None if value is None else str(value)

def _label(item: dict):
    return h.label(for_=item["field"], style="font-size: medium;")[
        f"{item['field']} ",
        h.div(class_="tooltip")[h.u(style="color: blue;")["?"], h.span(class_="tooltiptext")[item["tooltip"]]],
        ":",
    ]

def _options(values, **attrs):
    return (h.option(value=_text(value), **attrs)[_text(value)] for value in values or [])

def _relationship_list(field: str, item: dict):
    return h.div(id=field, class_="dual-listbox-container relationshiplist")[
        h.div(class_="selected-list list-panel")[
            h.h4["Selected Options"],
            h.select(id=f"{field}_selectedOptions", multiple=True, size="10", class_="relationship selected")[
                _options(item["value"], class_="relationship")
            ],
        ],
        h.div(class_="controls")[
            h.button(type="button", id=f"{field}_addSelected", name=field, class_="addSelectedBtn")["<"],
            h.button(type="button", id=f"{field}_removeSelected", name=field, class_="removeSelectedBtn")[">"],
        ],
        h.div(class_="available-list list-panel")[
            h.h4["Available Options"],
            h.select(id=f"{field}_availableOptions", multiple=True, size="10", class_="relationship available")[
                _options(item["excluded"], class_="relationship")
            ],
        ],
    ]


def _association_list(field: str, item: dict):
    return h.fragment[h.div(id=field, class_="dual-listbox-container associationlist")[
        h.div(class_="selected-list list-panel")[
            h.h4["Selected Options"],
            # NOTE: Clicking a selected item can show its settings below (see ManagerForm.get_results_order_form).
            h.select(id=f"{field}_selectedOptions", size="10", class_="association-selected", data_field=field)[
                _options(item["value"])
            ],
        ],
        h.div(class_="controls")[
            h.button(type="button", id=f"{field}_addSelected", name=field, class_="addSelectedBtn association")["<"],
            h.button(type="button", id=f"{field}_removeSelected", name=field, class_="removeSelectedBtn association")[">"],
        ],
        h.div(class_="available-list list-panel")[
            h.h4["Available Options"],
            h.select(id=f"{field}_availableOptions", multiple=True, size="10", class_="association-available",
                    data_field=field)[
                _options(item["excluded"])
            ],
        ],
        h.form(id=f"{field}association_Form", class_="associationForm"),
    ],
        # NOTE: Filled when a selected item is clicked (e.g. a results type's order lists).
        h.div(id=f"{field}_orderRow", class_="order-row"),
    ]

def _active_name_cards(items: List[dict]):
    return (h.li(class_="order-list-item", draggable="true")[
        h.span(class_="handle")["☰"],
        h.input(type="checkbox", class_="details-order-check", id=f"{item['name']}-details-box", name=item['name'], checked=item['details'], title="Show on the details page."),
        h.input(type="checkbox", class_="writer-order-check", id=f"{item['name']}-writer-box", name=item['name'], checked=item['writer'], title="Show in the export file."),
        h.span(class_="order-span")[item['name']]
    ] for item in items)

def _keyed_order_column(field: str, key: str, title: str, items: List[dict]):
    """
    One order list for one key of a dict-valued ordering field, e.g. ProcedureType.resultstype_sample_exclude_order
    for "Qubit". The container carries data-key, so ordered_list_js sends changes to update_results_order.
    """
    return h.div(class_="order-column")[
        h.label(style="font-size: medium;")[title],
        h.div(id=field, class_="order-list-container", data_key=key)[
            h.ul(class_="list-panel", align="center")[
                _active_name_cards(items) if items else h.li["No fields found in recent results."]
            ]
        ],
    ]

def _order_active_list(field: str, item: dict):
    return h.div(id=field, class_="order-list-container")[
        h.ul(class_="list-panel", align="center")[
            _active_name_cards(item['value'])
        ]
    ]


def _date_range_picker(start_date=None, end_date=None):
    if not start_date:
        start_date = (date.today() - timedelta(days=180)).isoformat()
    if not end_date:
        end_date = date.today().isoformat()
    return h.fieldset[
                h.legend["Dates"],
                h.label["From ", h.input(type="date", id="start", value=start_date)],
                h.label["To ", h.input(type="date", id="end", value=end_date)]
            ]

def _control(item: dict):
    """
    The input for one form_dictionary entry, following manager_form.html. None for types it has no input for.
    """
    field, value = item["field"], item["value"]
    match item["type"]:
        case "STR":
            kind = field if field in ("phone", "email") else "text"
            return h.input(type=kind, id=field, name=field, value=_text(value), data_field=field)
        case "INT":
            return h.input(type="number", id=field, name=field, value=_text(value), data_field=field)
        case "FLOAT":
            return h.input(type="number", step="0.1", id=field, name=field, value=_text(value), data_field=field)
        case "BOOL":
            return h.input(type="checkbox", id=field, name=field, checked=bool(value),
                           data_field=field)
        case "DATETIME":
            if isinstance(value, datetime):
                value = value.date().isoformat()
            elif isinstance(value, date):
                value = value.isoformat()
            return h.input(type="date", id=field, name=field, value=_text(value), data_field=field)
        case "RELATIONSHIPSCALAR":
            return h.select(id=field, name=field, data_field=field)[
                h.option(value=_text(value), selected=True)["" if value == "NA" else _text(value)],
                _options(item["excluded"]),
            ]
        case "RELATIONSHIPLIST":
            return _relationship_list(field, item)
        case "ASSOCIATIONLIST" | "OBJECTASSOCIATIONPROXYINSTANCE":
            return _association_list(field, item)
        case "ORDERINPUTSCALAR":
            return _order_active_list(field, item)

    return None

def _render_dataframe(df: DataFrame, index: bool = False):
    """
    Convert a pandas dataframe into htpy elements
    """
    # if formatter is None:
    #     from backend.validators.pydant import PydBaseClass
    #     formatter = PydBaseClass
    return h.table(".pandas-table")[
        h.thead[
            h.tr[(h.th(style="border: 1px solid black;")[col] for col in df.columns)]
        ],
        h.tbody[
            (
                h.tr[
                    (h.td(style="border: 1px solid black;")[val] for val in row)
                ]
                for row in df.itertuples(index=index)
            )
        ],
    ]


__all__ = ["_plain", "_text", "_label", "_options", "_relationship_list", "_association_list", "_control",
           "_active_name_cards", "_order_active_list", "_date_range_picker", "_tab", "_render_dataframe", "default_head",
           "_option", "_keyed_order_column"]