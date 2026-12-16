import json
import os
import re
from pathlib import Path
import pdfplumber

PDF_DIR = Path("pdf")
OUT_DIR = Path("sorular")

CID_MAP = {
    "(cid:415)": "ti",
    "(cid:424)": "tı",
    "(cid:427)": "tti",
    "(cid:311)": "fı",
    "ﬁ": "fi",
    "ﬂ": "fl",
    "ﬀ": "ff",
    "ﬃ": "ffi",
    "ﬄ": "ffl",
    "Ʃ": "tt",
}

LETTER_TO_IDX = {"A": 0, "B": 1, "C": 2, "D": 3, "E": 4}


def to_ascii_upper(text: str) -> str:
    return (
        text.upper()
        .replace("İ", "I")
        .replace("Ğ", "G")
        .replace("Ü", "U")
        .replace("Ş", "S")
        .replace("Ö", "O")
        .replace("Ç", "C")
    )


def clean_text(text: str) -> str:
    for k, v in CID_MAP.items():
        text = text.replace(k, v)
    return re.sub(r"\(cid:\d+\)", "", text)


def parse_meta_from_filename(filename: str) -> dict:
    stem = Path(filename).stem
    ascii_up = to_ascii_upper(stem)

    code_match = re.search(r"([A-Z]{2,5}\d{3,4})", ascii_up)
    course_code = code_match.group(1) if code_match else "GENEL"

    year = "2024-2025"
    full_y = re.search(r"(20\d{2})\s*[-./_]\s*(20\d{2})", ascii_up)
    short_y = re.search(r"(?:^|[^0-9])(1\d|2\d)\s*[-./_]\s*(1\d|2\d)(?:[^0-9]|$)", ascii_up)
    single_y = re.search(r"(20\d{2})", ascii_up)
    if full_y:
        year = f"{full_y.group(1)}-{full_y.group(2)}"
    elif short_y:
        year = f"20{short_y.group(1)}-20{short_y.group(2)}"
    elif single_y:
        y1 = int(single_y.group(1))
        year = f"{y1}-{y1 + 1}"

    if "YAZ" in ascii_up:
        exam_type = "Yaz Okulu"
    elif "BUT" in ascii_up:
        exam_type = "Bütünleme"
    elif re.search(r"UC[\s_.-]*DERS|3[\s_.-]*DERS", ascii_up):
        exam_type = "Üç Ders Sınavı"
    elif re.search(r"TEK[\s_.-]*DERS", ascii_up):
        exam_type = "Tek Ders Sınavı"
    elif "FINAL" in ascii_up or "DONEM" in ascii_up:
        exam_type = "Final (Dönem Sonu)"
    else:
        exam_type = "Ara Sınav (Vize)"

    return {"courseCode": course_code, "year": year, "examType": exam_type}


def is_unit_pdf(pdf_path: Path) -> bool:
    ascii_path = to_ascii_upper(str(pdf_path))
    return any(k in ascii_path for k in ("UNITE", "UNIT", "OZET", "SUMMARY", "KITAP", "DERSNOTU"))


def extract_unit_no(pdf_path: Path, full_text: str) -> int:
    ascii_name = to_ascii_upper(pdf_path.stem)
    m_file = re.search(r"(?:UNITE|UNIT|OZET)[._\-\s]*(\d{1,2})", ascii_name)
    if m_file:
        return int(m_file.group(1))

    ascii_txt = to_ascii_upper(full_text[:1500])
    m_txt = re.search(r"(?:(\d{1,2})\.\s*UNITE|UNITE\s*(\d{1,2}))", ascii_txt)
    if m_txt:
        return int(m_txt.group(1) or m_txt.group(2))

    return 1


def extract_unit_from_pdf(pdf_path: Path, meta: dict) -> dict | None:
    page_texts = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            txt = clean_text(page.extract_text() or "")
            if txt.strip():
                page_texts.append(txt)

    if not page_texts:
        return None

    raw_full = "\n".join(page_texts)
    unit_no = extract_unit_no(pdf_path, raw_full)

    cleaned_pages = []
    first_heading = ""
    for p_txt in page_texts:
        lines = []
        for line in p_txt.splitlines():
            s = line.strip()
            if not s:
                continue
            if re.fullmatch(r"\d{1,3}", s):
                continue
            if "Atatürk Üniversitesi Açıköğretim Fakültesi" in s:
                continue
            lines.append(s)
            if not first_heading and len(s) >= 4 and not s.isdigit():
                first_heading = s
        if lines:
            cleaned_pages.append("\n".join(lines))

    body = "\n\n".join(cleaned_pages).strip()
    if not body:
        return None

    title = first_heading if (first_heading and len(first_heading) <= 120) else f"{unit_no}. Ünite Özeti"
    period = "Vize Kapsamı" if unit_no <= 7 else "Final Kapsamı"

    return {
        "courseCode": meta["courseCode"],
        "unitNo": unit_no,
        "title": title,
        "period": period,
        "kaynak_dosya": pdf_path.name,
        "body": body,
    }


