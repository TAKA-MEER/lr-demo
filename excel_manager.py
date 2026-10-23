"""
excel_manager.py

Wraps openpyxl to keep a live in-memory view of the target spreadsheet,
track a "current row" pointer, and write values as they come in from voice.

Also supports looking up an existing row by one or more "ID columns"
(e.g. a serial number or a date column) so the user can jump to and edit
an existing entry instead of always appending sequentially.
"""

import datetime
import os
import shutil
import openpyxl


def _values_match(cell_value, kind, target_value):
    """Compare a cell's existing value against a parsed identifier value."""
    if cell_value is None or cell_value == "":
        return False

    if kind == "date":
        if isinstance(cell_value, datetime.datetime):
            cell_date = cell_value.date()
        elif isinstance(cell_value, datetime.date):
            cell_date = cell_value
        else:
            from identifier_parser import parse_date
            cell_date = parse_date(str(cell_value))
        return cell_date == target_value

    if kind == "number":
        try:
            return abs(float(cell_value) - float(target_value)) < 1e-9
        except (TypeError, ValueError):
            return False

    # text — compared without regard to case, spaces or hyphens, so a
    # spoken "TR90524" finds a cell holding "TR-90524".
    from identifier_parser import canonical_id
    return canonical_id(cell_value) == canonical_id(target_value)


# Fewest digits two IDs must share before "same number, different
# letters" is accepted as the same ID. Short numbers collide too easily.
MIN_ID_DIGITS_FOR_LOOSE_MATCH = 3


