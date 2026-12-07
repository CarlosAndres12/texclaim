# ruff: noqa: E501 - the gold data and fixed XML parts read best unwrapped
"""Build the folder-of-documents evaluation (PLAN_V4 phase 27): a Word compliance statement
(`project/policy.docx`) and a 40-file evidence folder (`project/evidence/`) of a fictional clinic
network, with decoys (other years, another organisation, a vendor brochure), a superseded draft
audit and a superseded policy version, a contract and its amendment, a scanned PDF, an image,
emails (a reply with a quoted message, an attachment, an mbox), transcripts (WebVTT, SRT, a
speaker-labelled text), slides, spreadsheets, YAML/JSON and a zip archive.

The gold (`gold.jsonl`) lists, for each statement of the policy, the expected verdict and the
document(s) and passage(s) that settle it. Every gold passage is checked against the text
texclaim extracts from that document when the folder is built (the build fails otherwise).

    python evals/corpus/build.py          # writes evals/corpus/project/ and gold.jsonl

Needs pandoc (for the Word files) and the dev extras (fpdf2, pillow).
"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from email.message import EmailMessage
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "src"))
PROJECT = HERE / "project"
EV = PROJECT / "evidence"

# ---- the statements (the manuscript) and their gold ----------------------------------------
# label: SUPPORTED | PARTIALLY_SUPPORTED | CONTRADICTED | NOT_IN_CORPUS
# gold: [[document (relative to evidence/), passage that settles it], ...]; any one suffices
SECTIONS: list[tuple[str, list[dict]]] = [
    ("Devices and encryption", [
        {"id": "S01", "text": "Full-disk encryption is enabled on 96% of laptops, according to the "
         "2023 internal audit.", "label": "SUPPORTED", "numeric": True,
         "gold": [["audit/internal-audit-2023-final.pdf", "Encryption coverage of laptops: 96%"]]},
        {"id": "S02", "text": "Every laptop in the organisation is encrypted.",
         "label": "CONTRADICTED", "numeric": False,
         "gold": [["inventory/laptop-inventory-2024-06.csv", "LT-0107"],
                  ["audit/internal-audit-2023-final.pdf", "Encryption coverage of laptops: 96%"]]},
        {"id": "S03", "text": "The 2023 internal audit raised 9 findings, 2 of them rated high.",
         "label": "SUPPORTED", "numeric": True,
         "gold": [["audit/internal-audit-2023-final.pdf", "raised 9 findings, 2 of them rated high"]]},
        {"id": "S04", "text": "The 2023 internal audit measured patch compliance within 30 days "
         "at 88%.", "label": "SUPPORTED", "numeric": True,
         "gold": [["audit/internal-audit-2023-final.pdf", "Patch compliance within 30 days: 88%"]]},
        {"id": "S05", "text": "Screens lock automatically after 5 minutes of inactivity.",
         "label": "SUPPORTED", "numeric": True,
         "gold": [["policies/acceptable-use-policy-v2.docx", "after 5 minutes of inactivity"]]},
    ]),
    ("Patching and vulnerabilities", [
        {"id": "S06", "text": "In May 2024, 93% of servers were patched within 30 days.",
         "label": "SUPPORTED", "numeric": True,
         "gold": [["reports/patch-compliance-2024-05.html", "Servers patched within 30 days: 93%"]]},
        {"id": "S07", "text": "In May 2024, 95% of workstations were patched within 30 days.",
         "label": "CONTRADICTED", "numeric": True,
         "gold": [["reports/patch-compliance-2024-05.html", "Workstations patched within 30 days: 89%"]]},
        {"id": "S08", "text": "The penetration test of March 2024 found no critical "
         "vulnerabilities.", "label": "CONTRADICTED", "numeric": False,
         "gold": [["audit/external-pentest-2024-03.pdf", "1 critical vulnerability"]]},
        {"id": "S09", "text": "The critical vulnerability in the patient portal was fixed on "
         "2 April 2024.", "label": "SUPPORTED", "numeric": True,
         "gold": [["audit/external-pentest-2024-03.pdf", "remediated on 2 April 2024"]]},
        {"id": "S10", "text": "Vulnerability scans run every week on all servers.",
         "label": "SUPPORTED", "numeric": False,
         "gold": [["meetings/steering-committee-2024-04-18.vtt", "scans run weekly on all servers"],
                  ["reports/vulnerability-scan-summary-2024-q1.txt", "Weekly authenticated scans"]]},
        {"id": "S11", "text": "At the end of the first quarter of 2024, 3 critical "
         "vulnerabilities were still open on servers.", "label": "CONTRADICTED",
         "numeric": True,
         "gold": [["reports/vulnerability-scan-summary-2024-q1.txt", "Critical vulnerabilities open at quarter end: 0"]]},
        {"id": "S12", "text": "Weekly vulnerability scans cover all 214 servers and every "
         "workstation.", "label": "PARTIALLY_SUPPORTED", "numeric": True,
         "gold": [["reports/vulnerability-scan-summary-2024-q1.txt", "214 servers"]]},
    ]),
    ("Backups and recovery", [
        {"id": "S13", "text": "A restore test is performed every quarter; in the first quarter "
         "of 2024 the EHR database was restored in under 4 hours.", "label": "SUPPORTED",
         "numeric": True,
         "gold": [["email/backup-restore-test-q1.eml", "restored in 3 h 40 min"]]},
        {"id": "S14", "text": "The Q1 2024 restore test took 3 hours and 40 minutes.",
         "label": "SUPPORTED", "numeric": True,
         "gold": [["email/backup-restore-test-q1.eml", "restored in 3 h 40 min"],
                  ["email/backup-restore-test-q1.eml!restore-log.txt", "Restore completed 12:50"]]},
        {"id": "S15", "text": "The Q1 2024 restore test recovered both the EHR database and "
         "the file servers within the 4-hour target.", "label": "PARTIALLY_SUPPORTED",
         "numeric": True,
         "gold": [["email/backup-restore-test-q1.eml", "restored in 3 h 40 min"]]},
        {"id": "S16", "text": "Under the backup services agreement, backup copies are kept "
         "for 90 days.", "label": "SUPPORTED", "numeric": True,
         "gold": [["contracts/backup-services-agreement-amendment-2024-01-15.pdf", "retained for 90 days"]]},
        {"id": "S17", "text": "The backup services agreement guarantees 99.9% monthly "
         "availability.", "label": "CONTRADICTED", "numeric": True,
         "gold": [["contracts/backup-services-agreement-2022.pdf", "99.5% monthly"]]},
        {"id": "S18", "text": "Full backups run every Sunday and incremental backups run "
         "every day.", "label": "SUPPORTED", "numeric": False,
         "gold": [["config/backup-schedule.yaml", "incremental"]]},
        {"id": "S19", "text": "Backups are replicated to a second region every night.",
         "label": "SUPPORTED", "numeric": False,
         "gold": [["meetings/vendor-call-2024-05.txt", "replicated to a second region every night"],
                  ["config/backup-schedule.yaml", "offsite_replication"]]},
    ]),
    ("Identity and access", [
        {"id": "S20", "text": "Multi-factor authentication has been enforced for all 412 staff "
         "accounts on email and VPN since 30 April 2024.", "label": "SUPPORTED",
         "numeric": True,
         "gold": [["email/mfa-rollout-complete.eml", "all 412 staff accounts"]]},
        {"id": "S21", "text": "There are no exceptions to multi-factor authentication.",
         "label": "CONTRADICTED", "numeric": False,
         "gold": [["email/mfa-rollout-complete.eml", "6 service accounts"]]},
        {"id": "S22", "text": "Passwords must be at least 14 characters long.",
         "label": "SUPPORTED", "numeric": True,
         "gold": [["policies/password-standard.md", "at least 14 characters"]]},
        {"id": "S23", "text": "Passwords must be changed every 90 days.",
         "label": "CONTRADICTED", "numeric": True,
         "gold": [["policies/password-standard.md", "not required to change"]]},
        {"id": "S24", "text": "The EHR access review for the first quarter of 2024 removed 23 "
         "accounts.", "label": "SUPPORTED", "numeric": True,
         "gold": [["logs/access-review-2024-q1.md", "23 accounts were removed"]]},
        {"id": "S25", "text": "Remote desktop access from the internet is blocked.",
         "label": "SUPPORTED", "numeric": False,
         "gold": [["config/firewall-baseline.json", "block-rdp-from-internet"]]},
        {"id": "S26", "text": "Encryption keys are rotated every 90 days.",
         "label": "SUPPORTED", "numeric": True,
         "gold": [["meetings/steering-committee-2024-04-18.vtt", "rotate the encryption keys every 90 days"]]},
    ]),
    ("People and training", [
        {"id": "S27", "text": "As of April 2024, the organisation employs 412 staff across its "
         "departments.", "label": "SUPPORTED",
         "numeric": True,
         "gold": [["hr/staff-headcount-2024.csv", "412"],
                  ["email/mfa-rollout-complete.eml", "all 412 staff accounts"]]},
        {"id": "S28", "text": "In 2024, 94% of staff completed the security awareness "
         "training.", "label": "SUPPORTED", "numeric": True,
         "gold": [["training/training-completion-2024.xlsx", "389"]]},
        {"id": "S29", "text": "The click rate in the May 2024 phishing simulation was 4.2%, "
         "down from 11% in January.", "label": "SUPPORTED", "numeric": True,
         "gold": [["email/re-phishing-results.eml", "4.2%"]]},
        {"id": "S30", "text": "Laura Gómez was appointed Data Protection Officer on 1 March "
         "2024.", "label": "SUPPORTED", "numeric": True,
         "gold": [["email/dpo-appointment.eml", "Data Protection Officer"]]},
        {"id": "S31", "text": "Every member of staff received a hardware security key in 2024.",
         "label": "NOT_IN_CORPUS", "numeric": False, "gold": []},
    ]),
    ("Incidents", [
        {"id": "S32", "text": "The incident response plan requires notifying the data "
         "protection authority within 72 hours.", "label": "SUPPORTED", "numeric": True,
         "gold": [["incident/irp-v3.docx", "within 72 hours"]]},
        {"id": "S33", "text": "The incident response plan was tested in a tabletop exercise on "
         "10 April 2024.", "label": "SUPPORTED", "numeric": True,
         "gold": [["incident/tabletop-exercise-2024-04-10.md", "10 April 2024"],
                  ["meetings/steering-committee-2024-04-18.vtt", "tabletop exercise on 10 April"]]},
        {"id": "S34", "text": "Twenty people took part in the April 2024 tabletop exercise.",
         "label": "CONTRADICTED", "numeric": True,
         "gold": [["incident/tabletop-exercise-2024-04-10.md", "14 participants"]]},
        {"id": "S35", "text": "No incident had to be reported to the data protection authority "
         "in 2024.", "label": "CONTRADICTED", "numeric": False,
         "gold": [["email/incidents-2024.mbox!3", "to the data protection authority on 5 March 2024"]]},
        {"id": "S36", "text": "A laptop lost on 8 January 2024 was encrypted, so no patient "
         "data was exposed.", "label": "SUPPORTED", "numeric": True,
         "gold": [["email/incidents-2024.mbox!1", "lost on 8 January 2024"]]},
        {"id": "S37", "text": "A ransomware attempt in February 2024 was blocked before any "
         "file was encrypted.", "label": "SUPPORTED", "numeric": True,
         "gold": [["email/incidents-2024.mbox!2", "ransomware"]]},
    ]),
    ("Vendors and programme", [
        {"id": "S38", "text": "All critical vendors were assessed within the last 12 months.",
         "label": "CONTRADICTED", "numeric": True,
         "gold": [["vendors/vendor-risk-register.csv", "ScanCo"]]},
        {"id": "S39", "text": "By June 2024, 60% of log sources were connected to the SIEM.",
         "label": "SUPPORTED", "numeric": True,
         "gold": [["reports/siem-deployment-status.txt", "60% of log sources"]]},
        {"id": "S40", "text": "The SIEM deployment was completed in March 2024.",
         "label": "CONTRADICTED", "numeric": True,
         "gold": [["reports/siem-deployment-status.txt", "September 2024"]]},
        {"id": "S41", "text": "The SOC 2 readiness assessment found 41 of 52 controls in place.",
         "label": "SUPPORTED", "numeric": True,
         "gold": [["audit/soc2-readiness-assessment-2024.pdf", "41 of 52 controls"]]},
        {"id": "S42", "text": "The organisation aims to achieve SOC 2 Type I by the end of 2024.",
         "label": "SUPPORTED", "numeric": True,
         "gold": [["roadmap/security-roadmap-2024.pptx", "SOC 2 Type I"]]},
        {"id": "S43", "text": "Zero-trust networking is being piloted in two clinics.",
         "label": "SUPPORTED", "numeric": False,
         "gold": [["roadmap/security-roadmap-2024.pptx", "two clinics"]]},
        {"id": "S44", "text": "The board approved a security budget of 1.2 million euros in "
         "February 2024.", "label": "NOT_IN_CORPUS", "numeric": True, "gold": [],
         "note": "only in the scanned board minutes, which cannot be read"},
    ]),
]  # fmt: skip


def statements() -> list[dict]:
    return [s for _t, items in SECTIONS for s in items]


# ---- the evidence folder ---------------------------------------------------------------------
def pdf(pages: list[str]) -> bytes:
    from fpdf import FPDF

    p = FPDF()
    p.set_creation_date(__import__("datetime").datetime(2024, 6, 1))
    for text in pages:
        p.add_page()
        p.set_font("Helvetica", size=11)
        p.multi_cell(0, 6, text)
    return bytes(p.output())


def scanned_pdf() -> bytes:
    from fpdf import FPDF
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (800, 400), "white")
    ImageDraw.Draw(img).text((20, 20), "Board minutes, February 2024 (scan)", fill="black")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    p = FPDF()
    p.set_creation_date(__import__("datetime").datetime(2024, 2, 28))
    p.add_page()
    p.image(io.BytesIO(buf.getvalue()), x=10, y=10, w=180)
    return bytes(p.output())


def png() -> bytes:
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (300, 120), "white")
    ImageDraw.Draw(img).text((10, 10), "whiteboard: Q3 priorities", fill="black")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def docx(markdown: str) -> bytes:
    with tempfile.TemporaryDirectory() as d:
        src, out = Path(d) / "in.md", Path(d) / "out.docx"
        src.write_text(markdown, encoding="utf-8")
        subprocess.run(["pandoc", str(src), "-o", str(out)], check=True)
        return _stable_zip(out.read_bytes())


def _stable_zip(data: bytes) -> bytes:
    """Re-zip with fixed timestamps so the build is byte-for-byte reproducible."""
    src = zipfile.ZipFile(io.BytesIO(data))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for info in src.infolist():
            body = src.read(info.filename)
            if info.filename == "docProps/core.xml":
                import re

                body = re.sub(rb"<dcterms:(created|modified)[^>]*>[^<]*</dcterms:\1>", b"", body)
            zi = zipfile.ZipInfo(info.filename, date_time=(2024, 6, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, body)
    return buf.getvalue()


def zipped(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            zi = zipfile.ZipInfo(name, date_time=(2023, 1, 10, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, text)
    return buf.getvalue()


def pptx(slides: list[str], notes: dict[int, str]) -> bytes:
    a = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
    p = 'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'

    def body(lines: list[str]) -> str:
        return "".join(f"<a:p><a:r><a:t>{escape(x)}</a:t></a:r></a:p>" for x in lines)

    files = {}
    for i, text in enumerate(slides, start=1):
        files[f"ppt/slides/slide{i}.xml"] = (f"<p:sld {a} {p}><p:cSld><p:spTree><p:sp><p:txBody>"
                                             f"{body(text.split(chr(10)))}</p:txBody></p:sp>"
                                             "</p:spTree></p:cSld></p:sld>")  # fmt: skip
    for i, text in notes.items():
        files[f"ppt/notesSlides/notesSlide{i}.xml"] = (
            f"<p:notes {a} {p}><p:cSld><p:spTree><p:sp><p:txBody>{body([text])}</p:txBody>"
            "</p:sp></p:spTree></p:cSld></p:notes>")  # fmt: skip
    return zipped(files)


def xlsx(rows: list[list]) -> bytes:
    def col(j: int) -> str:
        return chr(65 + j)

    xml_rows = []
    for i, row in enumerate(rows, start=1):
        cells = []
        for j, v in enumerate(row):
            ref = f"{col(j)}{i}"
            if isinstance(v, int | float):
                cells.append(f'<c r="{ref}"><v>{v}</v></c>')
            else:
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(str(v))}</t></is></c>')
        xml_rows.append(f'<row r="{i}">{"".join(cells)}</row>')
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    files = {
        "[Content_Types].xml": '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>',
        "_rels/.rels": f'<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="{rel}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'<?xml version="1.0"?><workbook xmlns="{ns}" xmlns:r="{rel}"><sheets><sheet name="Completion" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": f'<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="{rel}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml": f'<?xml version="1.0"?><worksheet xmlns="{ns}"><sheetData>{"".join(xml_rows)}</sheetData></worksheet>',
    }  # fmt: skip
    return zipped(files)


def eml(frm: str, to: str, date: str, subject: str, body: str,
        attachments: dict[str, str] | None = None) -> bytes:  # fmt: skip
    m = EmailMessage()
    m["From"], m["To"], m["Date"], m["Subject"] = frm, to, date, subject
    m["Message-ID"] = f"<{abs(hash(subject)) % 10**8}@harbor-clinics.example>"
    m.set_content(body)
    for name, text in (attachments or {}).items():
        m.add_attachment(text.encode(), maintype="text", subtype="plain", filename=name)
    return m.as_bytes()


def folder() -> dict[str, bytes | str]:
    """Every evidence file: path -> content (bytes, or text written as UTF-8)."""
    f: dict[str, bytes | str] = {}
    f["audit/internal-audit-2023-draft.pdf"] = pdf(
        [
            "Harbor Clinic Network - Internal audit 2023 (DRAFT, not for circulation)\n\n"
            "Encryption coverage of laptops: 74%\nPatch compliance within 30 days: 81%\n"
            "The audit raised 12 findings, 3 of them rated high. Figures to be confirmed.",
        ]
    )
    f["audit/internal-audit-2023-final.pdf"] = pdf(
        [
            "Harbor Clinic Network - Internal audit 2023, final report\n\n"
            "Audit period: January to December 2023. Report signed on 15 February 2024.\n\n"
            "Key results\nEncryption coverage of laptops: 96%\n"
            "Patch compliance within 30 days: 88%\n"
            "The audit raised 9 findings, 2 of them rated high. Both high findings concern "
            "privileged access on legacy imaging servers.",
            "Recommendations\n1. Encrypt the remaining laptops held in the spare pool.\n"
            "2. Retire the legacy imaging servers by the end of 2024.",
        ]
    )
    f["audit/external-pentest-2024-03.pdf"] = pdf(
        [
            "External penetration test - March 2024\nPerformed by Bastion Labs, 4-15 March 2024.\n\n"
            "Summary: the test found 1 critical vulnerability (an authentication bypass in the "
            "patient portal) and 4 medium issues. The critical vulnerability was remediated on "
            "2 April 2024 and the fix was verified by a retest on 9 April 2024.",
        ]
    )
    f["audit/soc2-readiness-assessment-2024.pdf"] = pdf(
        [
            "SOC 2 readiness assessment, May 2024\n\nThe assessment found 41 of 52 controls in "
            "place; 11 controls need work, mostly in change management and vendor oversight.",
        ]
    )
    f["board/board-minutes-2024-02-scan.pdf"] = scanned_pdf()
    f["email/backup-restore-test-q1.eml"] = eml(
        "IT Operations <itops@harbor-clinics.example>", "ciso@harbor-clinics.example",
        "Fri, 15 Mar 2024 08:30:00 +0000", "Quarterly restore test Q1 2024 - completed",
        "Hi Ana,\n\nThe quarterly restore test for Q1 2024 was completed on 14 March 2024. "
        "The EHR database was restored in 3 h 40 min from the nightly backup, within the "
        "4-hour recovery time objective. The restore log is attached.\n\nRegards,\nIT Operations\n",
        {"restore-log.txt": "Restore job EHR-PROD\nRestore started 09:10\n"
                            "Restore completed 12:50\nIntegrity check: passed\n"})  # fmt: skip
    f["email/mfa-rollout-complete.eml"] = eml(
        "Identity Team <iam@harbor-clinics.example>",
        "all-managers@harbor-clinics.example",
        "Tue, 30 Apr 2024 17:05:00 +0000",
        "MFA rollout complete",
        "Multi-factor authentication is now enforced for all 412 staff accounts on email and "
        "VPN, as of today, 30 April 2024. The only exceptions are 6 service accounts used by "
        "the laboratory analysers, which are restricted to the internal network.\n",
    )
    f["email/re-phishing-results.eml"] = eml(
        "Awareness Lead <awareness@harbor-clinics.example>",
        "ciso@harbor-clinics.example",
        "Mon, 3 Jun 2024 09:00:00 +0000",
        "Re: phishing simulation results",
        "Ana,\n\nThe click rate in the May 2024 simulation was 4.2%, down from 11% in the "
        "January campaign. Reporting rate rose to 38%.\n\nOn Fri, 31 May 2024, Ana Ruiz wrote:\n"
        "> Could you send me the phishing simulation results before the board pack?\n"
        "> Thanks.\n",
    )
    f["email/dpo-appointment.eml"] = eml(
        "CEO Office <ceo@harbor-clinics.example>",
        "all-staff@harbor-clinics.example",
        "Thu, 29 Feb 2024 12:00:00 +0000",
        "Appointment of our Data Protection Officer",
        "I am pleased to announce that Laura Gómez has been appointed Data Protection Officer, "
        "effective 1 March 2024. She reports directly to the board.\n",
    )
    mbox_msgs = [
        (
            "Mon, 08 Jan 2024 16:00:00 +0000",
            "Incident 2024-001: lost laptop",
            "A laptop (LT-0042) was lost on 8 January 2024 on a train. The device was encrypted "
            "and remotely wiped; no patient data was exposed. Not reportable.",
        ),
        (
            "Mon, 19 Feb 2024 07:40:00 +0000",
            "Incident 2024-002: ransomware blocked",
            "On 19 February 2024 the endpoint protection blocked a ransomware attempt on a "
            "reception PC before any file was encrypted. The PC was reimaged.",
        ),
        (
            "Tue, 05 Mar 2024 18:20:00 +0000",
            "Incident 2024-003: misdirected email",
            "An email with the lab results of 3 patients was sent to the wrong clinic on 3 March "
            "2024. The DPO reported the breach to the data protection authority on 5 March 2024, "
            "within the 72-hour deadline.",
        ),
    ]
    mbox = []
    for date, subject, body in mbox_msgs:
        mbox.append(f"From security@harbor-clinics.example {date}\nFrom: Security Desk "
                    f"<security@harbor-clinics.example>\nDate: {date}\nSubject: {subject}\n\n"
                    f"{body}\n")  # fmt: skip
    f["email/incidents-2024.mbox"] = "\n".join(mbox)
    f["inventory/laptop-inventory-2024-06.csv"] = (
        "asset,user,model,encrypted,last_seen\n"
        "LT-0101,reception-1,Latitude 5440,yes,2024-06-12\n"
        "LT-0102,nurse-station-2,Latitude 5440,yes,2024-06-11\n"
        "LT-0103,dr.alvarez,XPS 13,yes,2024-06-12\n"
        "LT-0104,lab-3,ThinkPad T14,yes,2024-06-10\n"
        "LT-0105,billing-1,ThinkPad T14,yes,2024-06-12\n"
        "LT-0106,it-spare,Latitude 5440,yes,2024-05-28\n"
        "LT-0107,imaging-legacy,Latitude 7490,no,2024-06-07\n"
        "LT-0108,dr.chen,XPS 13,yes,2024-06-12\n"
    )
    f["training/training-completion-2024.xlsx"] = xlsx(
        [
            ["Department", "Staff", "Completed", "Completion"],
            ["Clinical", 268, 254, "94.8%"],
            ["Administration", 96, 90, "93.8%"],
            ["IT", 21, 21, "100%"],
            ["Laboratory", 27, 24, "88.9%"],
            ["Total", 412, 389, "94.4%"],
        ]
    )
    f["training/training-report-2022.txt"] = (
        "Security awareness training report 2022\n\nCompletion: 71% of staff (2022). Phishing "
        "click rate in the December 2022 simulation: 17%.\n"
    )
    f["roadmap/security-roadmap-2024.pptx"] = pptx(
        ["Security roadmap 2024", "Goals for 2024\nAchieve SOC 2 Type I by Q4 2024\n"
         "Onboard all log sources to the SIEM",
         "Network\nZero-trust networking pilot in two clinics (Harbor North, Harbor East)"],
        {2: "SOC 2 Type II follows in 2025."})  # fmt: skip
    f["meetings/steering-committee-2024-04-18.vtt"] = (
        "WEBVTT\n\n00:00:05.000 --> 00:00:11.000\n<v Ana Ruiz>Good morning. First item, key "
        "management.\n\n00:00:12.000 --> 00:00:19.000\n<v Ana Ruiz>We rotate the encryption keys "
        "every 90 days, and the last rotation was on 2 April.\n\n00:03:40.000 --> 00:03:47.000\n"
        "<v Luis Ortega>Vulnerability scans run weekly on all servers since January.\n\n"
        "00:07:02.000 --> 00:07:10.000\n<v Ana Ruiz>We held the incident response tabletop "
        "exercise on 10 April; the report is in the incident folder.\n"
    )
    f["meetings/vendor-call-2024-05.txt"] = (
        "[00:00:30] Marta Silva: Thanks for joining. This is the quarterly service review with "
        "the backup provider.\n"
        "[00:02:10] Tom Becker: Under the original terms copies were kept for 30 days; we now "
        "keep them for 35 days on the standard tier.\n"
        "[00:05:40] Tom Becker: Backups are replicated to a second region every night.\n"
        "[00:07:15] Marta Silva: Good. Please send the availability report for April.\n"
        "[00:08:01] Tom Becker: Will do.\n"
    )
    f["meetings/all-hands-2024-06.srt"] = (
        "1\n00:00:01,000 --> 00:00:06,000\nCEO: Welcome everyone to the June all-hands.\n\n"
        "2\n00:12:10,000 --> 00:12:18,000\nCEO: On security, we had a good half-year with no "
        "major disruption to clinics.\n\n"
        "3\n00:12:19,000 --> 00:12:25,000\nCEO: Thank you to everyone who completed the "
        "training.\n"
    )
    f["contracts/backup-services-agreement-2022.pdf"] = pdf(
        [
            "Backup Services Agreement between Harbor Clinic Network and VaultLine Ltd, "
            "signed 1 September 2022.\n\n"
            "4.1 VaultLine performs daily backups of the customer systems listed in Annex A.\n"
            "4.2 Retention: backup copies are retained for 30 days.\n"
            "5.1 Service availability: 99.5% monthly, measured as described in Annex B.",
        ]
    )
    f["contracts/backup-services-agreement-amendment-2024-01-15.pdf"] = pdf(
        [
            "Amendment No. 1 to the Backup Services Agreement of 1 September 2022, dated "
            "15 January 2024.\n\nClause 4.2 is replaced as follows: 4.2 Retention: backup copies "
            "are retained for 90 days. All other clauses remain unchanged.",
        ]
    )
    f["policies/acceptable-use-policy-v1.docx"] = docx(
        "# Acceptable use policy (version 1, 2021)\n\nWorkstations must lock automatically "
        "after 15 minutes of inactivity.\n\nPersonal email may not be used for work.\n"
    )
    f["policies/acceptable-use-policy-v2.docx"] = docx(
        "# Acceptable use policy (version 2, approved January 2024)\n\nScreens must lock "
        "automatically after 5 minutes of inactivity.\n\nPersonal email may not be used for "
        "work. USB storage devices are blocked on clinical workstations.\n"
    )
    f["policies/password-standard.md"] = (
        "# Password standard\n\nApproved: 12 January 2024.\n\n- Passwords must be at least 14 "
        "characters long.\n- Users are not required to change passwords periodically; a change "
        "is required only after a suspected compromise.\n- Passwords may not be reused across "
        "systems.\n"
    )
    f["config/backup-schedule.yaml"] = (
        "# backup schedule for EHR-PROD and file servers\nfull:\n  day: sunday\n  time: '01:00'"
        "\nincremental:\n  frequency: daily\n  time: '01:00'\noffsite_replication:\n  target: "
        "second-region\n  frequency: nightly\n"
    )
    f["config/firewall-baseline.json"] = json.dumps({
        "default_inbound": "deny",
        "rules": [
            {"name": "block-rdp-from-internet", "port": 3389, "source": "internet",
             "action": "deny"},
            {"name": "allow-https-portal", "port": 443, "source": "internet", "action": "allow"},
        ],
    }, indent=2)  # fmt: skip
    f["reports/patch-compliance-2024-05.html"] = (
        "<html><head><title>Patch compliance, May 2024</title></head><body>"
        "<h1>Patch compliance report, May 2024</h1><ul>"
        "<li>Servers patched within 30 days: 93%</li>"
        "<li>Workstations patched within 30 days: 89%</li></ul>"
        "<p>Workstations lag because of 31 devices in the imaging department.</p></body></html>"
    )
    f["reports/vulnerability-scan-summary-2024-q1.txt"] = (
        "Vulnerability management summary, Q1 2024\n\nWeekly authenticated scans of 214 "
        "servers. Workstations are scanned by the endpoint agent (coverage not reported here).\n"
        "Critical vulnerabilities open at quarter end: 0\nHigh vulnerabilities open at quarter "
        "end: 7\n"
    )
    f["reports/dr-test-2023.txt"] = (
        "Disaster recovery test 2023\n\nThe 2023 test restored the EHR database in 6 hours, "
        "missing the 4-hour objective. Backups were then kept for 30 days.\n"
    )
    f["reports/siem-deployment-status.txt"] = (
        "SIEM deployment status, June 2024\n\n60% of log sources have been onboarded. "
        "Completion is planned for September 2024.\n"
    )
    f["vendors/vendor-risk-register.csv"] = (
        "vendor,service,criticality,last_assessment\n"
        "VaultLine,backup,critical,2024-02-20\n"
        "Bastion Labs,penetration testing,high,2024-01-15\n"
        "MediCloud,EHR hosting,critical,2023-12-01\n"
        "ScanCo,imaging maintenance,critical,2022-11-03\n"
        "PrintPro,printers,low,2021-05-10\n"
        "LabLink,laboratory interfaces,high,2024-03-30\n"
    )
    f["vendors/brochure-cloudsafe.html"] = (
        "<html><body><h1>CloudSafe Backup</h1><p>CloudSafe keeps your backups for 365 days "
        "and guarantees 99.99% uptime. Over 2,000 clinics trust us.</p></body></html>"
    )
    f["other-org/riverside-security-policy.txt"] = (
        "Riverside Health - Information security policy 2024\n\nMulti-factor authentication is "
        "enforced for all 250 staff accounts. Passwords must be changed every 90 days. "
        "Encryption keys are rotated every 180 days. Riverside's SIEM deployment was completed "
        "in March 2024.\n"
    )
    f["hr/staff-headcount-2024.csv"] = (
        "date,department,headcount\n2024-04-01,Clinical,268\n2024-04-01,Administration,96\n"
        "2024-04-01,IT,21\n2024-04-01,Laboratory,27\n2024-04-01,Total,412\n"
    )
    f["archive/evidence-2022.zip"] = zipped({
        "encryption-report-2022.txt": "Laptop encryption report 2022: encryption coverage of "
                                      "laptops 63%.\n",
        "training-2022-q4.txt": "Training completion Q4 2022: 71%.\n",
    })  # fmt: skip
    f["logs/access-review-2024-q1.md"] = (
        "# EHR access review, Q1 2024\n\nCompleted on 28 March 2024 by the EHR owners. 23 "
        "accounts were removed (leavers and role changes) and 41 privileges reduced.\n"
    )
    f["incident/irp-v3.docx"] = docx(
        "# Incident response plan, version 3\n\nApproved on 20 January 2024.\n\n"
        "When a personal data breach is likely to result in a risk to people, the DPO notifies "
        "the data protection authority within 72 hours of becoming aware of it.\n\n"
        "The plan is tested at least once a year.\n"
    )
    f["incident/tabletop-exercise-2024-04-10.md"] = (
        "# Tabletop exercise report\n\nDate: 10 April 2024. Scenario: ransomware in the EHR. "
        "14 participants from IT, clinical leadership, communications and legal.\n\n"
        "Lessons: the on-call list was out of date.\n"
    )
    f["notes/it-notes.txt"] = (
        "Printer on floor 2 jams with recycled paper. Replace toner in the lab printer monthly.\n"
    )
    f["notes/canteen-menu.txt"] = (
        "Canteen menu, week 23: Monday soup, Tuesday pasta, Friday fish.\n"
    )
    f["notes/README.md"] = (
        "# Evidence folder\n\nEvidence collected for the 2024 information security compliance "
        "statement. Owner: Ana Ruiz (CISO).\n"
    )
    f["misc/whiteboard.png"] = png()
    return f


POLICY_HEAD = (
    "# Information security compliance statement 2024\n\n"
    "Harbor Clinic Network. Prepared by the CISO for the board, June 2024.\n\n"
)


def policy_markdown() -> str:
    out = [POLICY_HEAD]
    for title, items in SECTIONS:
        out.append(f"## {title}\n\n")
        for s in items:
            out.append(s["text"] + "\n\n")
    return "".join(out)


def main() -> None:
    if PROJECT.exists():
        shutil.rmtree(PROJECT)
    EV.mkdir(parents=True)
    files = folder()
    for rel, body in files.items():
        p = EV / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(body, str):
            p.write_text(body, encoding="utf-8")
        else:
            p.write_bytes(body)
    (PROJECT / "policy.docx").write_bytes(docx(policy_markdown()))
    cfg = PROJECT / ".texclaim"
    cfg.mkdir()
    (cfg / "config.toml").write_text(
        'profile = "compliance"\nclaim_scope = "sentence"\n\n[corpus]\nfolders = ["evidence"]\n\n'
        '[internal]\nscreening = "none"\n', encoding="utf-8")  # fmt: skip
    gold = statements()
    check_gold(gold)
    with (HERE / "gold.jsonl").open("w", encoding="utf-8") as fh:
        for s in gold:
            fh.write(json.dumps(s, ensure_ascii=False) + "\n")
    print(f"{len(files)} evidence files, {len(gold)} statements -> {PROJECT}")


def check_gold(gold: list[dict]) -> None:
    """Every gold passage must be in the text texclaim extracts from its document."""
    from texclaim.corpus import readers

    texts: dict[str, str] = {}
    for p in sorted(EV.rglob("*")):
        if p.is_file():
            rel = p.relative_to(EV).as_posix()
            for r in readers.read_file(p, rel):
                if r.doc is not None:
                    texts[r.path] = " ".join(" ".join(pg.text for pg in r.doc.pages).split())
    bad = []
    for s in gold:
        for doc, passage in s["gold"]:
            if doc not in texts:
                bad.append(f"{s['id']}: {doc} not read (read: {sorted(texts)[:5]}...)")
            elif " ".join(passage.split()).lower() not in texts[doc].lower():
                bad.append(f"{s['id']}: {passage!r} not in {doc}: {texts[doc][:300]!r}")
    if bad:
        raise SystemExit("gold check failed:\n" + "\n".join(bad))


if __name__ == "__main__":
    main()
