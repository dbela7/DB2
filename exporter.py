from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

# PDF
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

# XLSX
from openpyxl import Workbook
from openpyxl.styles import PatternFill, Font, Alignment
from openpyxl.utils import get_column_letter


@dataclass(frozen=True)
class UserRow:
    user_id: int
    name: str


# --- Jelölések: MÓDOSÍTVA a kérésed szerint
MARKS = ["", "X", "SZ", "HO", "IT"]

MARK_LABELS = {
    "": "",
    "X": "Szabadság",
    "SZ": "Halaszthatatlan szabadság",
    "HO": "Home Office",
    "IT": "IT",
}

# Színek (nyomtatható, finom)
MARK_BG_HEX = {
    "": None,
    "X": "D1E7DD",   # zöldes
    "SZ": "F8D7DA",  # pirosas
    "HO": "CFF4FC",  # kékes
    "IT": "FFF3CD",  # sárgás
}
HOLIDAY_BG_HEX = "F2F2F2"


def _days_in_month(year: int, month: int) -> int:
    d = date(year, month, 28) + timedelta(days=4)
    last = d.replace(day=1) - timedelta(days=1)
    return int(last.day)


# ---------------------------
# Fonts (PDF unicode)
# ---------------------------

_FONT_READY = False
PDF_FONT_REGULAR = "DejaVuSans"
PDF_FONT_BOLD = "DejaVuSans-Bold"


def _candidate_font_paths() -> list[tuple[str, str]]:
    """
    Returns list of (regular, bold) font file candidates.
    Priority:
      1) Project assets/fonts/DejaVuSans*.ttf (if exists)
      2) Windows Fonts (Segoe UI / Arial Unicode-ish)
    """
    base = Path(__file__).resolve().parents[1]  # C:\DB\R
    assets_dir = base / "assets" / "fonts"
    candidates: list[tuple[str, str]] = []

    # 1) assets
    candidates.append((str(assets_dir / "DejaVuSans.ttf"), str(assets_dir / "DejaVuSans-Bold.ttf")))
    candidates.append((str(assets_dir / "DejaVuSans.ttf"), str(assets_dir / "DejaVuSans.ttf")))  # bold fallback

    # 2) Windows Fonts
    win = Path(r"C:\Windows\Fonts")
    candidates.append((str(win / "segoeui.ttf"), str(win / "segoeuib.ttf")))
    candidates.append((str(win / "arial.ttf"), str(win / "arialbd.ttf")))
    candidates.append((str(win / "calibri.ttf"), str(win / "calibrib.ttf")))

    return candidates


def ensure_pdf_fonts_registered() -> None:
    """
    Register a TrueType font pair that supports Hungarian ő/ű.
    Tries assets first, then Windows fonts.
    """
    global _FONT_READY, PDF_FONT_REGULAR, PDF_FONT_BOLD
    if _FONT_READY:
        return

    last_err: str = ""
    for reg_path, bold_path in _candidate_font_paths():
        try:
            if not Path(reg_path).exists():
                last_err = f"missing: {reg_path}"
                continue
            if not Path(bold_path).exists():
                # allow using regular as bold if bold missing
                bold_path = reg_path

            # Register under fixed names (overwrites not allowed, so pick unique names once)
            PDF_FONT_REGULAR = "AppFontRegular"
            PDF_FONT_BOLD = "AppFontBold"

            pdfmetrics.registerFont(TTFont(PDF_FONT_REGULAR, reg_path))
            pdfmetrics.registerFont(TTFont(PDF_FONT_BOLD, bold_path))
            _FONT_READY = True
            return
        except Exception as e:
            last_err = f"{reg_path} / {bold_path} -> {e}"

    raise RuntimeError(
        "Nem találok Unicode (ő/ű) kompatibilis TTF fontot PDF exporthoz.\n"
        "Próbáltam assets\\fonts és C:\\Windows\\Fonts helyeken.\n"
        f"Utolsó hiba: {last_err}"
    )


