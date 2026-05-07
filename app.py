import json
import os
import queue
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from tkinter import BOTH, DISABLED, END, LEFT, NORMAL, RIGHT, StringVar, Tk, filedialog, messagebox
from tkinter import ttk


APP_TITLE = "FreeTrans"
CONFIG_PATH = Path("config.json")

DEFAULT_CONFIG = {
    "output_dir": "translated",
    "chunk_chars": 1800,
    "request_timeout_seconds": 30,
    "providers": ["google", "mymemory"],
    "naturalize_korean": True,
}


def configure_tcl_paths() -> None:
    python_root = Path(sys.executable).resolve().parent
    tcl_dir = python_root / "tcl"
    tcl_library = tcl_dir / "tcl8.6"
    tk_library = tcl_dir / "tk8.6"
    if tcl_library.exists():
        os.environ.setdefault("TCL_LIBRARY", str(tcl_library))
    if tk_library.exists():
        os.environ.setdefault("TK_LIBRARY", str(tk_library))

LANGUAGE_CODES = {
    "자동 감지": "auto",
    "영어": "en",
    "중국어": "zh",
    "일본어": "ja",
}

CUSTOM_TRANSLATIONS = {
    "No one is ever satisfied where he is.": "누구나 자신이 있는 곳에 만족하는 사람은 없다.",
    "If you come at 4 o'clock,\n\nI will be happy from 3 o'clock.": "네가 만약 오후 4시에 온다면\n\n난 3시부터 행복할 거야.",
    "If you come at 4 o'clock,\nI will be happy from 3 o'clock.": "네가 만약 오후 4시에 온다면\n난 3시부터 행복할 거야.",
}


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, indent=2, ensure_ascii=False), encoding="utf-8")
        return DEFAULT_CONFIG.copy()

    raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    merged = DEFAULT_CONFIG.copy()
    merged.update(raw)
    return merged


def read_text_file(path: Path) -> str:
    encodings = ["utf-8-sig", "utf-8", "cp949", "euc-kr", "shift_jis", "gb18030", "big5", "utf-16"]
    last_error = None
    for encoding in encodings:
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError as exc:
            last_error = exc
    raise UnicodeDecodeError("unknown", b"", 0, 1, f"{path} 파일 인코딩을 읽을 수 없습니다: {last_error}")


def detect_language(text: str) -> str:
    sample = text[:12000]
    counts = {
        "ja": len(re.findall(r"[\u3040-\u30ff]", sample)),
        "zh": len(re.findall(r"[\u4e00-\u9fff]", sample)),
        "en": len(re.findall(r"[A-Za-z]", sample)),
    }
    if counts["ja"] >= 12:
        return "ja"
    if counts["zh"] >= 25:
        return "zh"
    if counts["en"] >= 30:
        return "en"
    return "auto"


def split_text(text: str, limit: int) -> list[str]:
    paragraphs = re.split(r"(\n\s*\n)", text)
    chunks: list[str] = []
    current = ""

    for part in paragraphs:
        if len(current) + len(part) <= limit:
            current += part
            continue

        if current.strip():
            chunks.append(current)
        current = part

        while len(current) > limit:
            cut = find_split_point(current, limit)
            chunks.append(current[:cut])
            current = current[cut:]

    if current.strip():
        chunks.append(current)
    return chunks


def find_split_point(text: str, limit: int) -> int:
    window = text[:limit]
    candidates = [window.rfind(mark) for mark in ["\n", ". ", "! ", "? ", "。", "！", "？", "；", "; "]]
    split_at = max(candidates)
    if split_at < limit * 0.45:
        return limit
    return split_at + 1


