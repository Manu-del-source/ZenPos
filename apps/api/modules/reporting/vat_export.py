"""Small, dependency-free single-sheet export for offline installations."""

import csv
import re
from decimal import Decimal
from io import BytesIO
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from django.http import HttpResponse

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
NS = "http://schemas.openxmlformats.org/"
REL = NS + "officeDocument/2006/relationships"


def link(kind, path):
    return (
        f'<Relationships xmlns="{NS}package/2006/relationships">'
        f'<Relationship Id="rId1" Type="{REL}/{kind}" Target="{path}"/></Relationships>'
    )


def cell(value):
    if isinstance(value, Decimal):
        return f"<c><v>{value}</v></c>"
    text = escape(re.sub(r"[\x00-\x1f]", " ", str(value or "")))
    return f'<c t="inlineStr"><is><t>{text}</t></is></c>'


def workbook(table):
    buf = BytesIO()
    main = NS + "spreadsheetml/2006/main"
    with ZipFile(buf, "w", ZIP_DEFLATED) as book:
        book.writestr(
            "[Content_Types].xml",
            f'<Types xmlns="{NS}package/2006/content-types">'
            '<Default Extension="rels" '
            'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            f'<Override PartName="/xl/workbook.xml" ContentType="{XLSX}.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>',
        )
        book.writestr("_rels/.rels", link("officeDocument", "xl/workbook.xml"))
        book.writestr("xl/_rels/workbook.xml.rels", link("worksheet", "worksheets/sheet1.xml"))
        book.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{main}" xmlns:r="{REL}">'
            '<sheets><sheet name="VAT" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        data = "".join("<row>" + "".join(map(cell, row)) + "</row>" for row in table)
        book.writestr(
            "xl/worksheets/sheet1.xml",
            f'<worksheet xmlns="{main}">'
            '<cols><col min="1" max="12" width="21" customWidth="1"/></cols>'
            f"<sheetData>{data}</sheetData></worksheet>",
        )
    return buf.getvalue()


def safe(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def download(rows, kind, start, end, currency):
    table = [
        [
            "From",
            "Through",
            "Currency",
            "Branch",
            "Category",
            "Band",
            "Rate %",
            "Net sales before returns",
            "VAT collected",
            "Net returns",
            "VAT refunded",
            "Net VAT",
        ]
    ]
    for row in rows:
        table.append([start, end, currency, *row.values()])
    if kind == "csv":
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response.write("\ufeff")
        csv.writer(response).writerows([safe(v) for v in row] for row in table)
    else:
        response = HttpResponse(workbook(table), content_type=XLSX)
    response["Cache-Control"] = "no-store"
    response["Content-Disposition"] = f'attachment; filename="VAT-{start}-{end}.{kind}"'
    return response
