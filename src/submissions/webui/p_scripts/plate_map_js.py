"""
Browser code for the plate map on the procedure form: selecting and dragging wells (or whole rows/columns) and the
right-click menu (insert EN / positive / negative control, remove sample). Port of templates/js/grid_drag.js and
templates/js/context_menu.js. After every change the whole layout goes to ProcedureApi.rearrange_plate.
Compiled to JavaScript with PScript.
"""
from __future__ import annotations
from pscript import py2js


def plate_map_script():
    """
    Runs in the browser (see PLATE_MAP_JS).

    Page contract:
      #plate-container: the plate, with data-rows / data-columns. Its children are the wells (`.well`), in column order
        (down the first column, then the next), each with the sample id in data-sample ("" for an empty well).
      an element with data-plate: the run's plate number, used to name new controls (EN1-<plate>, ...).
      #context-menu with #menu-header and `.context-menu__link` items carrying data-action.
    """
    plate = document.getElementById("plate-container")
    if plate is None:
        return
    menu = document.getElementById("context-menu")
    rows = int(plate.dataset.rows or 8)
    columns = int(plate.dataset.columns or 12)
    # NOTE: selected well positions (indexes into the plate's children), the last clicked one, the dragged well and the
    # well the menu was opened on. In a dict so the nested functions can change them.
    state = {"selected": [], "last": None, "dragged": None, "menu_well": None, "insert_target": None,
        "last_column": None}

    def api():
        return window.pywebview.api if window.pywebview else None

    def wells():
        # NOTE: children isn't a JS Array, so copy it before looping (PScript's `for` needs a real array).
        return window.Array.prototype.slice.call(plate.children)

    def index_of(well):
        return wells().indexOf(well)

    def plate_number():
        holder = document.querySelector("[data-plate]")
        return holder.dataset.plate if holder is not None else ""

    def send_layout():
        """
        The whole plate in order, as PydProcedure.update_samples expects: [{sample_id, index}], index from 1,
        sample_id "" for an empty well.
        """
        layout = []
        for position, well in enumerate(wells()):
            layout.append({"sample_id": well.dataset.sample or "", "index": position + 1})
        api().rearrange_plate(layout)

    def highlight():
        for position, well in enumerate(wells()):
            if position in state["selected"]:
                well.classList.add("selected")
            else:
                well.classList.remove("selected")
                  # NOTE: Column headers show their arrows while their whole column is selected.
        headers = document.querySelectorAll("#plate-column-header .column-header")
        for column in range(len(headers)):
            if all([column * rows + row in state["selected"] for row in range(rows)]):
                headers[column].classList.add("selected")
            else:
                headers[column].classList.remove("selected")

    def on_click(event):
        if event.target.closest(".context-menu__link") is not None:
            return   # handled by on_menu_click
        hide_menu()
        well = event.target.closest(".well")
        if well is None or well.parentNode is not plate:
            return
        position = index_of(well)
        if event.ctrlKey:
            # NOTE: Ctrl+click adds or removes one well.
            if position in state["selected"]:
                state["selected"] = [p for p in state["selected"] if p != position]
            else:
                state["selected"] = state["selected"] + [position]
            state["last"] = position
        elif event.shiftKey and state["last"] is not None:
            # NOTE: Shift+click adds everything between the last click and this one.
            for p in range(min(state["last"], position), max(state["last"], position) + 1):
                if p not in state["selected"]:
                    state["selected"] = state["selected"] + [p]
        else:
            state["selected"] = []
            state["last"] = position
        highlight()

    def selected_rows():
        found = []
        for p in state["selected"]:
            if p % rows not in found:
                found.append(p % rows)
        return sorted(found)

    def selected_columns():
        found = []
        for p in state["selected"]:
            if p // rows not in found:
                found.append(p // rows)
        return sorted(found)

    def full_row(row):
        return all([column * rows + row in state["selected"] for column in range(columns)])

    def full_column(column):
        return all([column * rows + row in state["selected"] for row in range(rows)])

    def insert_before(well, reference):
        if reference is not None:
            plate.insertBefore(well, reference)
        else:
            plate.appendChild(well)

    def reorder(items, chosen, target):
        """
        items with those at the chosen positions moved so they land on target: starting at it when moving back,
        ending at it when moving forward.
        """
        moving = [items[i] for i in chosen]
        rest = [items[i] for i in range(len(items)) if i not in chosen]
        if target < min(chosen):
            at = len([i for i in range(target) if i not in chosen])
        else:
            at = len([i for i in range(target + 1) if i not in chosen])
        return rest[:at] + moving + rest[at:]

    def grid():
        # NOTE: The plate as columns of wells (it fills down each column, then right).
        current = wells()
        return [[current[column * rows + row] for row in range(rows)] for column in range(columns)]

    def rebuild(grid_columns):
        for column in grid_columns:
            for well in column:
                plate.appendChild(well)

    def move_rows(chosen, target_row):
        # NOTE: A row's wells sit one per column, so each column is reordered the same way.
        if min(chosen) <= target_row <= max(chosen):
            return
        rebuild([reorder(column, chosen, target_row) for column in grid()])

    def move_columns(chosen, target_column):
        if min(chosen) <= target_column <= max(chosen):
            return
        rebuild(reorder(grid(), chosen, target_column))

    def shift_columns(chosen, step):
        """
        Moves each chosen column one place left (step -1) or right (step 1), keeping any gaps between them. Nothing
        moves if a chosen column is already at that edge. Returns the columns' new indexes ([] if nothing moved).
        """
        if len(wells()) != rows * columns:
            return []
        if (step < 0 and min(chosen) == 0) or (step > 0 and max(chosen) == columns - 1):
            return []
        layout = grid()
        # NOTE: Left: swap from the leftmost chosen column outwards, right: from the rightmost, so a column never
        #  swaps with one that has already moved.
        order = sorted(chosen)
        if step > 0:
            order.reverse()
        for column in order:
            layout[column], layout[column + step] = layout[column + step], layout[column]
        rebuild(layout)
        return [column + step for column in chosen]

    def select_columns(chosen):
        state["selected"] = [column * rows + row for column in chosen for row in range(rows)]
        highlight()

    def full_selected_columns():
        # NOTE: The selected columns if the selection is exactly whole columns, otherwise [].
        chosen = selected_columns()
        if len(chosen) == 0 or len(state["selected"]) != len(chosen) * rows:
            return []
        return chosen

    def move_selected_columns(step):
        moved = shift_columns(full_selected_columns(), step)
        if len(moved):
            select_columns(moved)
            send_layout()

    def on_header_click(event):
        header = event.target.closest(".column-header")
        if header is None:
            return
        column = int(header.dataset.column)
        button = event.target.closest(".column-move")
        if button is not None:
            # NOTE: The arrows move every selected whole column if this column is one of them, else just this one.
            chosen = full_selected_columns()
            if column not in chosen:
                chosen = [column]
            moved = shift_columns(chosen, int(button.dataset.step))
            if len(moved):
                select_columns(moved)
                send_layout()
            return
        # NOTE: The number selects the column; Ctrl+click adds or removes one, Shift+click selects a range.
        chosen = full_selected_columns()
        if event.ctrlKey:
            if column in chosen:
                chosen = [c for c in chosen if c != column]
            else:
                chosen = chosen + [column]
        elif event.shiftKey and state["last_column"] is not None:
            chosen = list(range(min(state["last_column"], column), max(state["last_column"], column) + 1))
        else:
            chosen = [column]
        state["last_column"] = column
        select_columns(sorted(chosen))

    def move_well(from_position, to_position):
        current = wells()
        if from_position < to_position:
            insert_before(current[from_position], current[to_position].nextSibling)
        else:
            insert_before(current[from_position], current[to_position])

    def on_dragstart(event):
        well = event.target.closest(".well")
        if well is None or well.parentNode is not plate:
            return
        position = index_of(well)
        if position not in state["selected"]:
            state["selected"] = [position]
            highlight()
        state["dragged"] = well
        well.style.opacity = "0.5"
        # NOTE: Some engines won't start a drag unless data is set.
        event.dataTransfer.setData("text/plain", "")

    def on_dragend(event):
        if state["dragged"] is not None:
            state["dragged"].style.opacity = "1"
            state["dragged"] = None

    def on_dragover(event):
        if state["dragged"] is not None and event.target.closest("#plate-container") is not None:
            event.preventDefault()

    def on_drop(event):
        dragged = state["dragged"]
        target = event.target.closest(".well")
        if dragged is None or target is None or target is dragged or target.parentNode is not plate:
            return
        event.preventDefault()
        from_position = index_of(dragged)
        to_position = index_of(target)
        chosen_rows = selected_rows()
        chosen_columns = selected_columns()
        whole_plate = len(wells()) == rows * columns
        if whole_plate and len(chosen_rows) and all([full_row(row) for row in chosen_rows]):
            move_rows(chosen_rows, to_position % rows)
        elif whole_plate and len(chosen_columns) and all([full_column(column) for column in chosen_columns]):
            move_columns(chosen_columns, to_position // rows)
        else:
            move_well(from_position, to_position)
        state["selected"] = []
        highlight()
        send_layout()

    def hide_menu():
        if menu is not None:
            menu.classList.remove("context-menu--active")
        state["menu_well"] = None

    def on_contextmenu(event):
        well = event.target.closest(".well")
        if well is None or well.parentNode is not plate or menu is None:
            hide_menu()
            return
        event.preventDefault()
        state["menu_well"] = well
        document.getElementById("menu-header").textContent = well.dataset.sample or "Empty well"
        menu.classList.add("context-menu--active")
        # NOTE: Kept inside the window, as positionMenu did.
        width = menu.offsetWidth + 4
        height = menu.offsetHeight + 4
        menu.style.left = str(min(event.clientX, window.innerWidth - width)) + "px"
        menu.style.top = str(min(event.clientY, window.innerHeight - height)) + "px"

    def new_well(sample_id, classes):
        well = document.createElement("div")
        well.className = "well" + (" " + classes if classes else "")
        well.setAttribute("draggable", "true")
        well.dataset.sample = sample_id
        label = document.createElement("p")
        label.style.cssText = "font-size: 0.7em; text-align: center; word-wrap: break-word;"
        label.textContent = sample_id
        well.appendChild(label)
        return well

    def drop_last_empty_well():
        # NOTE: A new control takes a well, so the plate gives up its last empty one (searching from the end).
        current = wells()
        for position in range(len(current) - 1, -1, -1):
            if not current[position].dataset.sample:
                current[position].remove()
                return

    def insert_control(target, prefix, classes):
        number = len(count_controls(prefix)) + 1
        output = prefix + str(number) + "-"
        while len(count_controls(prefix=output)) > 0:
            number += 1
            output = prefix + str(number) + "-"
        place(target, new_well(output + plate_number(), classes))

    def insert_sample(sample_id):
        """
        Puts a sample picked in the Insert Sample search (ProcedureApi.find_sample) into the well the menu was opened
        on. Called by Python with evaluate_js; returns "" when it went in, otherwise the reason, which the search
        window shows (and stays open).
        """
        target = state["insert_target"]
        if target is None or target.parentNode is not plate:
            return "Right-click a well on the plate and choose Insert Sample first."
        for well in wells():
            if well.dataset.sample == sample_id:
                return sample_id + " is already on this plate."
        state["insert_target"] = None
        place(target, new_well(sample_id, "sample"))
        send_layout()
        return ""

    window.insert_sample = insert_sample

    def place(target, well):
        if not target.dataset.sample:
            # NOTE: An empty well is simply replaced, so no other well moves.
            target.replaceWith(well)
        else:
            # NOTE: A well with a sample keeps it: the new well goes in before it, the wells after it shift along one,
            # and the plate gives up its last empty well to stay the same size.
            plate.insertBefore(well, target)
            drop_last_empty_well()

    def remove_sample(target):
        plate.insertBefore(new_well("", ""), target)
        target.remove()

    def on_menu_click(event):
        link = event.target.closest(".context-menu__link")
        if link is None:
            return
        event.preventDefault()
        target = state["menu_well"]
        hide_menu()
        if target is None:
            return
        action = link.dataset.action
        print(target)
        if action == "InsertEN":
            insert_control(target, "EN", "EN negativecontrol")
        elif action == "InsertPositive":
            insert_control(target, "PC", "positivecontrol")
        elif action == "InsertNegative":
            insert_control(target, "NC", "negativecontrol")
        elif action == "RemoveSample":
              remove_sample(target)
        elif action == "InsertSample":
            # NOTE: The well is filled later, by insert_sample, once a sample is picked in the search window.
            state["insert_target"] = target
            api().find_sample()
            return
        else:
            window.console.warn("Plate action not available: " + action)
            return
        send_layout()

    def count_controls(prefix):
        # NOTE: Find divs that begin with the first 2 letters of the target string.
        return document.querySelectorAll(f'div[data-sample^="{prefix}"]')

    def on_keyup(event):
        if event.key == "Escape":
            hide_menu()

    def on_keydown(event):
        # NOTE: Alt+Left / Alt+Right move the selected whole columns, unless typing in a field.
        if not event.altKey or event.key not in ("ArrowLeft", "ArrowRight"):
            return
        if event.target.closest("input, textarea, select") is not None:
            return
        if len(full_selected_columns()) == 0:
            return
        event.preventDefault()
        move_selected_columns(-1 if event.key == "ArrowLeft" else 1)

    plate.addEventListener("dragstart", on_dragstart)
    plate.addEventListener("dragend", on_dragend)
    plate.addEventListener("dragover", on_dragover)
    plate.addEventListener("drop", on_drop)
    document.addEventListener("click", on_click)
    document.addEventListener("click", on_menu_click)
    document.addEventListener("contextmenu", on_contextmenu)
    document.addEventListener("keyup", on_keyup)
    document.addEventListener("keydown", on_keydown)
    column_header = document.getElementById("plate-column-header")
    if column_header is not None:
        column_header.addEventListener("click", on_header_click)


# NOTE: Compiled once, when this module is imported.
PLATE_MAP_JS = py2js(plate_map_script) + "\nplate_map_script();\n"