import os
import re
import json
import time
import docx
from difflib import SequenceMatcher
from dotenv import load_dotenv
from google import genai
from google.genai import types, errors

import stopwordsiso
import snowballstemmer

LANG_TO_STEMMER = {
    "tr": "turkish",
    "en": "english",
    "it": "italian",
    "es": "spanish",
    "fr": "french",
    "de": "german",
    "ru": "russian"
}

load_dotenv()

MODEL_NAME = "gemini-3.5-flash-lite"
FALLBACK_MODELS = ["gemini-2.5-flash", "gemini-2.5-flash-lite"]
WORD_LIMIT = 3000
NO_CHAPTER_SPLIT_THRESHOLD = 6000
DEFAULT_LANG = "en"
DEFAULT_CHAPTER_WORD_LIMIT = 15

_SESSION_CONFIG = {
    "api_key": None,
    "lang": None
}


def prompt_initial_settings(default_lang: str = DEFAULT_LANG) -> tuple[str, str]:
    """
    Prompts the user for the API key and language at startup.
    Falls back to defaults only if the user presses Enter with empty input.
    """
    raw_api = input("Enter your GEMINI API Key (press Enter to use default from .env): ").strip()
    active_api = raw_api if raw_api else os.getenv("GEMINI_API_KEY")

    if not active_api:
        raise ValueError("API key not found. Please enter a valid GEMINI_API_KEY or set it in your .env file.")

    supported_langs = ", ".join(LANG_TO_STEMMER.keys())
    raw_lang = input(f"Select language [{supported_langs}] (press Enter for default '{default_lang}'): ").strip().lower()
    active_lang = raw_lang if raw_lang else default_lang

    _SESSION_CONFIG["api_key"] = active_api
    _SESSION_CONFIG["lang"] = active_lang

    return active_api, active_lang


def prompt_repetition_limits(default_chapter_limit: int = DEFAULT_CHAPTER_WORD_LIMIT) -> dict:
    """
    Asks the author for custom word repetition thresholds.
    If the author presses Enter, keeps the built-in default limits.
    """
    raw_ch = input(
        f"Enter max word repetitions per chapter (press Enter for default {default_chapter_limit}): "
    ).strip()
    if raw_ch.isdigit() and int(raw_ch) >= 1:
        chapter_limit = int(raw_ch)
        custom_chapter = True
    else:
        chapter_limit = default_chapter_limit
        custom_chapter = False

    raw_book = input(
        "Enter max word repetitions across the whole book (press Enter for default): "
    ).strip()
    if raw_book.isdigit() and int(raw_book) >= 1:
        book_limit = int(raw_book)
        custom_book = True
    else:
        book_limit = None  # Auto-calculates as chapter_limit + 4 * (total_chapters - 1)
        custom_book = custom_chapter

    return {
        "chapter_word_limit": chapter_limit,
        "book_word_limit": book_limit,
        "strictly_greater": custom_chapter or custom_book
    }


def get_API(user_API: str = None):
    active_key = user_API or _SESSION_CONFIG.get("api_key") or os.getenv("GEMINI_API_KEY")
    if not active_key:
        raise ValueError("API key not found. Please enter a valid GEMINI_API_KEY.")
    return genai.Client(api_key=active_key)


def call_gemini_json(client, prompt: str, schema: dict, temperature: float = 0.1, retries: int = 3) -> str:
    models_to_try = [MODEL_NAME] + [m for m in FALLBACK_MODELS if m != MODEL_NAME]
    last_error = None

    for model in models_to_try:
        for attempt in range(retries):
            try:
                response = client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=schema,
                        temperature=temperature
                    )
                )
                return response.text
            except errors.APIError as e:
                last_error = e
                code = getattr(e, "code", None)
                message = getattr(e, "message", str(e))

                if code == 404:
                    print(f"[{model}] Model unavailable (404), switching to fallback model...")
                    break

                if code in (429, 500, 502, 503, 504):
                    wait_seconds = 3 * (2 ** attempt)
                    print(f"[{model}] API busy ({code}: {message}). Retrying in {wait_seconds}s ({attempt + 1}/{retries})...")
                    time.sleep(wait_seconds)
                else:
                    raise

    if last_error is not None:
        raise last_error
    raise RuntimeError("Gemini API did not return a response after all retries.")