def _pdf_footer(canvas, doc, footer_text: str) -> None:
    canvas.saveState()
    canvas.setFont(PDF_FONT_REGULAR, 9)
    canvas.setFillColor(colors.grey)
    canvas.drawRightString(doc.pagesize[0] - 10 * mm, 7 * mm, footer_text)
    canvas.restoreState()


# ---------------------------
# XLSX Export
# ---------------------------

def export_leave_month_to_xlsx(
    out_path: str | Path,
    *,
    year: int,
    month: int,
    users: list[UserRow],
    day_types: dict[str, str],  # ymd -> WORKDAY/HOLIDAY
    marks: dict[tuple[int, str], str],  # (user_id, ymd) -> mark
    title: str = "Szabadság tervező",
) -> Path:
    out_path = Path(out_path)

    wb = Workbook()
    ws = wb.active
    ws.title = f"{year}-{month:02d}"

    days = _days_in_month(year, month)

    ws.cell(row=1, column=1, value="Név")
    for d in range(1, days + 1):
        ws.cell(row=1, column=1 + d, value=d)

    header_fill = PatternFill("solid", fgColor="DDDDDD")
    header_font = Font(bold=True)
    for c in range(1, 2 + days):
        cell = ws.cell(row=1, column=c)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for r, u in enumerate(users, start=2):
        ws.cell(row=r, column=1, value=u.name)
        ws.cell(row=r, column=1).font = Font(bold=True)

        for d in range(1, days + 1):
            ymd = date(year, month, d).strftime("%Y-%m-%d")
            mark = str(marks.get((u.user_id, ymd), "") or "")
            ws.cell(row=r, column=1 + d, value=mark)

            is_holiday = (day_types.get(ymd, "WORKDAY") == "HOLIDAY")
            base_hex = HOLIDAY_BG_HEX if is_holiday else None
            mark_hex = MARK_BG_HEX.get(mark)

            if base_hex:
                ws.cell(row=r, column=1 + d).fill = PatternFill("solid", fgColor=base_hex)
            if mark_hex:
                ws.cell(row=r, column=1 + d).fill = PatternFill("solid", fgColor=mark_hex)

            ws.cell(row=r, column=1 + d).alignment = Alignment(horizontal="center", vertical="center")

    ws.column_dimensions["A"].width = 22
    for d in range(1, days + 1):
        ws.column_dimensions[get_column_letter(1 + d)].width = 4

    ws2 = wb.create_sheet("Jelmagyarázat")
    ws2["A1"] = title
    ws2["A2"] = f"Havi export: {year}-{month:02d}"
    ws2["A4"] = "Jel"
    ws2["B4"] = "Jelentés"
    ws2["A4"].font = Font(bold=True)
    ws2["B4"].font = Font(bold=True)

    row = 5
    for m in ["X", "SZ", "HO", "IT"]:
        ws2.cell(row=row, column=1, value=m)
        ws2.cell(row=row, column=2, value=MARK_LABELS.get(m, m))
        hexv = MARK_BG_HEX.get(m)
        if hexv:
            ws2.cell(row=row, column=1).fill = PatternFill("solid", fgColor=hexv)
            ws2.cell(row=row, column=2).fill = PatternFill("solid", fgColor=hexv)
        row += 1

    wb.save(out_path)
    return out_path


