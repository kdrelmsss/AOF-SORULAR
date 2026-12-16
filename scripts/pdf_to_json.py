import asyncio
import json
import os
import re
import zipfile
from pathlib import Path
import pdfplumber
import edge_tts

PDF_DIR = Path("pdf")
OUT_DIR = Path("sorular")
AUDIO_DIR = Path("sesler")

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

MALE_NAMES = {
    "cem", "ahmet", "mehmet", "mustafa", "ali", "hasan", "huseyin", "ibrahim", "ismail",
    "osman", "yusuf", "murat", "omer", "ramazan", "halil", "suleyman", "abdullah", "mahmut",
    "recep", "fatih", "emre", "hakan", "serkan", "burak", "kemal", "enes", "furkan", "kadir",
    "gokhan", "ugur", "volkan", "erkan", "orhan", "selcuk", "taner", "tarik", "tolga",
    "tuncay", "turgut", "ufuk", "yasin", "yavuz", "zafer", "zeki", "adnan", "akin", "alper",
    "arif", "aydin", "ayhan", "bulent", "can", "cemal", "cengiz", "cihan", "coskun", "dogan",
    "ekrem", "emin", "engin", "erdal", "erdogan", "erol", "ertugrul", "faruk", "ferhat",
    "fikret", "fuat", "haluk", "hamdi", "harun", "haydar", "hikmet", "ilhan", "irfan", "kaan",
    "kazim", "kenan", "kerem", "levent", "metin", "muhammet", "naci", "necati", "nevzat",
    "nihat", "nuri", "oguz", "okan", "onur", "ozgur", "salih", "sedat", "selim", "semih",
    "sinan", "suat", "sahin", "senol", "sukru", "taha", "tayfun", "tevfik", "turan", "umit",
    "vedat", "veysel", "yakup", "yasar", "yilmaz", "yunus", "baris", "bekir", "bilal", "celal",
    "cetin", "davut", "emrah", "ender", "eray", "ercan", "erdem", "eren", "erhan", "eyup",
    "ferdi", "gurkan", "hamza", "ilker", "ilyas", "koray", "mert", "mesut", "musa", "oktay",
    "ozcan", "ozkan", "recai", "ridvan", "serdar", "serhat", "soner", "tamer", "tufan"
}


def to_ascii_upper(text: str) -> str:
    return (
        text.upper()
        .replace("İ", "I").replace("Ğ", "G").replace("Ü", "U")
        .replace("Ş", "S").replace("Ö", "O").replace("Ç", "C")
    )


def to_ascii_lower(text: str) -> str:
    return (
        text.replace("İ", "i").replace("I", "i").replace("ı", "i")
        .replace("Ğ", "g").replace("ğ", "g")
        .replace("Ü", "u").replace("ü", "u")
        .replace("Ş", "s").replace("ş", "s")
        .replace("Ö", "o").replace("ö", "o")
        .replace("Ç", "c").replace("ç", "c")
        .lower()
    )


def clean_text(text: str) -> str:
    for k, v in CID_MAP.items():
        text = text.replace(k, v)
    return re.sub(r"\(cid:\d+\)", "", text)


def parse_meta_from_filename(filepath: str) -> dict:
    ascii_up = to_ascii_upper(str(filepath))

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


def extract_zips():
    for z_path in sorted(PDF_DIR.rglob("*")):
        if not z_path.is_file() or z_path.suffix.lower() != ".zip":
            continue
        meta = parse_meta_from_filename(str(z_path))
        target_dir = PDF_DIR / meta["courseCode"] if meta["courseCode"] != "GENEL" else z_path.parent
        target_dir.mkdir(parents=True, exist_ok=True)
        extracted = 0
        with zipfile.ZipFile(z_path, "r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                fname = Path(info.filename).name
                if not fname.lower().endswith(".pdf"):
                    continue
                out_pdf = target_dir / fname
                with zf.open(info) as src, open(out_pdf, "wb") as dst:
                    dst.write(src.read())
                extracted += 1
        print(f"ZIP AÇILDI: {z_path.name} -> {target_dir} ({extracted} PDF)", flush=True)
        z_path.unlink()


def detect_lecturer_voice(first_pages_text: str) -> str:
    txt = re.sub(r"\s+", " ", first_pages_text[:3000])
    m = re.search(
        r"(?:Prof\.?\s*Dr\.?|Doç\.?\s*Dr\.?|Dr\.?\s*Öğr\.?\s*Üyesi|Yrd\.?\s*Doç\.?\s*Dr\.?|Öğr\.?\s*Gör\.?\s*(?:Dr\.?)?)\s*([A-ZÇĞİÖŞÜa-zçğıöşü]{2,})(?:\s+([A-ZÇĞİÖŞÜa-zçğıöşü]{2,}))?",
        txt,
    )
    if m:
        for grp in (m.group(1), m.group(2)):
            if grp and to_ascii_lower(grp) in MALE_NAMES:
                return "tr-TR-AhmetNeural"
    return "tr-TR-EmelNeural"


async def generate_unit_mp3(pdf_path: Path, course_code: str):
    audio_dir = AUDIO_DIR / course_code
    audio_dir.mkdir(parents=True, exist_ok=True)
    out_mp3 = audio_dir / f"{pdf_path.stem}.mp3"
    if out_mp3.exists() and out_mp3.stat().st_size > 1024:
        return

    pages = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages[:20]:
            t = clean_text(page.extract_text() or "")
            if t.strip():
                pages.append(t)

    if not pages:
        return

    full_txt = re.sub(r"\s+", " ", "\n".join(pages)).strip()
    voice = detect_lecturer_voice(pages[0])
    sentences = [
        s.strip()
        for s in re.split(r"(?<=[.!?])\s+", full_txt)
        if len(s.strip()) >= 20 and "Atatürk Üniversitesi Açıköğretim" not in s and "yayın hakları" not in s
    ]
    if not sentences:
        return

    step = max(1, len(sentences) // 22)
    picked = [sentences[i] for i in range(0, len(sentences), step)][:24]
    speech_text = " ".join(picked)

    for attempt in range(1, 3):
        print(f"SES BAŞLADI ({voice}, deneme {attempt}): {pdf_path.name}", flush=True)
        try:
            communicate = edge_tts.Communicate(speech_text, voice)
            await asyncio.wait_for(communicate.save(str(out_mp3)), timeout=60)
            print(f"OK (SES {voice}): {pdf_path.name} -> {out_mp3}", flush=True)
            return
        except Exception as e:
            if out_mp3.exists():
                out_mp3.unlink()
            print(f"SES HATA ({pdf_path.name}, deneme {attempt}): {e}", flush=True)
            await asyncio.sleep(2)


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
        print("pdf/ klasörü bulunamadı.", flush=True)
        return

    extract_zips()

    for pdf_path in sorted(PDF_DIR.rglob("*.pdf")):
        meta = parse_meta_from_filename(str(pdf_path))
        if is_unit_pdf(pdf_path):
            asyncio.run(generate_unit_mp3(pdf_path, meta["courseCode"]))
            continue

        course_title, questions = extract_questions_from_pdf(pdf_path)
        if not questions:
            print(f"ATLANDI (soru bulunamadı): {pdf_path}", flush=True)
            continue

        course_dir = OUT_DIR / meta["courseCode"]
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
        print(f"OK (SORU): {pdf_path.name} -> {out_file} ({len(questions)} soru)", flush=True)


if __name__ == "__main__":
    main()
