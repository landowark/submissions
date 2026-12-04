from pscript import py2js

def search_page_script():
    """
    Runs in the browser. PScript compiles this function to JavaScript (see BROWSER_JS), so it uses the
    browser's `window` and `document`, and JavaScript rules apply to numbers and objects.
    """
    state = {"timer": None, "columns": [], "data": [], "sort_col": None, "sort_asc": True}

    def message(text):
        document.getElementById("message").textContent = text
    
    def subclass():
        # NOTE: `is not None` rather than truthiness: PScript treats a <select> with no options as falsy.
        select = document.getElementById("subclass")
        return select.value if select is not None else None
    
    async def build_fields():
        try:
            names = await window.pywebview.api.fields(subclass())
        except Exception as err:
            message("Couldn't load search fields: " + err.message)
            return
        holder = document.getElementById("fields")
        holder.replaceChildren()
        for name in names:
            holder.append(field_input(name))
        await run()
    
    def field_input(name):
        label = document.createElement("label")
        box = document.createElement("input")
        box.dataset.field = name
        box.oninput = schedule
        box.onkeydown = lambda event: run() if event.key == "Enter" else None
        label.append(name, box)
        return label
    
    def schedule():
        window.clearTimeout(state["timer"])
        state["timer"] = window.setTimeout(run, 300)
    
    async def run():
        fields = {}
        for box in window.Array.prototype.slice.call(document.querySelectorAll("#fields input")):
            if box.value:
                fields[box.dataset.field] = box.value
        try:
            result = await window.pywebview.api.search(fields, subclass())
        except Exception as err:
            message("Search failed: " + err.message)
            return
        state["columns"] = result.columns
        state["data"] = result.data
        state["sort_col"] = None
        render()
    
    def sort_by(index):
        state["sort_asc"] = (not state["sort_asc"]) if state["sort_col"] == index else True
        state["sort_col"] = index
        render()
    
    def header_cell(column, index):
        th = document.createElement("th")
        arrow = ""
        if state["sort_col"] == index:
            arrow = " ▲" if state["sort_asc"] else " ▼"
        th.textContent = column + arrow
        th.onclick = lambda: sort_by(index)
        return th
    
    async def open_row(index):
        opened = await window.pywebview.api.open(index)
        if not opened.ok:
            message(opened.message)
    
    def result_row(row, index):
        # NOTE: A function per row, so each row's double-click keeps its own index (JS loop variables don't).
        tr = document.createElement("tr")
        for value in row:
            td = document.createElement("td")
            td.textContent = "" if value is None else str(value)
            tr.append(td)
        tr.ondblclick = lambda: open_row(index)
        return tr
    
    def render():
        # NOTE: Each row keeps its original index, so double-click still opens the right object after sorting.
        rows = [{"row": row, "index": index} for index, row in enumerate(state["data"])]
        column = state["sort_col"]
        if column is not None:
            direction = 1 if state["sort_asc"] else -1
            def compare(a, b):
                left = "" if a["row"][column] is None else str(a["row"][column])
                right = "" if b["row"][column] is None else str(b["row"][column])
                return left.localeCompare(right, undefined, {"numeric": True}) * direction
            # NOTE: The browser's own sort with a comparator, to keep number-aware ordering (RSL-9 before RSL-10).
            window.Array.prototype.sort.call(rows, compare)
        head = document.createElement("tr")
        for index, name in enumerate(state["columns"]):
            head.append(header_cell(name, index))
        document.querySelector("thead").replaceChildren(head)
        body = document.querySelector("tbody")
        body.replaceChildren()
        for item in rows:
            body.append(result_row(item["row"], item["index"]))
        count = len(state["data"])
        if count:
            limit = " (first 50)" if count >= 50 else ""
            verb = document.body.dataset.verb or "open"
            message(f"{count} result(s){limit}. Double-click a row to {verb} it.")
        else:
            message("No matches.")
    
    select = document.getElementById("subclass")
    if select is not None:
        select.addEventListener("change", build_fields)
    if window.pywebview and window.pywebview.api and window.pywebview.api.fields:
        build_fields()
    else:
        window.addEventListener("pywebviewready", build_fields)

# NOTE: Compiled once, when this module is imported.
SEARCH_PAGE_JS = py2js(search_page_script) + "\nsearch_page_script();\n"