def export_leave_year_to_xlsx(
    out_path: str | Path,
    *,
    year: int,
    users: list[UserRow],
    get_day_types_for_month,
    get_marks_for_month,
    title: str = "Szabadság tervező",
) -> Path:
    out_path = Path(out_path)
    wb = Workbook()
    wb.remove(wb.active)

    for month in range(1, 13):
        ws = wb.create_sheet(f"{month:02d}")
        days = _days_in_month(year, month)

        ws.cell(row=1, column=1, value="Név")
        for d in range(1, days + 1):
            ws.cell(row=1, column=1 + d, value=d)

        header_fill = PatternFill("solid", fgColor="DDDDDD")
        header_font = Font(bold=True)
        for c in range(1, 2 + days):
            cell = ws.cell(row=1, column=c)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")

        day_types = get_day_types_for_month(year, month)
        marks = get_marks_for_month(year, month)

        for r, u in enumerate(users, start=2):
            ws.cell(row=r, column=1, value=u.name)
            ws.cell(row=r, column=1).font = Font(bold=True)

            for d in range(1, days + 1):
                ymd = date(year, month, d).strftime("%Y-%m-%d")
                mark = str(marks.get((u.user_id, ymd), "") or "")
                ws.cell(row=r, column=1 + d, value=mark)

                is_holiday = (day_types.get(ymd, "WORKDAY") == "HOLIDAY")
                base_hex = HOLIDAY_BG_HEX if is_holiday else None
                mark_hex = MARK_BG_HEX.get(mark)

                if base_hex:
                    ws.cell(row=r, column=1 + d).fill = PatternFill("solid", fgColor=base_hex)
                if mark_hex:
                    ws.cell(row=r, column=1 + d).fill = PatternFill("solid", fgColor=mark_hex)

                ws.cell(row=r, column=1 + d).alignment = Alignment(horizontal="center", vertical="center")

        ws.column_dimensions["A"].width = 22
        for d in range(1, days + 1):
            ws.column_dimensions[get_column_letter(1 + d)].width = 4

    ws2 = wb.create_sheet("Jelmagyarázat")
    ws2["A1"] = title
    ws2["A2"] = f"Éves export: {year}"
    ws2["A4"] = "Jel"
    ws2["B4"] = "Jelentés"
    ws2["A4"].font = Font(bold=True)
    ws2["B4"].font = Font(bold=True)

    row = 5
    for m in ["X", "SZ", "HO", "IT"]:
        ws2.cell(row=row, column=1, value=m)
        ws2.cell(row=row, column=2, value=MARK_LABELS.get(m, m))
        hexv = MARK_BG_HEX.get(m)
        if hexv:
            ws2.cell(row=row, column=1).fill = PatternFill("solid", fgColor=hexv)
            ws2.cell(row=row, column=2).fill = PatternFill("solid", fgColor=hexv)
        row += 1

    wb.save(out_path)
    return out_path


# ---------------------------
# PDF Export
# ---------------------------

