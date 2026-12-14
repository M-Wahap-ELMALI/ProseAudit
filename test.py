import json
import os
from prose_audit import (
    prompt_initial_settings,
    prompt_repetition_limits,
    read_file,
    split_into_chapters,
    load_memory,
    save_name_decision,
    audit_chapter,
    analyze_book_repetitions,
    collect_edit_settings,
    apply_code_edits_to_chapter,
    save_revised_file
)

# 1. Ask for API key, language, and repetition limits (Enter = keep defaults)
API_KEY, LANG = prompt_initial_settings()
REP_LIMITS = prompt_repetition_limits()

# Remove previous test memory for a clean run
if os.path.exists("project_memory.json"):
    os.remove("project_memory.json")

INPUT_FILE = "sample_novel.txt"
full_text = read_file(INPUT_FILE)
chapters = split_into_chapters(full_text)

print(f"\nTotal chapters found: {len(chapters)}")
for ch in chapters:
    print(f"  -> Chapter {ch['chapter_num']}: '{ch['title']}' ({len(ch['text'].split())} words)")

if not chapters:
    raise ValueError("No chapters found. Check the contents of sample_novel.txt.")

chapter_reports = []

# 2. Audit each chapter
for chapter in chapters:
    print("\n==========================================")
    print(f"AUDITING CHAPTER {chapter['chapter_num']}: {chapter['title']}")
    print("==========================================")

    report = audit_chapter(
        chapter,
        lang=LANG,
        user_api_key=API_KEY,
        word_chapter_limit=REP_LIMITS["chapter_word_limit"],
        strictly_greater=REP_LIMITS["strictly_greater"]
    )
    chapter_reports.append(report)

    if report["banned_names"]:
        print("\n[!] Banned Spelling / Name Typo Found:")
        for item in report["banned_names"]:
            print(f"  - {item['message']} ({item['character_info']})")

    if report["suspicious_names"]:
        print("\n[?] Similar Names Detected — Awaiting Your Decision:")
        for pair in report["suspicious_names"]:
            n1, c1 = pair["name_1"], pair["context_1"]
            n2, c2 = pair["name_2"], pair["context_2"]
            sim = pair["similarity"]

            print(f"\nSimilarity: {sim}%")
            print(f"  1) {n1} -> {c1}")
            print(f"  2) {n2} -> {c2}")
            print("\nWhat are these two names?")
            print("  [1] Typo (same character, one spelling is wrong)")
            print("  [2] Different characters (two separate individuals)")
            print("  [3] Chapter mix-up (two separate characters, but confused in this chapter)")

            while True:
                choice = input("Your choice (1/2/3): ").strip()
                if choice in ("1", "2", "3"):
                    break
                print("Please enter 1, 2, or 3.")

            memory = load_memory()

            if choice == "1":
                while True:
                    correct_choice = input(f"Which spelling is correct? (1: {n1} / 2: {n2}): ").strip()
                    if correct_choice in ("1", "2"):
                        break
                    print("Please enter 1 or 2.")
                correct_name = n1 if correct_choice == "1" else n2
                msg = save_name_decision(memory, n1, n2, decision="typo", correct_name=correct_name)
                print(f"-> Saved: {msg}")

            elif choice == "2":
                msg = save_name_decision(memory, n1, n2, decision="different")
                print(f"-> Saved: {msg}")

            elif choice == "3":
                while True:
                    correct_choice = input(f"Which character was intended in this chapter? (1: {n1} / 2: {n2}): ").strip()
                    if correct_choice in ("1", "2"):
                        break
                    print("Please enter 1 or 2.")
                correct_name = n1 if correct_choice == "1" else n2
                msg = save_name_decision(
                    memory,
                    n1,
                    n2,
                    decision="mixup",
                    correct_name=correct_name,
                    chapter_num=chapter["chapter_num"]
                )
                print(f"-> Saved: {msg}")
    else:
        print("\n[OK] No suspicious new name pairs found in this chapter.")

    word_warns = report["repetitions"]["chapter_word_warnings"]
    phrase_warns = report["repetitions"]["chapter_phrase_warnings"]
    if word_warns or phrase_warns:
        print("\n[!] Chapter Repetition Warnings:")
        for w in word_warns:
            print(f"  - {w['message']}")
        for p in phrase_warns:
            print(f"  - {p['message']}")

# 3. Book-wide repetition analysis
print("\n==========================================")
print("BOOK-WIDE REPETITION ANALYSIS")
print("==========================================")
final_memory = load_memory()
book_report = analyze_book_repetitions(
    memory=final_memory,
    lang=LANG,
    total_chapters=len(chapters),
    user_api_key=API_KEY,
    custom_book_word_limit=REP_LIMITS["book_word_limit"],
    base_chapter_limit=REP_LIMITS["chapter_word_limit"],
    strictly_greater=REP_LIMITS["strictly_greater"]
)
print(json.dumps(book_report, ensure_ascii=False, indent=2))

# 4. Ask whether to mark repeated words with '*', apply confirmed name fixes, and write new version
edit_settings = collect_edit_settings(
    memory=final_memory,
    book_repetition_report=book_report,
    chapter_reports=chapter_reports
)

revised_chapters = []
for chapter in chapters:
    print(f"\nApplying edits to Chapter {chapter['chapter_num']}: {chapter['title']}...")
    revised = apply_code_edits_to_chapter(
        chapter=chapter,
        memory=final_memory,
        edit_settings=edit_settings,
        lang=LANG
    )
    revised_chapters.append(revised)

    if revised["changes_summary"]:
        for change in revised["changes_summary"]:
            print(f"  - {change}")
    else:
        print("  - No edits needed in this chapter.")

base, ext = os.path.splitext(INPUT_FILE)
default_output = f"{base}_revised{ext}"
custom_output = input(f"\nEnter output file path (press Enter for default '{default_output}'): ").strip()
output_file = custom_output if custom_output else default_output

save_revised_file(revised_chapters, output_file)
print(f"\n[DONE] Full revised file saved to: {output_file}")