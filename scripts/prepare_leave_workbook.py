"""Inspect the original leave template before Excel contacts a printer.

Create a disposable copy in Normal View without saved printer-driver associations.
Preserve all cells, drawings, fonts, controls, print areas and page dimensions.
"""
import json
from pathlib import Path
import posixpath
import re
import sys
import xml.etree.ElementTree as ET
from zipfile import ZipFile

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def prepare(source, target):
    with ZipFile(source) as src:
        workbook = ET.fromstring(src.read("xl/workbook.xml"))
        sheets = workbook.findall("m:sheets/m:sheet", NS)
        names = workbook.findall("m:definedNames/m:definedName", NS)
        rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(src.read("xl/_rels/workbook.xml.rels"))}
        if len(sheets) != 2:
            raise ValueError("Expected the original two-sheet leave workbook.")
        updates = {}
        for i, (sheet, area) in enumerate(zip(sheets, ("$A$1:$J$71", "$A$1:$K$62"))):
            actual = [n.text.rsplit("!", 1)[-1] for n in names
                      if n.get("name") == "_xlnm.Print_Area" and n.get("localSheetId") == str(i)]
            if actual != [area]:
                raise ValueError(f"Sheet {i+1}: saved print area {actual!r}; expected {area}.")
            rel = rels[sheet.get(R)]
            name = rel.lstrip("/") if rel.startswith("/") else posixpath.normpath(posixpath.join("xl", rel))
            data = src.read(name).decode("utf-8")
            tree = ET.fromstring(data)
            setup = tree.find("m:pageSetup", NS)
            if setup is None or setup.get("paperSize") != "14" or setup.get("orientation") != "portrait":
                raise ValueError(f"Sheet {i+1}: original file must specify portrait Folio (paperSize 14).")
            if i == 0 and setup.get("scale") != "81":
                raise ValueError(f"Front sheet saved scale is {setup.get('scale')!r}; expected 81%.")
            # Patch only start tags so namespace declarations, VML and extension
            # markup survive byte-for-byte. Do not use a workbook reserializer.
            data = re.sub(r"<sheetView\b[^>]*>", lambda m: re.sub(
                r'\bview="(?:pageBreakPreview|pageLayout)"', 'view="normal"', m[0]), data)
            data = re.sub(r"<pageSetup\b[^>]*>", lambda m: re.sub(
                r'\s+r:id="[^"]*"', "", m[0]), data)
            updates[name] = data.encode("utf-8")
            relname = posixpath.join(posixpath.dirname(name), "_rels", posixpath.basename(name)+".rels")
            if relname in src.namelist():
                relation = src.read(relname).decode("utf-8")
                relation = re.sub(r'<Relationship\b(?=[^>]*\bType="[^"]*/printerSettings")[^>]*/>', "", relation)
                updates[relname] = relation.encode("utf-8")
        with ZipFile(target, "w") as dst:
            for item in src.infolist():
                dst.writestr(item, updates.get(item.filename, src.read(item.filename)))
    print("Original settings verified: Folio, front 81%, both print areas.")
    print("Prepared temporary Normal View workbook without saved printer associations.")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Usage: python prepare_leave_workbook.py SOURCE TEMP_COPY")
    try:
        prepare(Path(sys.argv[1]), Path(sys.argv[2]))
    except (ValueError, KeyError, OSError) as exc:
        raise SystemExit(str(exc))
