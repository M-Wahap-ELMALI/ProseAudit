# ProseAudit

**Write from the heart first. Audit and polish your manuscript afterward.**

## Why This Exists

As a writer, I believe a story should flow freely and come straight from the heart. Stopping mid-scene to double-check how you spelled a side character's name three chapters ago—or worrying about how many times you used the same adjective—kills creative momentum.

However, writing freely and instinctively inevitably leaves behind a trail of small mistakes: subtle name typos, mixed-up character names, and overused words. **Prose Audit** is designed to solve that exact problem. It lets you write without holding back, then acts as a safety net during revision—catching inconsistencies while leaving your actual prose completely untouched by AI.

---

## Key Features

* **Character & Place Name Consistency (AI-Assisted):**
  Extracts character and location names chapter by chapter and flags look-alike spellings (e.g., *Agustin* vs. *Agustine*, or two brothers with similar names). You decide whether a match is:
  * **`typo`** – Global spelling mistake (automatically fixed across the entire book).
  * **`different`** – Two distinct characters (saved to project memory so they won't trigger false alarms again).
  * **`mixup`** – Two real characters confused in a specific chapter (fixed only in that chapter).
* **Author-Defined Repetition Limits:**
  Tracks word stems and recurring phrases both per chapter and across the entire manuscript. You set your own repetition threshold (or press `Enter` to use the built-in defaults).
* **The `*` Marker System (Why `*`?):**
  Instead of letting an AI rewrite your sentences or force synonyms into your prose, pure Python handles the output file. Alongside applying your confirmed name fixes, you can choose to have the script place an asterisk (`*`) right next to every overused word exceeding your limit (e.g., `stone*`).
  * **Why this helps:** Having a `*` marker in the revised draft makes repeated, weak, or incomplete spots stand out visually while you read—so you can revise and strengthen those lines in your own voice.
* **Multi-Language Support:**
  Supports stemming and stopword filtering for English (`en`), Turkish (`tr`), Italian (`it`), Spanish (`es`), French (`fr`), German (`de`), and Russian (`ru`).

---

## Setup & Run

Install the required packages and run `test.py` (you can enter your `GEMINI_API_KEY` at startup or store it in a `.env` file):

```bash
pip install google-genai python-dotenv stopwordsiso snowballstemmer python-docx
python test.py
```
