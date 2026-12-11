"""CSV encoding for spreadsheet downloads and invariant machine files."""

import csv
import io
import unicodedata


def spreadsheet_cell(value):
    value = str(value) if value is not None else ""
    probe = value
    while probe and (probe[0].isspace() or unicodedata.category(probe[0]) in ("Cc", "Cf")):
        probe = probe[1:]
    if (value and unicodedata.category(value[0]) in ("Cc", "Cf")) or probe.startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def machine_cell(value):
    # CPYFRMIMPF receives exactly one physical record per CSV row. Identifiers
    # are validated separately; display text controls become spaces explicitly.
    if isinstance(value, bool):
        value = "1" if value else "0"
    value = str(value) if value is not None else ""
    return "".join(" " if unicodedata.category(char) == "Cc" else char for char in value)


def csv_bytes(columns, rows, *, spreadsheet=True, quote_all=True):
    # Each download keeps the quoting it has always had: exam exports quote
    # every cell, the results reports and the marks template only where needed.
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n", quoting=csv.QUOTE_ALL if quote_all else csv.QUOTE_MINIMAL)
    writer.writerow(columns)
    transform = spreadsheet_cell if spreadsheet else machine_cell
    for row in rows:
        writer.writerow([transform(value) for value in row])
    return ("\ufeff" if spreadsheet else "").encode("utf-8") + output.getvalue().encode("utf-8")