def extract_questions_from_pdf(pdf_path: Path) -> tuple[str, list]:
    ans_key_map = {}
    chunks = []
    course_title = ""

    with pdfplumber.open(pdf_path) as pdf:
        for page_idx, page in enumerate(pdf.pages):
            w, h = page.width, page.height
            full_txt = clean_text(page.extract_text() or "")

            if page_idx == 0:
                first_lines = [ln.strip() for ln in full_txt.splitlines() if ln.strip()]
                for ln in first_lines[:3]:
                    if not ln.startswith("DİKKAT") and not ln.startswith("Bu testte") and not ln.isdigit():
                        course_title = ln
                        break

            if "CEVAP ANAHTARI" in full_txt:
                ak_part = full_txt.split("CEVAP ANAHTARI", 1)[1]
                for m in re.finditer(r"(\d{1,2})\.\s*([A-E])", ak_part):
                    ans_key_map[int(m.group(1))] = m.group(2)

            max_y = h
            hits = page.search("CEVAP ANAHTARI")
            if hits:
                max_y = min(hit["top"] for hit in hits) - 2

            left = page.crop((0, 0, w / 2, max_y)).extract_text() or ""
            right = page.crop((w / 2, 0, w, max_y)).extract_text() or ""
            chunks.append(clean_text(left))
            chunks.append(clean_text(right))

    lines = []
    for line in "\n".join(chunks).splitlines():
        s = line.strip()
        if not s or re.fullmatch(r"\d{1,2}", s):
            continue
        if s in {"DİKKAT!", "Dİ", "İKKAT!"}:
            continue
        if s.startswith("Bu testte ") or s.startswith("Cevaplarınızı,") or s.startswith("be testi için"):
            continue
        if course_title and s in {course_title, course_title[:7], course_title[7:].strip()}:
            continue
        lines.append(s)

    joined = "\n".join(lines)
    q_blocks = re.split(r"(?m)(?=^\d{1,2}\.\s*)", joined)
    questions = []

    for blk in q_blocks:
        blk = blk.strip()
        m_num = re.match(r"^(\d{1,2})\.\s*(.+)", blk, re.DOTALL)
        if not m_num:
            continue

        q_num = int(m_num.group(1))
        body = m_num.group(2).strip()
        aciklama = ""
        ans_letter = ans_key_map.get(q_num, "")

        m_exp = re.search(r"Cevap Açıklama:\s*\(?([A-E])\)?\s*(.*)$", body, re.DOTALL | re.IGNORECASE)
        if m_exp:
            ans_letter = m_exp.group(1).upper()
            aciklama = re.sub(r"\s+", " ", m_exp.group(2)).strip()
            body = body[: m_exp.start()].strip()

        opt_splits = re.split(r"(?m)(?=^[A-E]\)\s*)", body)
        q_stem = re.sub(r"[ \t]+", " ", opt_splits[0]).strip()
        opts = []
        for ob in opt_splits[1:]:
            ob_clean = re.sub(r"^[A-E]\)\s*", "", ob.strip())
            ob_clean = re.sub(r"\s+", " ", ob_clean).strip()
            if ob_clean:
                opts.append(ob_clean)

        if len(opts) >= 2 and ans_letter in LETTER_TO_IDX:
            questions.append({
                "qNum": q_num,
                "q": q_stem,
                "opts": opts,
                "ans": LETTER_TO_IDX[ans_letter],
                "aciklama": aciklama,
            })

    return course_title, questions


def main():
    if not PDF_DIR.exists():
        print("pdf/ klasörü bulunamadı.")
        return

    for pdf_path in sorted(PDF_DIR.rglob("*.pdf")):
        meta = parse_meta_from_filename(pdf_path.name)
        course_dir = OUT_DIR / meta["courseCode"]

        if is_unit_pdf(pdf_path):
            unit_payload = extract_unit_from_pdf(pdf_path, meta)
            if not unit_payload:
                print(f"ATLANDI (ünite metni çıkarılamadı): {pdf_path}")
                continue
            course_dir.mkdir(parents=True, exist_ok=True)
            out_file = course_dir / f"{pdf_path.stem}.json"
            out_file.write_text(json.dumps(unit_payload, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"OK (ÜNİTE {unit_payload['unitNo']}): {pdf_path.name} -> {out_file}")
            continue

        course_title, questions = extract_questions_from_pdf(pdf_path)
        if not questions:
            print(f"ATLANDI (soru bulunamadı): {pdf_path}")
            continue

        course_dir.mkdir(parents=True, exist_ok=True)
        out_file = course_dir / f"{pdf_path.stem}.json"

        payload = {
            "courseCode": meta["courseCode"],
            "ders_adi": course_title,
            "year": meta["year"],
            "examType": meta["examType"],
            "kaynak_dosya": pdf_path.name,
            "questions": questions,
        }
        out_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"OK (SORU): {pdf_path.name} -> {out_file} ({len(questions)} soru)")


if __name__ == "__main__":
    main()