def read_file(file_address: str) -> str:
    if file_address.endswith(".docx"):
        document = docx.Document(file_address)
        return "\n".join([p.text for p in document.paragraphs if p.text.strip()])

    elif file_address.endswith(".txt"):
        with open(file_address, "r", encoding="utf-8") as f:
            return f.read()

    else:
        raise ValueError("Only .txt and .docx files are supported.")


WORD_LIMIT = 3000
NO_CHAPTER_SPLIT_THRESHOLD = 6000


def split_into_chapters(
    full_text: str,
    word_limit: int = WORD_LIMIT,
    split_threshold: int = NO_CHAPTER_SPLIT_THRESHOLD
) -> list:
    roman_pattern = r"(?=[IVXLCDM])M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})"
    number_or_roman = rf"(?:[1-9][0-9]{{0,2}}|{roman_pattern})"
    keywords = r"(?:bölüm|kısım|chapter|part|chapitre|capítulo|kapitel|глава)"

    chapter_pattern = (
        r"(?im)^[ \t]*(?:"
        rf"{keywords}\s+{number_or_roman}(?:[ \t]*[:.\-–—][ \t]*.{{0,60}})?"
        r"|"
        rf"{number_or_roman}\.?[ \t]+{keywords}(?:[ \t]*[:.\-–—][ \t]*.{{0,60}})?"
        r"|"
        rf"{number_or_roman}\.?"
        r")[ \t]*$"
    )
    matches = list(re.finditer(chapter_pattern, full_text))
    chapters = []

    if len(matches) >= 2:
        preamble = full_text[:matches[0].start()].strip()
        if len(preamble.split()) >= 30:
            chapters.append({
                "chapter_num": 0,
                "title": "Prologue / Front Matter",
                "text": preamble
            })

        real_chapter_num = 1
        for i, match in enumerate(matches):
            start_idx = match.start()
            end_idx = matches[i + 1].start() if i + 1 < len(matches) else len(full_text)

            title = match.group().strip()
            body = full_text[match.end():end_idx].strip()

            if len(body.split()) < 10:
                continue

            content = full_text[start_idx:end_idx].strip()
            chapters.append({
                "chapter_num": real_chapter_num,
                "title": title,
                "text": content
            })
            real_chapter_num += 1

        if chapters:
            return chapters

    # Fallback when chapter headings are not found:
    # Keep as a single unit if total words <= 6000; otherwise split into 3000-word chunks.
    paragraphs = [p.strip() for p in full_text.split("\n") if p.strip()]
    total_words = sum(len(p.split()) for p in paragraphs)

    if total_words <= split_threshold:
        if paragraphs:
            return [{
                "chapter_num": 1,
                "title": "Part 1",
                "text": "\n".join(paragraphs)
            }]
        return []

    current_chunk = []
    current_words = 0
    chunk_counter = 1
    for p in paragraphs:
        word_count = len(p.split())
        current_chunk.append(p)
        current_words += word_count

        if current_words >= word_limit:
            chapters.append({
                "chapter_num": chunk_counter,
                "title": f"Part {chunk_counter}",
                "text": "\n".join(current_chunk)
            })
            chunk_counter += 1
            current_chunk = []
            current_words = 0

    if current_chunk:
        chapters.append({
            "chapter_num": chunk_counter,
            "title": f"Part {chunk_counter}",
            "text": "\n".join(current_chunk)
        })

    return chapters