def export_leave_month_to_pdf(
    out_path: str | Path,
    *,
    year: int,
    month: int,
    users: list[UserRow],
    day_types: dict[str, str],
    marks: dict[tuple[int, str], str],
    title: str = "Szabadság tervező",
    generated_at: datetime | None = None,
) -> Path:
    ensure_pdf_fonts_registered()
    out_path = Path(out_path)
    generated_at = generated_at or datetime.now()
    footer_text = f"Mentés: {generated_at.strftime('%Y-%m-%d %H:%M')}"

    doc = SimpleDocTemplate(
        str(out_path),
        pagesize=landscape(A4),
        leftMargin=10 * mm,
        rightMargin=10 * mm,
        topMargin=10 * mm,
        bottomMargin=12 * mm,
    )

    styles = getSampleStyleSheet()
    styles["Title"].fontName = PDF_FONT_BOLD
    styles["Heading2"].fontName = PDF_FONT_BOLD
    styles["Heading3"].fontName = PDF_FONT_BOLD
    styles["Normal"].fontName = PDF_FONT_REGULAR

    story = []
    story.append(Paragraph(title, styles["Title"]))
    story.append(Paragraph(f"Havi export: {year}-{month:02d}", styles["Heading2"]))
    story.append(Spacer(1, 6 * mm))

    days = _days_in_month(year, month)
    data = [["Név"] + [str(d) for d in range(1, days + 1)]]

    for u in users:
        row = [u.name]
        for d in range(1, days + 1):
            ymd = date(year, month, d).strftime("%Y-%m-%d")
            row.append(str(marks.get((u.user_id, ymd), "") or ""))
        data.append(row)

    tbl = Table(data, repeatRows=1)
    ts = TableStyle()
    ts.add("FONTNAME", (0, 0), (-1, 0), PDF_FONT_BOLD)
    ts.add("FONTNAME", (0, 1), (-1, -1), PDF_FONT_REGULAR)
    ts.add("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey)
    ts.add("ALIGN", (1, 0), (-1, -1), "CENTER")
    ts.add("VALIGN", (0, 0), (-1, -1), "MIDDLE")
    ts.add("GRID", (0, 0), (-1, -1), 0.25, colors.grey)

    tbl._argW = [45 * mm] + [8 * mm] * days

    for r_idx, u in enumerate(users, start=1):
        for d in range(1, days + 1):
            ymd = date(year, month, d).strftime("%Y-%m-%d")
            is_holiday = (day_types.get(ymd, "WORKDAY") == "HOLIDAY")
            mark = str(marks.get((u.user_id, ymd), "") or "")
            c = 1 + (d - 1)
            rr = r_idx

            if is_holiday:
                ts.add("BACKGROUND", (c, rr), (c, rr), colors.whitesmoke)

            hexv = MARK_BG_HEX.get(mark)
            if hexv:
                ts.add("BACKGROUND", (c, rr), (c, rr), colors.HexColor(f"#{hexv}"))

            if mark:
                ts.add("FONTNAME", (c, rr), (c, rr), PDF_FONT_BOLD)

    tbl.setStyle(ts)
    story.append(tbl)
    story.append(Spacer(1, 6 * mm))

    story.append(Paragraph("Jelmagyarázat:", styles["Heading3"]))
    legend_lines = [f"{m} = {MARK_LABELS.get(m, m)}" for m in ["X", "SZ", "HO", "IT"]]
    story.append(Paragraph("<br/>".join(legend_lines), styles["Normal"]))

    doc.build(
        story,
        onFirstPage=lambda c, d: _pdf_footer(c, d, footer_text),
        onLaterPages=lambda c, d: _pdf_footer(c, d, footer_text),
    )
    return out_path


def export_leave_year_to_pdf(
    out_path: str | Path,
    *,
    year: int,
    users: list[UserRow],
    get_day_types_for_month,
    get_marks_for_month,
    title: str = "Szabadság tervező",
    generated_at: datetime | None = None,
) -> Path:
    ensure_pdf_fonts_registered()
    out_path = Path(out_path)
    generated_at = generated_at or datetime.now()
    footer_text = f"Mentés: {generated_at.strftime('%Y-%m-%d %H:%M')}"

    doc = SimpleDocTemplate(
        str(out_path),
        pagesize=landscape(A4),
        leftMargin=10 * mm,
        rightMargin=10 * mm,
        topMargin=10 * mm,
        bottomMargin=12 * mm,
    )

    styles = getSampleStyleSheet()
    styles["Title"].fontName = PDF_FONT_BOLD
    styles["Heading2"].fontName = PDF_FONT_BOLD
    styles["Heading3"].fontName = PDF_FONT_BOLD
    styles["Normal"].fontName = PDF_FONT_REGULAR

    story = []
    story.append(Paragraph(title, styles["Title"]))
    story.append(Paragraph(f"Éves export: {year}", styles["Heading2"]))
    story.append(Spacer(1, 6 * mm))

    for month in range(1, 13):
        story.append(Paragraph(f"Hónap: {year}-{month:02d}", styles["Heading2"]))
        story.append(Spacer(1, 4 * mm))

        day_types = get_day_types_for_month(year, month)
        marks = get_marks_for_month(year, month)
        days = _days_in_month(year, month)

        data = [["Név"] + [str(d) for d in range(1, days + 1)]]
        for u in users:
            row = [u.name]
            for d in range(1, days + 1):
                ymd = date(year, month, d).strftime("%Y-%m-%d")
                row.append(str(marks.get((u.user_id, ymd), "") or ""))
            data.append(row)

        tbl = Table(data, repeatRows=1)
        ts = TableStyle()
        ts.add("FONTNAME", (0, 0), (-1, 0), PDF_FONT_BOLD)
        ts.add("FONTNAME", (0, 1), (-1, -1), PDF_FONT_REGULAR)
        ts.add("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey)
        ts.add("ALIGN", (1, 0), (-1, -1), "CENTER")
        ts.add("VALIGN", (0, 0), (-1, -1), "MIDDLE")
        ts.add("GRID", (0, 0), (-1, -1), 0.25, colors.grey)

        tbl._argW = [45 * mm] + [8 * mm] * days

        for r_idx, u in enumerate(users, start=1):
            for d in range(1, days + 1):
                ymd = date(year, month, d).strftime("%Y-%m-%d")
                is_holiday = (day_types.get(ymd, "WORKDAY") == "HOLIDAY")
                mark = str(marks.get((u.user_id, ymd), "") or "")
                c = 1 + (d - 1)
                rr = r_idx

                if is_holiday:
                    ts.add("BACKGROUND", (c, rr), (c, rr), colors.whitesmoke)

                hexv = MARK_BG_HEX.get(mark)
                if hexv:
                    ts.add("BACKGROUND", (c, rr), (c, rr), colors.HexColor(f"#{hexv}"))

                if mark:
                    ts.add("FONTNAME", (c, rr), (c, rr), PDF_FONT_BOLD)

        tbl.setStyle(ts)
        story.append(tbl)
        story.append(Spacer(1, 6 * mm))

    story.append(Paragraph("Jelmagyarázat:", styles["Heading2"]))
    legend_lines = [f"{m} = {MARK_LABELS.get(m, m)}" for m in ["X", "SZ", "HO", "IT"]]
    story.append(Paragraph("<br/>".join(legend_lines), styles["Normal"]))

    doc.build(
        story,
        onFirstPage=lambda c, d: _pdf_footer(c, d, footer_text),
        onLaterPages=lambda c, d: _pdf_footer(c, d, footer_text),
    )
    return out_path
# =============================================================================
# ONCALL EXPORT (PDF/XLSX) - uses same font engine
# =============================================================================

TEAM_COLOR_HEX = {
    "green": "198754",
    "yellow": "FFC107",
    "red": "DC3545",
    "blue": "0D6EFD",
    "grey": "6C757D",
}

ONCALL_LABELS = {
    "": "",
    "START": "▶",
    "FULL": "■",
    "END": "◀",
}

ONCALL_LEGEND = [
    "▶ = Kezdő nap",
    "■ = Teljes nap",
    "◀ = Záró nap",
]


def export_oncall_month_to_xlsx(
    out_path: str | Path,
    *,
    year: int,
    month: int,
    version_name: str,
    users: list[UserRow],
    day_types: dict[str, str],
    marks: dict[tuple[int, str], str],
    team_color_by_user: dict[int, str] | None = None,
    title: str = "Készenlét tervező",
) -> Path:
    out_path = Path(out_path)
    team_color_by_user = team_color_by_user or {}

    wb = Workbook()
    ws = wb.active
    ws.title = f"{year}-{month:02d}"

    days = _days_in_month(year, month)

    ws.cell(row=1, column=1, value="Név")
    for d in range(1, days + 1):
        ws.cell(row=1, column=1 + d, value=d)

    header_fill = PatternFill("solid", fgColor="DDDDDD")
    header_font = Font(bold=True)
    for c in range(1, 2 + days):
        cell = ws.cell(row=1, column=c)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for r, u in enumerate(users, start=2):
        ws.cell(row=r, column=1, value=u.name)
        ws.cell(row=r, column=1).font = Font(bold=True)

        team = str(team_color_by_user.get(u.user_id, "grey"))
        team_hex = TEAM_COLOR_HEX.get(team, TEAM_COLOR_HEX["grey"])

        for d in range(1, days + 1):
            ymd = date(year, month, d).strftime("%Y-%m-%d")
            mt = str(marks.get((u.user_id, ymd), "") or "")
            val = ONCALL_LABELS.get(mt, "")

            c = 1 + d
            cell = ws.cell(row=r, column=c, value=val)
            cell.alignment = Alignment(horizontal="center", vertical="center")

            is_holiday = (day_types.get(ymd, "WORKDAY") == "HOLIDAY")
            if is_holiday:
                cell.fill = PatternFill("solid", fgColor=HOLIDAY_BG_HEX)

            if mt:
                # tint with team color
                cell.fill = PatternFill("solid", fgColor=team_hex)
                cell.font = Font(bold=True, color="FFFFFF")

    ws.column_dimensions["A"].width = 22
    for d in range(1, days + 1):
        ws.column_dimensions[get_column_letter(1 + d)].width = 4

    ws2 = wb.create_sheet("Jelmagyarázat")
    ws2["A1"] = title
    ws2["A2"] = f"Havi export: {year}-{month:02d}"
    ws2["A3"] = f"Verzió: {version_name}"
    ws2["A5"] = "Jelek:"
    for i, line in enumerate(ONCALL_LEGEND, start=6):
        ws2[f"A{i}"] = line

    wb.save(out_path)
    return out_path


def export_oncall_year_to_xlsx(
    out_path: str | Path,
    *,
    year: int,
    version_name: str,
    users: list[UserRow],
    get_day_types_for_month,
    get_marks_for_month,
    team_color_by_user: dict[int, str] | None = None,
    title: str = "Készenlét tervező",
) -> Path:
    out_path = Path(out_path)
    team_color_by_user = team_color_by_user or {}

    wb = Workbook()
    wb.remove(wb.active)

    for month in range(1, 13):
        ws = wb.create_sheet(f"{month:02d}")
        days = _days_in_month(year, month)

        ws.cell(row=1, column=1, value="Név")
        for d in range(1, days + 1):
            ws.cell(row=1, column=1 + d, value=d)

        header_fill = PatternFill("solid", fgColor="DDDDDD")
        header_font = Font(bold=True)
        for c in range(1, 2 + days):
            cell = ws.cell(row=1, column=c)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")

        day_types = get_day_types_for_month(year, month)
        marks = get_marks_for_month(year, month)

        for r, u in enumerate(users, start=2):
            ws.cell(row=r, column=1, value=u.name)
            ws.cell(row=r, column=1).font = Font(bold=True)

            team = str(team_color_by_user.get(u.user_id, "grey"))
            team_hex = TEAM_COLOR_HEX.get(team, TEAM_COLOR_HEX["grey"])

            for d in range(1, days + 1):
                ymd = date(year, month, d).strftime("%Y-%m-%d")
                mt = str(marks.get((u.user_id, ymd), "") or "")
                val = ONCALL_LABELS.get(mt, "")

                c = 1 + d
                cell = ws.cell(row=r, column=c, value=val)
                cell.alignment = Alignment(horizontal="center", vertical="center")

                is_holiday = (day_types.get(ymd, "WORKDAY") == "HOLIDAY")
                if is_holiday:
                    cell.fill = PatternFill("solid", fgColor=HOLIDAY_BG_HEX)

                if mt:
                    cell.fill = PatternFill("solid", fgColor=team_hex)
                    cell.font = Font(bold=True, color="FFFFFF")

        ws.column_dimensions["A"].width = 22
        for d in range(1, days + 1):
            ws.column_dimensions[get_column_letter(1 + d)].width = 4

    ws2 = wb.create_sheet("Jelmagyarázat")
    ws2["A1"] = title
    ws2["A2"] = f"Éves export: {year}"
    ws2["A3"] = f"Verzió: {version_name}"
    ws2["A5"] = "Jelek:"
    for i, line in enumerate(ONCALL_LEGEND, start=6):
        ws2[f"A{i}"] = line

    wb.save(out_path)
    return out_path


def export_oncall_month_to_pdf(
    out_path: str | Path,
    *,
    year: int,
    month: int,
    version_name: str,
    users: list[UserRow],
    day_types: dict[str, str],
    marks: dict[tuple[int, str], str],
    team_color_by_user: dict[int, str] | None = None,
    title: str = "Készenlét tervező",
    generated_at: datetime | None = None,
) -> Path:
    ensure_pdf_fonts_registered()
    out_path = Path(out_path)
    team_color_by_user = team_color_by_user or {}

    generated_at = generated_at or datetime.now()
    footer_text = f"Mentés: {generated_at.strftime('%Y-%m-%d %H:%M')} | Verzió: {version_name}"

    doc = SimpleDocTemplate(
        str(out_path),
        pagesize=landscape(A4),
        leftMargin=10 * mm,
        rightMargin=10 * mm,
        topMargin=10 * mm,
        bottomMargin=12 * mm,
    )

    styles = getSampleStyleSheet()
    styles["Title"].fontName = PDF_FONT_BOLD
    styles["Heading2"].fontName = PDF_FONT_BOLD
    styles["Normal"].fontName = PDF_FONT_REGULAR

    story = []
    story.append(Paragraph(title, styles["Title"]))
    story.append(Paragraph(f"Havi export: {year}-{month:02d}  |  Verzió: {version_name}", styles["Heading2"]))
    story.append(Spacer(1, 6 * mm))

    days = _days_in_month(year, month)
    data = [["Név"] + [str(d) for d in range(1, days + 1)]]

    for u in users:
        row = [u.name]
        for d in range(1, days + 1):
            ymd = date(year, month, d).strftime("%Y-%m-%d")
            mt = str(marks.get((u.user_id, ymd), "") or "")
            row.append(ONCALL_LABELS.get(mt, ""))
        data.append(row)

    tbl = Table(data, repeatRows=1)
    ts = TableStyle()
    ts.add("FONTNAME", (0, 0), (-1, 0), PDF_FONT_BOLD)
    ts.add("FONTNAME", (0, 1), (-1, -1), PDF_FONT_REGULAR)
    ts.add("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey)
    ts.add("ALIGN", (1, 0), (-1, -1), "CENTER")
    ts.add("VALIGN", (0, 0), (-1, -1), "MIDDLE")
    ts.add("GRID", (0, 0), (-1, -1), 0.25, colors.grey)
    tbl._argW = [45 * mm] + [8 * mm] * days

    for r_idx, u in enumerate(users, start=1):
        team = str(team_color_by_user.get(u.user_id, "grey"))
        team_hex = TEAM_COLOR_HEX.get(team, TEAM_COLOR_HEX["grey"])
        for d in range(1, days + 1):
            ymd = date(year, month, d).strftime("%Y-%m-%d")
            is_holiday = (day_types.get(ymd, "WORKDAY") == "HOLIDAY")
            mt = str(marks.get((u.user_id, ymd), "") or "")
            c = 1 + (d - 1)
            rr = r_idx

            if is_holiday:
                ts.add("BACKGROUND", (c, rr), (c, rr), colors.whitesmoke)

            if mt:
                ts.add("BACKGROUND", (c, rr), (c, rr), colors.HexColor(f"#{team_hex}"))
                ts.add("TEXTCOLOR", (c, rr), (c, rr), colors.white)
                ts.add("FONTNAME", (c, rr), (c, rr), PDF_FONT_BOLD)

    tbl.setStyle(ts)
    story.append(tbl)
    story.append(Spacer(1, 6 * mm))
    story.append(Paragraph("Jelmagyarázat: " + " | ".join(ONCALL_LEGEND), styles["Normal"]))

    doc.build(
        story,
        onFirstPage=lambda c, d: _pdf_footer(c, d, footer_text),
        onLaterPages=lambda c, d: _pdf_footer(c, d, footer_text),
    )
    return out_path


def export_oncall_year_to_pdf(
    out_path: str | Path,
    *,
    year: int,
    version_name: str,
    users: list[UserRow],
    get_day_types_for_month,
    get_marks_for_month,
    team_color_by_user: dict[int, str] | None = None,
    title: str = "Készenlét tervező",
    generated_at: datetime | None = None,
) -> Path:
    ensure_pdf_fonts_registered()
    out_path = Path(out_path)
    team_color_by_user = team_color_by_user or {}

    generated_at = generated_at or datetime.now()
    footer_text = f"Mentés: {generated_at.strftime('%Y-%m-%d %H:%M')} | Verzió: {version_name}"

    doc = SimpleDocTemplate(
        str(out_path),
        pagesize=landscape(A4),
        leftMargin=10 * mm,
        rightMargin=10 * mm,
        topMargin=10 * mm,
        bottomMargin=12 * mm,
    )

    styles = getSampleStyleSheet()
    styles["Title"].fontName = PDF_FONT_BOLD
    styles["Heading2"].fontName = PDF_FONT_BOLD
    styles["Normal"].fontName = PDF_FONT_REGULAR

    story = []
    story.append(Paragraph(title, styles["Title"]))
    story.append(Paragraph(f"Éves export: {year}  |  Verzió: {version_name}", styles["Heading2"]))
    story.append(Spacer(1, 6 * mm))

    for month in range(1, 13):
        story.append(Paragraph(f"Hónap: {year}-{month:02d}", styles["Heading2"]))
        story.append(Spacer(1, 4 * mm))

        day_types = get_day_types_for_month(year, month)
        marks = get_marks_for_month(year, month)
        days = _days_in_month(year, month)

        data = [["Név"] + [str(d) for d in range(1, days + 1)]]
        for u in users:
            row = [u.name]
            for d in range(1, days + 1):
                ymd = date(year, month, d).strftime("%Y-%m-%d")
                mt = str(marks.get((u.user_id, ymd), "") or "")
                row.append(ONCALL_LABELS.get(mt, ""))
            data.append(row)

        tbl = Table(data, repeatRows=1)
        ts = TableStyle()
        ts.add("FONTNAME", (0, 0), (-1, 0), PDF_FONT_BOLD)
        ts.add("FONTNAME", (0, 1), (-1, -1), PDF_FONT_REGULAR)
        ts.add("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey)
        ts.add("ALIGN", (1, 0), (-1, -1), "CENTER")
        ts.add("VALIGN", (0, 0), (-1, -1), "MIDDLE")
        ts.add("GRID", (0, 0), (-1, -1), 0.25, colors.grey)
        tbl._argW = [45 * mm] + [8 * mm] * days

        for r_idx, u in enumerate(users, start=1):
            team = str(team_color_by_user.get(u.user_id, "grey"))
            team_hex = TEAM_COLOR_HEX.get(team, TEAM_COLOR_HEX["grey"])
            for d in range(1, days + 1):
                ymd = date(year, month, d).strftime("%Y-%m-%d")
                is_holiday = (day_types.get(ymd, "WORKDAY") == "HOLIDAY")
                mt = str(marks.get((u.user_id, ymd), "") or "")
                c = 1 + (d - 1)
                rr = r_idx

                if is_holiday:
                    ts.add("BACKGROUND", (c, rr), (c, rr), colors.whitesmoke)

                if mt:
                    ts.add("BACKGROUND", (c, rr), (c, rr), colors.HexColor(f"#{team_hex}"))
                    ts.add("TEXTCOLOR", (c, rr), (c, rr), colors.white)
                    ts.add("FONTNAME", (c, rr), (c, rr), PDF_FONT_BOLD)

        tbl.setStyle(ts)
        story.append(tbl)
        story.append(Spacer(1, 6 * mm))

    story.append(Paragraph("Jelmagyarázat: " + " | ".join(ONCALL_LEGEND), styles["Normal"]))

    doc.build(
        story,
        onFirstPage=lambda c, d: _pdf_footer(c, d, footer_text),
        onLaterPages=lambda c, d: _pdf_footer(c, d, footer_text),
    )
    return out_path