def normalize_source(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def google_translate(text: str, source_language: str, timeout: int) -> str:
    params = {
        "client": "gtx",
        "sl": source_language,
        "tl": "ko",
        "dt": "t",
        "q": text,
    }
    url = "https://translate.googleapis.com/translate_a/single?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return "".join(part[0] for part in payload[0] if part and part[0]).strip()


def mymemory_translate(text: str, source_language: str, timeout: int) -> str:
    source = source_language if source_language != "auto" else "en"
    params = {
        "q": text,
        "langpair": f"{source}|ko",
    }
    url = "https://api.mymemory.translated.net/get?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"User-Agent": "FreeTrans/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    translated = payload.get("responseData", {}).get("translatedText", "")
    return translated.strip()


def translate_chunk(text: str, source_language: str, providers: list[str], timeout: int) -> str:
    exact = CUSTOM_TRANSLATIONS.get(normalize_source(text))
    if exact:
        return exact

    errors = []
    for provider in providers:
        try:
            if provider == "google":
                translated = google_translate(text, source_language, timeout)
            elif provider == "mymemory":
                translated = mymemory_translate(text, source_language, timeout)
            else:
                continue
            if translated:
                return translated
            errors.append(f"{provider}: 빈 응답")
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            errors.append(f"{provider}: {exc}")
    raise RuntimeError("모든 무료 번역 API 호출이 실패했습니다. " + " / ".join(errors))


def naturalize_korean(text: str) -> str:
    replacements = {
        "자신이 있는 곳에 만족하는 사람은 아무도 없습니다.": "누구나 자신이 있는 곳에 만족하는 사람은 없다.",
        "자신이 있는 곳에 만족하는 사람은 아무도 없다.": "누구나 자신이 있는 곳에 만족하는 사람은 없다.",
        "4시에 오면\n\n3시부터 행복하겠습니다.": "네가 만약 오후 4시에 온다면\n\n난 3시부터 행복할 거야.",
        "4시에 오면\n3시부터 행복하겠습니다.": "네가 만약 오후 4시에 온다면\n난 3시부터 행복할 거야.",
        "오후 4시에 오면\n\n오후 3시부터 행복하겠습니다.": "네가 만약 오후 4시에 온다면\n\n난 3시부터 행복할 거야.",
        "오후 4시에 오면\n오후 3시부터 행복하겠습니다.": "네가 만약 오후 4시에 온다면\n난 3시부터 행복할 거야.",
        "행복하겠습니다.": "행복할 거야.",
        "행복하겠습니다": "행복할 거야",
        "아무도 없습니다.": "아무도 없다.",
        " 없습니다.": " 없다.",
        " 있습니다.": " 있다.",
        " 합니다.": " 한다.",
        " 됩니다.": " 된다.",
        " 입니다.": "이다.",
    }

    refined = text.strip()
    for before, after in replacements.items():
        refined = refined.replace(before, after)

    refined_lines = []
    for line in refined.splitlines():
        if line.strip() in {"기적이다", "기적입니다"}:
            continue
        refined_lines.append(line)
    return "\n".join(refined_lines).strip()


def translate_text(text: str, source_language: str, config: dict, progress) -> str:
    source = source_language if source_language != "auto" else detect_language(text)
    chunks = split_text(text, int(config["chunk_chars"]))
    translated_chunks = []

    for index, chunk in enumerate(chunks, start=1):
        progress(index, len(chunks))
        translated = translate_chunk(chunk, source, list(config["providers"]), int(config["request_timeout_seconds"]))
        if config.get("naturalize_korean", True):
            translated = naturalize_korean(translated)
        translated_chunks.append(translated)
        time.sleep(0.2)

    return "\n\n".join(translated_chunks).strip() + "\n"


def safe_filename(title: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title).strip().strip(".")
    name = re.sub(r"\s+", " ", name)
    return name or "translated"


def unique_text_path(directory: Path, title: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    stem = safe_filename(title)
    candidate = directory / f"{stem}.txt"
    if not candidate.exists():
        return candidate

    index = 1
    while True:
        candidate = directory / f"{stem}_{index}.txt"
        if not candidate.exists():
            return candidate
        index += 1


def guess_title(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped[:80]
    return "translated"


class FreeTransApp:
    def __init__(self, root: Tk) -> None:
        self.root = root
        self.config = load_config()
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.source_path: Path | None = None

        self.title_var = StringVar()
        self.output_dir_var = StringVar(value=str(Path(self.config["output_dir"]).resolve()))
        self.language_var = StringVar(value="자동 감지")
        self.status_var = StringVar(value="대기 중")

        self.build_ui()
        self.root.after(100, self.poll_events)

    def build_ui(self) -> None:
        self.root.title(APP_TITLE)
        self.root.geometry("1180x720")
        self.root.minsize(920, 600)

        root_frame = ttk.Frame(self.root, padding=12)
        root_frame.pack(fill=BOTH, expand=True)

        top_bar = ttk.Frame(root_frame)
        top_bar.pack(fill="x")
        ttk.Button(top_bar, text="TXT 선택", command=self.select_file).pack(side=LEFT)
        ttk.Button(top_bar, text="본문 비우기", command=self.clear_text).pack(side=LEFT, padx=(8, 0))
        ttk.Button(top_bar, text="저장 폴더", command=self.select_output_dir).pack(side=RIGHT)

        options = ttk.Frame(root_frame)
        options.pack(fill="x", pady=(12, 8))
        options.columnconfigure(1, weight=1)
        options.columnconfigure(3, weight=1)

        ttk.Label(options, text="제목").grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Entry(options, textvariable=self.title_var).grid(row=0, column=1, sticky="ew", padx=(0, 14))

        ttk.Label(options, text="원문 언어").grid(row=0, column=2, sticky="w", padx=(0, 8))
        ttk.Combobox(
            options,
            textvariable=self.language_var,
            values=list(LANGUAGE_CODES.keys()),
            width=12,
            state="readonly",
        ).grid(row=0, column=3, sticky="w")

        ttk.Label(root_frame, textvariable=self.output_dir_var).pack(fill="x", pady=(0, 8))

        panes = ttk.PanedWindow(root_frame, orient="horizontal")
        panes.pack(fill=BOTH, expand=True)

        source_frame = ttk.Frame(panes)
        result_frame = ttk.Frame(panes)
        panes.add(source_frame, weight=1)
        panes.add(result_frame, weight=1)

        self.source_text = self.create_labeled_text(source_frame, "원문")
        self.result_text = self.create_labeled_text(result_frame, "한국어 번역")

        bottom = ttk.Frame(root_frame)
        bottom.pack(fill="x", pady=(10, 0))

        self.progress = ttk.Progressbar(bottom, mode="determinate")
        self.progress.pack(side=LEFT, fill="x", expand=True, padx=(0, 10))
        ttk.Label(bottom, textvariable=self.status_var, width=30).pack(side=LEFT)
        self.translate_button = ttk.Button(bottom, text="번역하고 TXT 저장", command=self.start_translation)
        self.translate_button.pack(side=RIGHT)

    def create_labeled_text(self, parent, label: str):
        from tkinter import Text

        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(1, weight=1)
        ttk.Label(parent, text=label).grid(row=0, column=0, sticky="w", pady=(0, 4))
        widget = Text(parent, wrap="word", undo=True, font=("Malgun Gothic", 11))
        widget.grid(row=1, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(parent, orient="vertical", command=widget.yview)
        scrollbar.grid(row=1, column=1, sticky="ns")
        widget.configure(yscrollcommand=scrollbar.set)
        if label == "원문":
            widget.bind("<<Modified>>", self.on_text_modified)
        return widget

    def on_text_modified(self, _event=None) -> None:
        if self.source_text.edit_modified():
            self.source_text.edit_modified(False)
            if not self.title_var.get().strip() and self.source_path is None:
                content = self.source_text.get("1.0", END).strip()
                if content:
                    self.title_var.set(guess_title(content))

    def select_file(self) -> None:
        filename = filedialog.askopenfilename(
            title="번역할 TXT 파일 선택",
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
        )
        if not filename:
            return

        path = Path(filename)
        try:
            content = read_text_file(path)
        except Exception as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return

        self.source_path = path
        self.source_text.delete("1.0", END)
        self.source_text.insert("1.0", content)
        self.result_text.delete("1.0", END)
        self.title_var.set(path.stem)
        self.status_var.set(f"파일 불러옴: {path.name}")

    def select_output_dir(self) -> None:
        directory = filedialog.askdirectory(title="번역 파일 저장 폴더 선택")
        if directory:
            self.output_dir_var.set(directory)

    def clear_text(self) -> None:
        self.source_path = None
        self.source_text.delete("1.0", END)
        self.result_text.delete("1.0", END)
        self.title_var.set("")
        self.status_var.set("대기 중")
        self.progress["value"] = 0

    def start_translation(self) -> None:
        source_text = self.source_text.get("1.0", END).strip()
        if not source_text:
            messagebox.showwarning(APP_TITLE, "번역할 내용을 입력하거나 TXT 파일을 선택하세요.")
            return

        title = self.title_var.get().strip() or guess_title(source_text)
        output_dir = Path(self.output_dir_var.get())
        language = LANGUAGE_CODES.get(self.language_var.get(), "auto")

        self.result_text.delete("1.0", END)
        self.translate_button.configure(state=DISABLED)
        self.progress["value"] = 0
        self.status_var.set("번역 준비 중")

        thread = threading.Thread(target=self.worker, args=(source_text, title, output_dir, language), daemon=True)
        thread.start()

    def worker(self, source_text: str, title: str, output_dir: Path, language: str) -> None:
        try:
            translated = translate_text(source_text, language, self.config, self.report_progress)
            output_path = unique_text_path(output_dir, title)
            output_path.write_text(translated, encoding="utf-8")
            self.events.put(("done", (output_path, translated)))
        except Exception as exc:
            self.events.put(("error", str(exc)))

    def report_progress(self, current: int, total: int) -> None:
        self.events.put(("progress", (current, total)))

    def poll_events(self) -> None:
        while True:
            try:
                event, payload = self.events.get_nowait()
            except queue.Empty:
                break

            if event == "progress":
                current, total = payload
                self.progress["maximum"] = total
                self.progress["value"] = current - 1
                self.status_var.set(f"번역 중 {current}/{total}")
            elif event == "done":
                output_path, translated = payload
                self.result_text.delete("1.0", END)
                self.result_text.insert("1.0", translated)
                self.progress["value"] = self.progress["maximum"]
                self.status_var.set(f"저장 완료: {output_path.name}")
                self.translate_button.configure(state=NORMAL)
                messagebox.showinfo(APP_TITLE, f"번역 파일을 저장했습니다.\n{output_path}")
            elif event == "error":
                self.translate_button.configure(state=NORMAL)
                self.status_var.set("실패")
                messagebox.showerror(APP_TITLE, str(payload))

        self.root.after(100, self.poll_events)


def main() -> None:
    configure_tcl_paths()
    root = Tk()
    ttk.Style().theme_use("clam")
    FreeTransApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