def load_memory(memory_path: str = "project_memory.json") -> dict:
    if os.path.exists(memory_path):
        with open(memory_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            data.setdefault("entity_contexts", {})
            data.setdefault("chapter_mixups", {})
            return data

    return {
        "approved_names": [],
        "entity_contexts": {},
        "banned_spellings": {},
        "chapter_mixups": {},
        "rejected_pairs": [],
        "repetition_counter": {}
    }


def save_memory(memory: dict, memory_path: str = "project_memory.json"):
    with open(memory_path, "w", encoding="utf-8") as f:
        json.dump(memory, f, ensure_ascii=False, indent=2)


def scan_banned_names(chapter_text: str, memory: dict) -> list:
    findings = []
    contexts = memory.get("entity_contexts", {})

    for wrong_name, correct_name in memory["banned_spellings"].items():
        pattern = rf"(?<!\w){re.escape(wrong_name)}(?!\w)"
        matches = re.findall(pattern, chapter_text)

        if matches:
            count = len(matches)
            findings.append({
                "wrong_name": wrong_name,
                "correct_name": correct_name,
                "character_info": contexts.get(correct_name, "No description available"),
                "count": count,
                "message": f"Use '{correct_name}' instead of '{wrong_name}' (found {count} times)."
            })

    return findings


def extract_and_compare_names(chapter_text: str, memory: dict, user_api_key: str = None) -> list:
    client = get_API(user_api_key)

    prompt = (
        "Extract all character names and specific fictional place names from the text below. "
        "CRITICAL RULE: Preserve exact surface spellings and possible typos as separate entries "
        "(for example, if both 'Agustin' and 'Agustine' appear, extract BOTH separately—do NOT normalize or auto-correct them). "
        "For each name, write a short 1-sentence description in English explaining who or what it is based on the text.\n\n"
        f"Text:\n{chapter_text}"
    )

    response_schema = {
        "type": "ARRAY",
        "items": {
            "type": "OBJECT",
            "properties": {
                "name": {"type": "STRING"},
                "context": {"type": "STRING"}
            },
            "required": ["name", "context"]
        }
    }

    raw_json = call_gemini_json(client, prompt, response_schema, temperature=0.1)
    extracted_items = json.loads(raw_json)

    memory.setdefault("entity_contexts", {})
    chapter_entities = {}
    for item in extracted_items:
        clean_name = item["name"].strip()
        clean_context = item["context"].strip()
        chapter_entities[clean_name] = clean_context
        memory["entity_contexts"][clean_name] = clean_context

    save_memory(memory)

    all_known_names = list(chapter_entities.keys())
    for approved in memory["approved_names"]:
        if approved not in all_known_names:
            all_known_names.append(approved)

    suspicious_pairs = []
    checked_pairs = set()

    for name_a in chapter_entities:
        for name_b in all_known_names:
            if name_a.lower() == name_b.lower():
                continue

            pair_key = tuple(sorted([name_a.lower(), name_b.lower()]))
            if pair_key in checked_pairs:
                continue
            checked_pairs.add(pair_key)

            if pair_key in [tuple(sorted(p)) for p in memory["rejected_pairs"]]:
                continue

            if name_a in memory["banned_spellings"] or name_b in memory["banned_spellings"]:
                continue

            length_diff = abs(len(name_a) - len(name_b))
            if length_diff > 2:
                continue

            similarity = SequenceMatcher(None, name_a.lower(), name_b.lower()).ratio()
            if similarity >= 0.75:
                suspicious_pairs.append({
                    "name_1": name_a,
                    "context_1": chapter_entities.get(name_a) or memory["entity_contexts"].get(name_a, "Recorded from earlier chapters"),
                    "name_2": name_b,
                    "context_2": chapter_entities.get(name_b) or memory["entity_contexts"].get(name_b, "Recorded from earlier chapters"),
                    "similarity": round(similarity * 100, 1)
                })

    return suspicious_pairs


def save_name_decision(
    memory: dict,
    name_1: str,
    name_2: str,
    decision: str,
    correct_name: str = None,
    chapter_num: int = None
) -> str:
    if decision == "typo":
        wrong_name = name_2 if correct_name == name_1 else name_1

        if wrong_name in memory["approved_names"]:
            memory["approved_names"].remove(wrong_name)

        if correct_name not in memory["approved_names"]:
            memory["approved_names"].append(correct_name)

        memory["banned_spellings"][wrong_name] = correct_name
        save_memory(memory)
        return f"'{wrong_name}' banned globally. '{correct_name}' saved as approved."

    elif decision == "different":
        if name_1 not in memory["approved_names"]:
            memory["approved_names"].append(name_1)
        if name_2 not in memory["approved_names"]:
            memory["approved_names"].append(name_2)

        pair = sorted([name_1.lower(), name_2.lower()])
        if pair not in memory["rejected_pairs"]:
            memory["rejected_pairs"].append(pair)

        save_memory(memory)
        return f"Both '{name_1}' and '{name_2}' approved as separate characters."

    elif decision == "mixup":
        wrong_name = name_2 if correct_name == name_1 else name_1

        if name_1 not in memory["approved_names"]:
            memory["approved_names"].append(name_1)
        if name_2 not in memory["approved_names"]:
            memory["approved_names"].append(name_2)

        pair = sorted([name_1.lower(), name_2.lower()])
        if pair not in memory["rejected_pairs"]:
            memory["rejected_pairs"].append(pair)

        if chapter_num is not None:
            memory.setdefault("chapter_mixups", {}).setdefault(str(chapter_num), {})[wrong_name] = correct_name

        save_memory(memory)
        return f"Both characters kept in memory. Fix '{wrong_name}' to '{correct_name}' in this chapter only."

    raise ValueError("Invalid decision. Must be 'typo', 'different', or 'mixup'.")


def analyze_chapter_repetitions(
    chapter_text: str,
    memory: dict,
    lang: str,
    chapter_num: int,
    word_chapter_limit: int = DEFAULT_CHAPTER_WORD_LIMIT,
    phrase_chapter_limit: int = 3,
    strictly_greater: bool = False
) -> dict:
    raw_words = re.findall(r"\b[^\W\d_]+\b", chapter_text.lower())

    if stopwordsiso.has_lang(lang):
        stop_words = stopwordsiso.stopwords(lang)
    else:
        stop_words = set()

    approved_lower = {name.lower() for name in memory["approved_names"]}

    if "by_chapter" not in memory["repetition_counter"]:
        memory["repetition_counter"]["by_chapter"] = {}

    if lang in LANG_TO_STEMMER:
        stemmer = snowballstemmer.stemmer(LANG_TO_STEMMER[lang])
    else:
        stemmer = None

    chapter_word_counts = {}
    stem_examples = {}

    for word in raw_words:
        if len(word) <= 2:
            continue
        if word in stop_words or word in approved_lower:
            continue

        stem = stemmer.stemWord(word) if stemmer is not None else word

        if stem not in chapter_word_counts:
            chapter_word_counts[stem] = 0
            stem_examples[stem] = word
        chapter_word_counts[stem] += 1

    chapter_word_warnings = []
    for stem, count in chapter_word_counts.items():
        exceeded = (count > word_chapter_limit) if strictly_greater else (count >= word_chapter_limit)
        if exceeded:
            chapter_word_warnings.append({
                "word": stem_examples[stem],
                "stem": stem,
                "chapter_count": count,
                "message": f"The word '{stem_examples[stem]}' was repeated {count} times in this chapter."
            })

    chapter_phrase_counts = {}
    for size in [2, 3]:
        for i in range(len(raw_words) - size + 1):
            slice_words = raw_words[i:i + size]
            if slice_words[0] in stop_words or slice_words[-1] in stop_words:
                continue

            phrase = " ".join(slice_words)
            chapter_phrase_counts[phrase] = chapter_phrase_counts.get(phrase, 0) + 1

    chapter_phrase_warnings = []
    for phrase, count in chapter_phrase_counts.items():
        if count >= phrase_chapter_limit:
            chapter_phrase_warnings.append({
                "phrase": phrase,
                "chapter_count": count,
                "message": f"The phrase '{phrase}' was repeated {count} times in this chapter."
            })

    memory["repetition_counter"]["by_chapter"][str(chapter_num)] = {
        "words": {
            stem: {"count": count, "example": stem_examples[stem]}
            for stem, count in chapter_word_counts.items()
        },
        "phrases": chapter_phrase_counts
    }

    save_memory(memory)

    return {
        "chapter_word_warnings": chapter_word_warnings,
        "chapter_phrase_warnings": chapter_phrase_warnings
    }


def analyze_book_repetitions(
    memory: dict,
    lang: str = None,
    total_chapters: int = None,
    user_api_key: str = None,
    custom_book_word_limit: int = None,
    base_chapter_limit: int = DEFAULT_CHAPTER_WORD_LIMIT,
    strictly_greater: bool = False
) -> dict:
    active_lang = lang or _SESSION_CONFIG.get("lang") or DEFAULT_LANG
    by_chapter = memory.get("repetition_counter", {}).get("by_chapter", {})

    if total_chapters is None:
        total_chapters = max(len(by_chapter), 1)
    elif total_chapters < 1:
        total_chapters = 1

    if custom_book_word_limit is not None:
        word_book_limit = custom_book_word_limit
    else:
        word_book_limit = base_chapter_limit + (4 * (total_chapters - 1))

    phrase_book_limit = 3 + (1 * (total_chapters - 1))

    words_data = {}
    phrases_data = {}

    for ch_data in by_chapter.values():
        for stem, info in ch_data.get("words", {}).items():
            if stem not in words_data:
                words_data[stem] = {"count": 0, "example": info["example"]}
            words_data[stem]["count"] += info["count"]

        for phrase, count in ch_data.get("phrases", {}).items():
            phrases_data[phrase] = phrases_data.get(phrase, 0) + count

    book_word_warnings = []
    for stem, info in words_data.items():
        total_count = info["count"]
        exceeded = (total_count > word_book_limit) if strictly_greater else (total_count >= word_book_limit)
        if exceeded:
            book_word_warnings.append({
                "word": info["example"],
                "stem": stem,
                "book_total": total_count,
                "limit_used": word_book_limit
            })

    book_phrase_warnings = []
    for phrase, total_count in phrases_data.items():
        if total_count >= phrase_book_limit:
            book_phrase_warnings.append({
                "phrase": phrase,
                "book_total": total_count,
                "limit_used": phrase_book_limit
            })

    if not book_word_warnings and not book_phrase_warnings:
        return {
            "book_word_warnings": [],
            "book_phrase_warnings": [],
            "suggestions": []
        }

    target_items = [item["word"] for item in book_word_warnings] + [
        item["phrase"] for item in book_phrase_warnings
    ]

    client = get_API(user_api_key)
    prompt = (
        f"You are a literary editor. The following words and phrases were heavily overused across an entire novel. "
        f"Suggest 3 to 4 natural, literary alternatives in language '{active_lang}' for each item.\n\n"
        f"Items:\n{json.dumps(target_items, ensure_ascii=False)}"
    )

    response_schema = {
        "type": "ARRAY",
        "items": {
            "type": "OBJECT",
            "properties": {
                "original": {"type": "STRING"},
                "alternatives": {
                    "type": "ARRAY",
                    "items": {"type": "STRING"}
                }
            },
            "required": ["original", "alternatives"]
        }
    }

    raw_json = call_gemini_json(client, prompt, response_schema, temperature=0.3)
    suggestions = json.loads(raw_json)

    return {
        "book_word_warnings": book_word_warnings,
        "book_phrase_warnings": book_phrase_warnings,
        "suggestions": suggestions
    }


def audit_chapter(
    chapter: dict,
    lang: str = None,
    user_api_key: str = None,
    memory_path: str = "project_memory.json",
    word_chapter_limit: int = DEFAULT_CHAPTER_WORD_LIMIT,
    strictly_greater: bool = False
) -> dict:
    active_lang = lang or _SESSION_CONFIG.get("lang") or DEFAULT_LANG
    memory = load_memory(memory_path)
    chapter_text = chapter["text"]

    banned_name_findings = scan_banned_names(chapter_text, memory)

    suspicious_name_pairs = extract_and_compare_names(
        chapter_text=chapter_text,
        memory=memory,
        user_api_key=user_api_key
    )

    repetition_report = analyze_chapter_repetitions(
        chapter_text=chapter_text,
        memory=memory,
        lang=active_lang,
        chapter_num=chapter["chapter_num"],
        word_chapter_limit=word_chapter_limit,
        strictly_greater=strictly_greater
    )

    spelling_and_grammar = []
    narrative_clarity = []

    return {
        "chapter_num": chapter["chapter_num"],
        "title": chapter["title"],
        "detected_entities": memory.get("entity_contexts", {}),
        "banned_names": banned_name_findings,
        "suspicious_names": suspicious_name_pairs,
        "repetitions": repetition_report,
        "spelling_and_grammar": spelling_and_grammar,
        "narrative_clarity": narrative_clarity
    }


def _preserve_case(matched_text: str, replacement: str) -> str:
    """
    Matches the capitalization pattern of the original text when applying a replacement.
    """
    if not matched_text or not replacement:
        return replacement
    if matched_text.isupper() and len(matched_text) > 1:
        return replacement.upper()
    if matched_text[0].isupper() and replacement[0].islower():
        return replacement[0].upper() + replacement[1:]
    return replacement


def collect_edit_settings(
    memory: dict,
    book_repetition_report: dict = None,
    chapter_reports: list = None
) -> dict:
    """
    Prepares the confirmed name fixes and asks the author whether to place a '*'
    symbol next to all repeated words exceeding the requested repetition limit.
    """
    print("\n==========================================")
    print("NEW VERSION SETTINGS")
    print("==========================================")

    # Collect all flagged repeated words and stems from book-wide and chapter reports
    flagged_words = {}
    flagged_stems = set()

    for w in (book_repetition_report or {}).get("book_word_warnings", []):
        flagged_words[w["word"].lower()] = w["book_total"]
        if "stem" in w:
            flagged_stems.add(w["stem"])

    for rep in (chapter_reports or []):
        for w in rep.get("repetitions", {}).get("chapter_word_warnings", []):
            word_lower = w["word"].lower()
            if word_lower not in flagged_words:
                flagged_words[word_lower] = w["chapter_count"]
            if "stem" in w:
                flagged_stems.add(w["stem"])

    # Display confirmed name corrections that will be applied automatically
    banned_count = len(memory.get("banned_spellings", {}))
    mixup_count = sum(len(v) for v in memory.get("chapter_mixups", {}).values())
    if banned_count or mixup_count:
        print(f"[INFO] Confirmed name corrections ready to apply: {banned_count} global typo fix(es), {mixup_count} chapter mix-up fix(es).")
    else:
        print("[INFO] No name corrections queued.")

    # List repeated words above threshold and ask about adding '*'
    mark_repeated_with_star = False
    if flagged_words:
        print("\n[!] Repeated words exceeding the requested limit:")
        for word, count in sorted(flagged_words.items(), key=lambda x: x[1], reverse=True):
            print(f"  - '{word}' (count: {count})")

        ans_star = input(
            "\nWould you like to put a '*' symbol next to all these repeated words in the new version? [y/N] (default N): "
        ).strip().lower()
        mark_repeated_with_star = ans_star == "y"
    else:
        print("\n[OK] No words exceeded the requested repetition limit.")

    return {
        "apply_name_fixes": True,
        "mark_repeated_with_star": mark_repeated_with_star,
        "flagged_words": set(flagged_words.keys()),
        "flagged_stems": flagged_stems
    }


def apply_code_edits_to_chapter(
    chapter: dict,
    memory: dict,
    edit_settings: dict,
    lang: str = None
) -> dict:
    """
    Deterministically applies already-confirmed name corrections and optionally
    places a '*' symbol next to all repeated words exceeding the requested limit.
    """
    active_lang = lang or _SESSION_CONFIG.get("lang") or DEFAULT_LANG
    chapter_num = chapter["chapter_num"]
    original_text = chapter["text"]
    revised_text = original_text
    changes_summary = []

    # 1. Apply confirmed name fixes (global banned_spellings + chapter-specific mixups)
    if edit_settings.get("apply_name_fixes", True):
        exact_replacements = {}
        exact_replacements.update(memory.get("banned_spellings", {}))
        exact_replacements.update(memory.get("chapter_mixups", {}).get(str(chapter_num), {}))

        for wrong_term in sorted(exact_replacements.keys(), key=len, reverse=True):
            correct_term = exact_replacements[wrong_term]
            pattern = re.compile(rf"(?<!\w){re.escape(wrong_term)}(?!\w)", flags=re.IGNORECASE)

            def _exact_replacer(match):
                return _preserve_case(match.group(0), correct_term)

            revised_text, count = pattern.subn(_exact_replacer, revised_text)
            if count > 0:
                changes_summary.append(f"Fixed name '{wrong_term}' -> '{correct_term}' ({count} time(s))")

    # 2. Place '*' next to all repeated words exceeding the threshold (if requested)
    if edit_settings.get("mark_repeated_with_star", False):
        flagged_words = edit_settings.get("flagged_words", set())
        flagged_stems = edit_settings.get("flagged_stems", set())
        approved_lower = {name.lower() for name in memory.get("approved_names", [])}

        stemmer = snowballstemmer.stemmer(LANG_TO_STEMMER[active_lang]) if active_lang in LANG_TO_STEMMER else None
        marked_counts = {}

        def _star_replacer(match):
            token = match.group(0)
            token_lower = token.lower()

            if token_lower in approved_lower:
                return token

            token_stem = stemmer.stemWord(token_lower) if stemmer is not None else token_lower
            if token_lower in flagged_words or token_stem in flagged_stems:
                marked_counts[token_lower] = marked_counts.get(token_lower, 0) + 1
                return f"{token}*"

            return token

        revised_text = re.sub(r"\b[^\W\d_]+\b", _star_replacer, revised_text)

        for word_lower, count in sorted(marked_counts.items()):
            changes_summary.append(f"Marked '{word_lower}' -> '{word_lower}*' ({count} time(s))")

    return {
        "chapter_num": chapter_num,
        "title": chapter["title"],
        "original_text": original_text,
        "revised_text": revised_text,
        "changes_summary": changes_summary
    }


def save_revised_file(revised_chapters: list, output_path: str):
    """
    Writes the complete revised manuscript to a .docx or .txt file.
    """
    if output_path.endswith(".docx"):
        doc = docx.Document()
        for ch in revised_chapters:
            for paragraph in ch["revised_text"].split("\n"):
                if paragraph.strip():
                    doc.add_paragraph(paragraph.strip())
        doc.save(output_path)

    elif output_path.endswith(".txt"):
        with open(output_path, "w", encoding="utf-8") as f:
            f.write("\n\n".join(ch["revised_text"] for ch in revised_chapters))

    else:
        raise ValueError("Output file must end with .txt or .docx")