class ExcelManager:
    def __init__(self, filepath, sheet_name=None):
        self.filepath = filepath
        if not os.path.exists(filepath):
            # Create a fresh workbook if it doesn't exist yet
            wb = openpyxl.Workbook()
            wb.active.title = sheet_name or "Sheet1"
            wb.save(filepath)

        self.wb = openpyxl.load_workbook(filepath)
        self.ws = self.wb[sheet_name] if sheet_name else self.wb.active

        self.headers = self._read_headers()
        self.key_columns = []  # column names usable as row-lookup IDs
        self.text_columns = []  # column names that store words/phrases, not numbers
        self.current_row = self._first_empty_row()
        self._last_write = None  # (row, col_letter) for undo

    # ---------- headers / structure ----------

    def _read_headers(self):
        headers = {}
        for col_idx, cell in enumerate(self.ws[1], start=1):
            if cell.value:
                headers[str(cell.value).strip()] = col_idx
        return headers

    def ensure_headers(self, column_names):
        """Make sure the given column names exist as headers in row 1."""
        changed = False
        next_col = (max(self.headers.values()) + 1) if self.headers else 1
        for name in column_names:
            if name not in self.headers:
                self.ws.cell(row=1, column=next_col, value=name)
                self.headers[name] = next_col
                next_col += 1
                changed = True
        if changed:
            self.save()
        return changed

    def _first_empty_row(self):
        row = 2
        while any(self.ws.cell(row=row, column=c).value not in (None, "")
                   for c in self.headers.values()):
            row += 1
        return row

    # ---------- data access ----------

    def get_grid(self):
        """Return (headers_list, rows) for display in the GUI, where each
        entry in rows is (row_number, values_list). The row_number is the
        real Excel row (2 = first data row) — callers should use it
        directly to identify the current row rather than the row's
        position in this list, since empty rows are skipped here and
        that would otherwise throw off any position-based arithmetic."""
        headers_list = sorted(self.headers.keys(), key=lambda h: self.headers[h])
        rows = []
        max_row = max(self.ws.max_row, self.current_row)
        for r in range(2, max_row + 1):
            row_vals = [self.ws.cell(row=r, column=self.headers[h]).value for h in headers_list]
            if any(v not in (None, "") for v in row_vals) or r == self.current_row:
                rows.append((r, row_vals))
        return headers_list, rows

    def set_value(self, column_name, value):
        self.set_cell(self.current_row, column_name, value)

    def set_cell(self, row_number, column_name, value):
        """Writes a value to a specific row (not necessarily current_row) —
        used for directly editing a grid cell, as opposed to set_value's
        voice-input path which always targets the current row."""
        if column_name not in self.headers:
            raise KeyError(f"Column '{column_name}' not found in sheet headers")
        col_idx = self.headers[column_name]
        # openpyxl's cell(value=None) is a no-op rather than a clear (see
        # undo_last for the same quirk) — set .value directly so clearing
        # a cell via a direct edit actually works.
        self.ws.cell(row=row_number, column=col_idx).value = value
        self._last_write = (row_number, col_idx)
        self.save()

    def undo_last(self):
        if self._last_write:
            row, col = self._last_write
            self.ws.cell(row=row, column=col).value = None
            self._last_write = None
            self.save()
            return True
        return False

    def next_row(self):
        self.current_row += 1
        self._last_write = None

    def find_row_by_criteria(self, criteria):
        """
        criteria: list of (column_name, kind, value) tuples, as produced by
        identifier_parser.parse_identifier(). Returns the first row (2-indexed)
        where every given column matches, or None if no row matches.
        """
        if not criteria:
            return None
        max_row = max(self.ws.max_row, self.current_row)
        for r in range(2, max_row + 1):
            ok = True
            for col, kind, val in criteria:
                col_idx = self.headers.get(col)
                if col_idx is None:
                    ok = False
                    break
                cell_val = self.ws.cell(row=r, column=col_idx).value
                if not _values_match(cell_val, kind, val):
                    ok = False
                    break
            if ok:
                return r
        return None

    def find_row_by_id_digits(self, criteria):
        """
        Fallback for when find_row_by_criteria() finds nothing: the letter
        part of a spoken serial number is far more often misheard than its
        digits ("TR-90524" comes back as "DR90524" or "ER90524"), so this
        looks for a row whose ID has the same DIGITS even though the
        letters differ. Dates in `criteria` must still match exactly.

        Only succeeds when exactly ONE row qualifies — if two rows share
        those digits there is no telling which was meant. Returns
        (row, [(column_name, heard_value, cell_value), ...]) listing the
        IDs that were matched by digits only, or None.
        """
        from identifier_parser import id_digits

        loose_columns = [
            col for col, kind, val in criteria
            if kind != "date" and len(id_digits(val)) >= MIN_ID_DIGITS_FOR_LOOSE_MATCH
        ]
        if not loose_columns:
            return None

        found = []
        max_row = max(self.ws.max_row, self.current_row)
        for r in range(2, max_row + 1):
            differences = []
            ok = True
            for col, kind, val in criteria:
                col_idx = self.headers.get(col)
                if col_idx is None:
                    ok = False
                    break
                cell_val = self.ws.cell(row=r, column=col_idx).value
                if _values_match(cell_val, kind, val):
                    continue
                if col in loose_columns and id_digits(cell_val) == id_digits(val):
                    differences.append((col, val, cell_val))
                    continue
                ok = False
                break
            if ok and differences:
                found.append((r, differences))
        return found[0] if len(found) == 1 else None

    # Header words that mark a column as holding dates.
    _DATE_HEADER_WORDS = ("日付", "年月日", "日時", "検査日", "試験日", "date")

    def is_date_column(self, column_name):
        """Whether a column holds dates: its header says so (日付, Date…),
        or a cell already in it is a date or formatted as one."""
        if any(w in column_name.lower() for w in self._DATE_HEADER_WORDS):
            return True
        col_idx = self.headers.get(column_name)
        if col_idx is None:
            return False
        for r in range(2, min(self.ws.max_row, 200) + 1):
            cell = self.ws.cell(row=r, column=col_idx)
            if isinstance(cell.value, (datetime.date, datetime.datetime)) or (
                    cell.value is not None and cell.is_date):
                return True
        return False

    def common_id_prefix(self, column_name):
        """The letter prefix shared by every existing ID in a column
        ("TR" if they all look like TR-xxxxx), or None if there are fewer
        than two IDs, they have no letters, or they don't all agree."""
        from identifier_parser import id_prefix

        col_idx = self.headers.get(column_name)
        if col_idx is None:
            return None
        prefixes = []
        for r in range(2, self.ws.max_row + 1):
            cell_val = self.ws.cell(row=r, column=col_idx).value
            if cell_val not in (None, ""):
                prefixes.append(id_prefix(cell_val))
        if len(prefixes) < 2 or not prefixes[0] or len(set(prefixes)) != 1:
            return None
        return prefixes[0]

    def _last_data_row(self):
        """Number of the last row that actually holds a value (1 = only
        the header row). ws.max_row can't be used for this: merely
        READING an empty cell through ws.cell() makes openpyxl count that
        row, so max_row creeps past the real data."""
        for r in range(self.ws.max_row, 1, -1):
            if any(self.ws.cell(row=r, column=c).value not in (None, "")
                   for c in self.headers.values()):
                return r
        return 1

    def start_new_row(self):
        """Move the current-row pointer to a fresh, unused row directly
        below the last row that has data in it."""
        self.current_row = self._last_data_row() + 1
        self._last_write = None
        return self.current_row

    def save(self):
        # Write to a temp file then replace, to avoid corrupting the file
        # if something goes wrong mid-write (e.g. file open elsewhere).
        tmp_path = self.filepath + ".tmp"
        try:
            self.wb.save(tmp_path)
            shutil.move(tmp_path, self.filepath)
        except PermissionError as e:
            raise PermissionError(
                f"Couldn't save — is the Excel file open in another program? ({e})"
            )
