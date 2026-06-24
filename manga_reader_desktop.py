"""
NAI Manga Reader - desktop comic reader

功能：
- 讀取資料夾內的 JPG / JPEG / PNG / WEBP 圖片
- 自動按自然數字排序，例如 1.jpg, 2.jpg, 10.jpg
- 可把每個含圖片的子資料夾視為一本漫畫
- 支援連續縱向閱讀與單頁閱讀
- 支援縮放、適合寬度、書本列表、頁面列表、快捷鍵、全螢幕
- 連續閱讀採用可視區域懶載入，圖片很多時也可快速開始閱讀

需要安裝：
    pip install pillow

執行：
    python manga_reader_desktop.py
"""

from __future__ import annotations

import os
import re
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Set

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except Exception as exc:  # pragma: no cover
    print("Tkinter 無法載入。Windows 版 Python 通常已內建 Tkinter。", exc)
    raise

try:
    from PIL import Image, ImageOps, ImageTk, UnidentifiedImageError
except Exception:  # pragma: no cover
    root = tk.Tk()
    root.withdraw()
    messagebox.showerror(
        "缺少 Pillow",
        "此軟件需要 Pillow 才能讀取 jpg/png/webp。\n\n請在命令提示字元輸入：\npython -m pip install pillow",
    )
    raise SystemExit(1)


SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
APP_TITLE = "NAI Manga Reader｜本地漫畫閱讀器"


def natural_key(value: str) -> List[object]:
    """Sort strings in human/natural order: 1, 2, 10 instead of 1, 10, 2."""
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", value)]


@dataclass
class Book:
    title: str
    folder: Path
    files: List[Path]

    @property
    def page_count(self) -> int:
        return len(self.files)


@dataclass
class PageLayout:
    y: int
    width: int
    height: int
    x: int
    error: Optional[str] = None


class MangaReaderApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(APP_TITLE)
        self.root.geometry("1280x820")
        self.root.minsize(900, 560)

        self.books: List[Book] = []
        self.book_index: int = -1
        self.page_index: int = 0
        self.current_folder: Optional[Path] = None

        self.fit_width = tk.BooleanVar(value=True)
        self.view_mode = tk.StringVar(value="連續閱讀")
        self.zoom = tk.DoubleVar(value=1.0)
        self.keep_sharp = tk.BooleanVar(value=True)

        self.canvas_images: List[ImageTk.PhotoImage] = []
        self.page_positions: List[int] = []
        self.page_layouts: List[PageLayout] = []
        self.page_photo_cache: Dict[int, ImageTk.PhotoImage] = {}
        self.rendered_items: Dict[int, int] = {}
        self.resize_job: Optional[str] = None
        self.render_job: Optional[str] = None
        self.lazy_render_job: Optional[str] = None
        self.last_canvas_width = 1
        self.is_fullscreen = False
        self.page_margin = 12
        self.page_gap = 10
        self.preload_viewports = 1.25

        self._setup_style()
        self._build_ui()
        self._bind_events()
        self._set_status("請按「開啟資料夾」選擇漫畫資料夾。")

    # ---------------- UI ----------------

    def _setup_style(self) -> None:
        self.root.configure(bg="#202124")
        self.font_ui = ("Microsoft JhengHei UI", 10)
        self.font_bold = ("Microsoft JhengHei UI", 10, "bold")
        self.font_title = ("Microsoft JhengHei UI", 12, "bold")

        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure("TFrame", background="#202124")
        style.configure("Toolbar.TFrame", background="#111827")
        style.configure("Side.TFrame", background="#151922")
        style.configure("Status.TLabel", background="#111827", foreground="#d1d5db", font=self.font_ui)
        style.configure("TLabel", background="#202124", foreground="#f3f4f6", font=self.font_ui)
        style.configure("Title.TLabel", background="#151922", foreground="#ffffff", font=self.font_title)
        style.configure("TButton", font=self.font_bold, padding=(8, 4))
        style.configure("TCheckbutton", background="#111827", foreground="#f3f4f6", font=self.font_ui)
        style.map("TCheckbutton", background=[("active", "#111827")], foreground=[("active", "#ffffff")])
        style.configure("TCombobox", font=self.font_ui)

    def _build_ui(self) -> None:
        self.toolbar = ttk.Frame(self.root, style="Toolbar.TFrame")
        self.toolbar.pack(side=tk.TOP, fill=tk.X)

        def add_button(text: str, command, width: Optional[int] = None) -> ttk.Button:
            btn = ttk.Button(self.toolbar, text=text, command=command, width=width)
            btn.pack(side=tk.LEFT, padx=4, pady=6)
            return btn

        add_button("📂 開啟資料夾", self.open_folder)
        add_button("↻ 重新載入", self.reload_folder)
        ttk.Separator(self.toolbar, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=6, pady=6)
        add_button("⟨ 上一本", self.prev_book)
        add_button("下一本 ⟩", self.next_book)
        ttk.Separator(self.toolbar, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=6, pady=6)
        add_button("－", self.zoom_out, width=3)
        add_button("＋", self.zoom_in, width=3)
        add_button("100%", self.zoom_reset, width=5)
        self.fit_check = ttk.Checkbutton(
            self.toolbar,
            text="適合寬度",
            variable=self.fit_width,
            command=self.schedule_render,
        )
        self.fit_check.pack(side=tk.LEFT, padx=4)

        self.mode_box = ttk.Combobox(
            self.toolbar,
            textvariable=self.view_mode,
            values=("連續閱讀", "單頁閱讀"),
            state="readonly",
            width=10,
        )
        self.mode_box.pack(side=tk.LEFT, padx=4)
        self.mode_box.bind("<<ComboboxSelected>>", lambda _e: self.change_view_mode())

        add_button("⛶ 全螢幕", self.toggle_fullscreen)
        add_button("? 快捷鍵", self.show_help)

        self.main_pane = tk.PanedWindow(
            self.root,
            orient=tk.HORIZONTAL,
            bg="#202124",
            sashwidth=6,
            sashrelief=tk.RAISED,
            bd=0,
        )
        self.main_pane.pack(fill=tk.BOTH, expand=True)

        self.left_frame = ttk.Frame(self.main_pane, style="Side.TFrame")
        self.center_frame = ttk.Frame(self.main_pane, style="TFrame")
        self.right_frame = ttk.Frame(self.main_pane, style="Side.TFrame")
        self.main_pane.add(self.left_frame, minsize=160, width=250)
        self.main_pane.add(self.center_frame, minsize=480)
        self.main_pane.add(self.right_frame, minsize=130, width=230)

        ttk.Label(self.left_frame, text="漫畫列表", style="Title.TLabel").pack(fill=tk.X, padx=8, pady=(8, 4))
        self.book_list = tk.Listbox(
            self.left_frame,
            bg="#0f172a",
            fg="#f8fafc",
            selectbackground="#2563eb",
            selectforeground="#ffffff",
            borderwidth=0,
            highlightthickness=0,
            activestyle="none",
            font=self.font_ui,
        )
        self.book_list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(8, 0), pady=(0, 8))
        self.book_scroll = ttk.Scrollbar(self.left_frame, command=self.book_list.yview)
        self.book_scroll.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 8), pady=(0, 8))
        self.book_list.configure(yscrollcommand=self.book_scroll.set)

        self.canvas = tk.Canvas(
            self.center_frame,
            bg="#111827",
            highlightthickness=0,
            borderwidth=0,
            xscrollincrement=10,
            yscrollincrement=10,
        )
        self.v_scroll = ttk.Scrollbar(self.center_frame, orient=tk.VERTICAL, command=self.canvas.yview)
        self.h_scroll = ttk.Scrollbar(self.center_frame, orient=tk.HORIZONTAL, command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=self._on_yview, xscrollcommand=self.h_scroll.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.v_scroll.grid(row=0, column=1, sticky="ns")
        self.h_scroll.grid(row=1, column=0, sticky="ew")
        self.center_frame.columnconfigure(0, weight=1)
        self.center_frame.rowconfigure(0, weight=1)

        ttk.Label(self.right_frame, text="頁面列表", style="Title.TLabel").pack(fill=tk.X, padx=8, pady=(8, 4))
        self.page_list = tk.Listbox(
            self.right_frame,
            bg="#0f172a",
            fg="#f8fafc",
            selectbackground="#16a34a",
            selectforeground="#ffffff",
            borderwidth=0,
            highlightthickness=0,
            activestyle="none",
            font=self.font_ui,
        )
        self.page_list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(8, 0), pady=(0, 8))
        self.page_scroll = ttk.Scrollbar(self.right_frame, command=self.page_list.yview)
        self.page_scroll.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 8), pady=(0, 8))
        self.page_list.configure(yscrollcommand=self.page_scroll.set)

        self.status_bar = ttk.Label(self.root, text="", style="Status.TLabel", anchor=tk.W)
        self.status_bar.pack(side=tk.BOTTOM, fill=tk.X)

    def _bind_events(self) -> None:
        self.book_list.bind("<<ListboxSelect>>", self.on_book_select)
        self.page_list.bind("<<ListboxSelect>>", self.on_page_select)
        self.canvas.bind("<Configure>", self.on_canvas_resize)
        self.canvas.bind("<Button-1>", self.on_canvas_click)
        self.canvas.bind("<Double-Button-1>", lambda _e: self.toggle_fullscreen())

        # Mouse wheel: Windows/macOS use MouseWheel, X11 uses Button-4/5.
        self.root.bind_all("<MouseWheel>", self.on_mousewheel)
        self.root.bind_all("<Shift-MouseWheel>", self.on_shift_mousewheel)
        self.root.bind_all("<Button-4>", lambda _e: self.scroll_units(-5))
        self.root.bind_all("<Button-5>", lambda _e: self.scroll_units(5))

        self.root.bind("<Control-o>", lambda _e: self.open_folder())
        self.root.bind("<F11>", lambda _e: self.toggle_fullscreen())
        self.root.bind("<Escape>", lambda _e: self.exit_fullscreen())
        self.root.bind("<space>", lambda _e: self.scroll_pages(1))
        self.root.bind("<Shift-space>", lambda _e: self.scroll_pages(-1))
        self.root.bind("<Down>", lambda _e: self.scroll_units(6))
        self.root.bind("<Up>", lambda _e: self.scroll_units(-6))
        self.root.bind("<Right>", lambda _e: self.next_page())
        self.root.bind("<Return>", lambda _e: self.next_page())
        self.root.bind("f", lambda _e: self.next_page())
        self.root.bind("F", lambda _e: self.next_page())
        self.root.bind("<Left>", lambda _e: self.prev_page())
        self.root.bind("d", lambda _e: self.prev_page())
        self.root.bind("D", lambda _e: self.prev_page())
        self.root.bind("<Home>", lambda _e: self.first_page())
        self.root.bind("<End>", lambda _e: self.last_page())
        self.root.bind("<Prior>", lambda _e: self.prev_book())  # PageUp
        self.root.bind("<Next>", lambda _e: self.next_book())   # PageDown
        self.root.bind("<Control-plus>", lambda _e: self.zoom_in())
        self.root.bind("<Control-equal>", lambda _e: self.zoom_in())
        self.root.bind("<Control-minus>", lambda _e: self.zoom_out())
        self.root.bind("<Control-0>", lambda _e: self.zoom_reset())
        self.root.bind("<Delete>", lambda _e: self.remove_current_book_from_list())

    # ---------------- Scanning ----------------

    def open_folder(self) -> None:
        folder = filedialog.askdirectory(title="選擇漫畫資料夾 / 或包含多本漫畫的父資料夾")
        if not folder:
            return
        self.current_folder = Path(folder)
        self.load_folder(self.current_folder)

    def reload_folder(self) -> None:
        if not self.current_folder:
            self.open_folder()
            return
        self.load_folder(self.current_folder)

    def load_folder(self, folder: Path) -> None:
        try:
            books = self.scan_books(folder)
        except Exception as exc:
            messagebox.showerror("讀取失敗", f"無法讀取資料夾：\n{folder}\n\n{exc}")
            return

        if not books:
            messagebox.showwarning(
                "沒有找到圖片",
                "此資料夾及其子資料夾內沒有找到 jpg / jpeg / png / webp 圖片。",
            )
            return

        self.books = books
        self.book_index = 0
        self.page_index = 0
        self.refresh_book_list()
        self.load_book(0)
        self._set_status(f"已載入 {len(self.books)} 本漫畫：{folder}")

    def scan_books(self, root_folder: Path) -> List[Book]:
        grouped: Dict[Path, List[Path]] = {}

        for current_root, dirnames, filenames in os.walk(root_folder):
            # Skip hidden folders, common cache/build folders.
            dirnames[:] = [
                d for d in dirnames
                if not d.startswith(".") and d.lower() not in {"__pycache__", "node_modules", "dist", "build"}
            ]

            current_path = Path(current_root)
            images = [
                current_path / filename
                for filename in filenames
                if Path(filename).suffix.lower() in SUPPORTED_EXTENSIONS
            ]
            if images:
                grouped[current_path] = sorted(images, key=lambda p: natural_key(p.name))

        books: List[Book] = []
        for folder, files in grouped.items():
            if folder == root_folder:
                title = folder.name
            else:
                title = str(folder.relative_to(root_folder))
            books.append(Book(title=title, folder=folder, files=files))

        books.sort(key=lambda b: natural_key(b.title))
        return books

    # ---------------- List handling ----------------

    def refresh_book_list(self) -> None:
        self.book_list.delete(0, tk.END)
        for book in self.books:
            self.book_list.insert(tk.END, f"{book.title}  ({book.page_count}P)")
        if self.books:
            self.book_list.selection_set(self.book_index)
            self.book_list.see(self.book_index)

    def refresh_page_list(self) -> None:
        self.page_list.delete(0, tk.END)
        book = self.current_book
        if not book:
            return
        for idx, path in enumerate(book.files, start=1):
            self.page_list.insert(tk.END, f"{idx:03d}. {path.name}")
        self.select_page_in_list()

    def select_page_in_list(self) -> None:
        book = self.current_book
        if not book:
            return
        self.page_list.selection_clear(0, tk.END)
        if 0 <= self.page_index < book.page_count:
            self.page_list.selection_set(self.page_index)
            self.page_list.see(self.page_index)

    @property
    def current_book(self) -> Optional[Book]:
        if 0 <= self.book_index < len(self.books):
            return self.books[self.book_index]
        return None

    def on_book_select(self, _event=None) -> None:
        selection = self.book_list.curselection()
        if not selection:
            return
        self.load_book(selection[0])

    def on_page_select(self, _event=None) -> None:
        selection = self.page_list.curselection()
        if not selection:
            return
        self.jump_to_page(selection[0])

    def load_book(self, index: int) -> None:
        if not self.books:
            return
        index = max(0, min(index, len(self.books) - 1))
        self.book_index = index
        self.page_index = 0
        self.book_list.selection_clear(0, tk.END)
        self.book_list.selection_set(index)
        self.book_list.see(index)
        self.refresh_page_list()
        self.schedule_render()
        book = self.current_book
        if book:
            self._set_status(f"{book.title}｜共 {book.page_count} 頁")

    def remove_current_book_from_list(self) -> None:
        if not self.books or not self.current_book:
            return
        title = self.current_book.title
        del self.books[self.book_index]
        if not self.books:
            self.book_index = -1
            self.page_index = 0
            self.canvas.delete("all")
            self.book_list.delete(0, tk.END)
            self.page_list.delete(0, tk.END)
            self._set_status(f"已從列表移除：{title}。硬碟檔案沒有被刪除。")
            return
        self.book_index = min(self.book_index, len(self.books) - 1)
        self.refresh_book_list()
        self.load_book(self.book_index)
        self._set_status(f"已從列表移除：{title}。硬碟檔案沒有被刪除。")

    # ---------------- Rendering ----------------

    def schedule_render(self) -> None:
        if self.render_job:
            self.root.after_cancel(self.render_job)
        if self.lazy_render_job:
            self.root.after_cancel(self.lazy_render_job)
            self.lazy_render_job = None
        self.render_job = self.root.after(80, self.render_current_book)

    def render_current_book(self) -> None:
        self.render_job = None
        book = self.current_book
        self.canvas.delete("all")
        self.canvas_images.clear()
        self.page_photo_cache.clear()
        self.rendered_items.clear()
        self.page_positions.clear()
        self.page_layouts.clear()
        if not book:
            self.canvas.configure(scrollregion=(0, 0, 0, 0))
            return

        if self.view_mode.get() == "單頁閱讀":
            self.render_single_page()
        else:
            self.render_continuous()

    def render_single_page(self) -> None:
        book = self.current_book
        if not book or not book.files:
            return
        self.page_index = max(0, min(self.page_index, book.page_count - 1))
        path = book.files[self.page_index]

        try:
            image = self.open_image(path)
            rendered = self.resize_image_for_view(image)
        except Exception as exc:
            self.draw_error(f"無法顯示圖片：\n{path.name}\n\n{exc}")
            return

        photo = ImageTk.PhotoImage(rendered)
        self.canvas_images.append(photo)
        canvas_width = max(self.canvas.winfo_width(), 1)
        x = max(0, (canvas_width - rendered.width) // 2)
        y = 12
        self.canvas.create_image(x, y, image=photo, anchor="nw")
        self.canvas.configure(scrollregion=(0, 0, max(canvas_width, rendered.width), rendered.height + 24))
        self.canvas.yview_moveto(0)
        self.canvas.xview_moveto(0)
        self.page_positions = [0]
        self.select_page_in_list()
        self.update_status_page()

    def render_continuous(self) -> None:
        """Build a lightweight page layout, then render only visible pages.

        The old implementation decoded and resized every image before the first
        page appeared. With 30+ high-resolution pages this caused a long pause.
        This version reads image headers for page sizes, creates cheap
        placeholders, and lazily decodes only the pages around the viewport.
        """
        book = self.current_book
        if not book:
            return

        self._set_status(f"正在建立頁面位置：{book.title}｜共 {book.page_count} 頁")
        self.root.update_idletasks()

        y = self.page_margin
        canvas_width = max(self.canvas.winfo_width(), 1)
        scroll_width = canvas_width
        errors = 0

        for idx, path in enumerate(book.files):
            try:
                width, height = self.read_image_size(path)
                target_width, target_height = self.calculate_display_size(width, height)
                x = max(0, (canvas_width - target_width) // 2)
                layout = PageLayout(y=y, width=target_width, height=target_height, x=x)
            except Exception as exc:
                errors += 1
                target_width = max(canvas_width - 24, 260)
                target_height = 90
                x = max(0, (canvas_width - target_width) // 2)
                layout = PageLayout(
                    y=y,
                    width=target_width,
                    height=target_height,
                    x=x,
                    error=f"{path.name}: {exc}",
                )

            self.page_layouts.append(layout)
            self.page_positions.append(y)
            scroll_width = max(scroll_width, layout.width)

            # Cheap placeholder. The real image is created later only when visible.
            if layout.error:
                self.canvas.create_text(
                    30,
                    y + 26,
                    anchor="nw",
                    text=f"第 {idx + 1} 頁無法讀取：{path.name}",
                    fill="#fca5a5",
                    font=self.font_bold,
                    tags=("placeholder", f"page-{idx}"),
                )
            else:
                self.canvas.create_rectangle(
                    layout.x,
                    layout.y,
                    layout.x + layout.width,
                    layout.y + layout.height,
                    outline="#243044",
                    fill="#0b1220",
                    tags=("placeholder", f"page-{idx}"),
                )
                self.canvas.create_text(
                    layout.x + 12,
                    layout.y + 8,
                    anchor="nw",
                    text=f"{idx + 1}",
                    fill="#94a3b8",
                    font=("Arial", 9, "bold"),
                    tags=("placeholder", f"page-{idx}"),
                )
            y += layout.height + self.page_gap

        total_height = max(y + self.page_margin, self.canvas.winfo_height())
        self.canvas.configure(scrollregion=(0, 0, scroll_width, total_height))
        self.canvas.xview_moveto(0)
        self.canvas.yview_moveto(0)
        self.page_index = 0
        self.select_page_in_list()
        self.update_status_page()
        self.schedule_visible_render()

        if errors:
            self._set_status(f"{book.title}｜已建立快速版面；{errors} 張圖片暫時無法讀取。")

    def schedule_visible_render(self) -> None:
        if self.lazy_render_job:
            self.root.after_cancel(self.lazy_render_job)
        self.lazy_render_job = self.root.after(20, self.render_visible_pages)

    def render_visible_pages(self) -> None:
        self.lazy_render_job = None
        if self.view_mode.get() != "連續閱讀" or not self.current_book or not self.page_layouts:
            return

        viewport_height = max(self.canvas.winfo_height(), 1)
        top = self.canvas.canvasy(0)
        bottom = top + viewport_height
        preload = viewport_height * self.preload_viewports
        visible_top = max(0, top - preload)
        visible_bottom = bottom + preload

        needed: Set[int] = set()
        for idx, layout in enumerate(self.page_layouts):
            if layout.y > visible_bottom:
                break
            if layout.y + layout.height >= visible_top:
                needed.add(idx)

        # Release pages that are far away. This avoids memory growing with long books.
        for idx in list(self.rendered_items):
            if idx not in needed:
                self.canvas.delete(self.rendered_items.pop(idx))
                self.page_photo_cache.pop(idx, None)

        # Decode only the pages in/near the viewport. Limit each batch slightly so
        # scrolling remains responsive even with very large images.
        rendered_this_batch = 0
        for idx in sorted(needed):
            if idx in self.rendered_items:
                continue
            if rendered_this_batch >= 4:
                self.schedule_visible_render()
                break
            self.render_one_continuous_page(idx)
            rendered_this_batch += 1

    def render_one_continuous_page(self, idx: int) -> None:
        book = self.current_book
        if not book or idx < 0 or idx >= len(book.files) or idx >= len(self.page_layouts):
            return
        layout = self.page_layouts[idx]
        if layout.error:
            return

        path = book.files[idx]
        try:
            image = self.open_image(path)
            rendered = self.resize_image_for_view(image)
            photo = ImageTk.PhotoImage(rendered)
            self.page_photo_cache[idx] = photo
            item = self.canvas.create_image(layout.x, layout.y, image=photo, anchor="nw")
            self.rendered_items[idx] = item
            self.canvas.tag_raise(item)
        except Exception as exc:
            layout.error = f"{path.name}: {exc}"
            self.canvas.create_text(
                30,
                layout.y + 26,
                anchor="nw",
                text=f"第 {idx + 1} 頁無法顯示：{path.name}",
                fill="#fca5a5",
                font=self.font_bold,
            )

    def read_image_size(self, path: Path) -> Tuple[int, int]:
        """Read image dimensions from headers without fully decoding pixels."""
        with Image.open(path) as img:
            width, height = img.size
            try:
                orientation = img.getexif().get(274)
            except Exception:
                orientation = None
            if orientation in {5, 6, 7, 8}:
                width, height = height, width
        return width, height

    def calculate_display_size(self, width: int, height: int) -> Tuple[int, int]:
        if width <= 0 or height <= 0:
            raise ValueError("圖片尺寸不正確")

        canvas_width = max(self.canvas.winfo_width() - 24, 1)
        zoom = max(0.1, min(self.zoom.get(), 5.0))

        if self.fit_width.get():
            target_width = int(canvas_width * zoom)
        else:
            target_width = int(width * zoom)

        target_width = max(20, target_width)
        scale = target_width / width
        target_height = max(20, int(height * scale))
        return target_width, target_height

    def open_image(self, path: Path) -> Image.Image:
        with Image.open(path) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGBA")
            else:
                img = img.copy()
        return img

    def resize_image_for_view(self, image: Image.Image) -> Image.Image:
        target_width, target_height = self.calculate_display_size(image.width, image.height)

        # Avoid unnecessary resizing where possible.
        if target_width == image.width and target_height == image.height:
            return image

        resample = Image.Resampling.LANCZOS if self.keep_sharp.get() else Image.Resampling.BILINEAR
        return image.resize((target_width, target_height), resample)

    def draw_error(self, text: str) -> None:
        self.canvas.delete("all")
        self.canvas.create_text(
            30,
            30,
            anchor="nw",
            text=text,
            fill="#fca5a5",
            font=self.font_bold,
            width=max(self.canvas.winfo_width() - 60, 200),
        )
        self.canvas.configure(scrollregion=(0, 0, self.canvas.winfo_width(), self.canvas.winfo_height()))

    # ---------------- Navigation ----------------

    def change_view_mode(self) -> None:
        self.schedule_render()

    def on_canvas_resize(self, _event=None) -> None:
        width = max(self.canvas.winfo_width(), 1)
        if abs(width - self.last_canvas_width) < 8:
            return
        self.last_canvas_width = width
        if self.resize_job:
            self.root.after_cancel(self.resize_job)
        self.resize_job = self.root.after(250, self.schedule_render)

    def _on_yview(self, first: str, last: str) -> None:
        self.v_scroll.set(first, last)
        if self.view_mode.get() == "連續閱讀":
            self.update_current_page_by_scroll()
            self.schedule_visible_render()

    def update_current_page_by_scroll(self) -> None:
        if not self.page_positions:
            return
        top = self.canvas.canvasy(0)
        current = 0
        for idx, y in enumerate(self.page_positions):
            if y <= top + 60:
                current = idx
            else:
                break
        if current != self.page_index:
            self.page_index = current
            self.select_page_in_list()
            self.update_status_page()

    def jump_to_page(self, index: int) -> None:
        book = self.current_book
        if not book:
            return
        self.page_index = max(0, min(index, book.page_count - 1))
        if self.view_mode.get() == "單頁閱讀":
            self.schedule_render()
            return
        if self.page_index < len(self.page_positions):
            region = self.canvas.cget("scrollregion")
            parts = [float(part) for part in str(region).split()] if region else []
            total_height = max(parts[3] - parts[1], 1) if len(parts) == 4 else 1
            y = self.page_positions[self.page_index]
            self.canvas.yview_moveto(max(0, y / total_height))
            self.select_page_in_list()
            self.update_status_page()
            self.schedule_visible_render()

    def first_page(self) -> None:
        self.jump_to_page(0)

    def last_page(self) -> None:
        book = self.current_book
        if book:
            self.jump_to_page(book.page_count - 1)

    def next_page(self) -> None:
        book = self.current_book
        if not book:
            return
        if self.page_index < book.page_count - 1:
            self.jump_to_page(self.page_index + 1)
        else:
            self.next_book()

    def prev_page(self) -> None:
        book = self.current_book
        if not book:
            return
        if self.page_index > 0:
            self.jump_to_page(self.page_index - 1)
        else:
            self.prev_book()
            book = self.current_book
            if book:
                self.jump_to_page(book.page_count - 1)

    def next_book(self) -> None:
        if not self.books:
            return
        self.load_book((self.book_index + 1) % len(self.books))

    def prev_book(self) -> None:
        if not self.books:
            return
        self.load_book((self.book_index - 1) % len(self.books))

    def scroll_units(self, amount: int) -> None:
        self.canvas.yview_scroll(amount, "units")

    def scroll_pages(self, amount: int) -> None:
        if self.view_mode.get() == "單頁閱讀":
            if amount > 0:
                self.next_page()
            else:
                self.prev_page()
            return
        self.canvas.yview_scroll(amount, "pages")

    def on_canvas_click(self, event) -> None:
        if self.view_mode.get() == "單頁閱讀":
            if event.x >= self.canvas.winfo_width() / 2:
                self.next_page()
            else:
                self.prev_page()
        else:
            if event.x >= self.canvas.winfo_width() / 2:
                self.scroll_pages(1)
            else:
                self.scroll_pages(-1)

    def on_mousewheel(self, event) -> None:
        if event.state & 0x0004:  # Ctrl pressed on Windows/Linux
            if event.delta > 0:
                self.zoom_in()
            else:
                self.zoom_out()
            return
        units = -1 * int(event.delta / 120) * 5 if event.delta else 0
        if units:
            self.scroll_units(units)

    def on_shift_mousewheel(self, event) -> None:
        amount = -1 * int(event.delta / 120) * 5 if event.delta else 0
        if amount:
            self.canvas.xview_scroll(amount, "units")

    # ---------------- Zoom / fullscreen / help ----------------

    def zoom_in(self) -> None:
        self.zoom.set(round(min(self.zoom.get() + 0.1, 5.0), 2))
        self.schedule_render()

    def zoom_out(self) -> None:
        self.zoom.set(round(max(self.zoom.get() - 0.1, 0.1), 2))
        self.schedule_render()

    def zoom_reset(self) -> None:
        self.zoom.set(1.0)
        self.schedule_render()

    def toggle_fullscreen(self) -> None:
        self.is_fullscreen = not self.is_fullscreen
        self.root.attributes("-fullscreen", self.is_fullscreen)

    def exit_fullscreen(self) -> None:
        if self.is_fullscreen:
            self.is_fullscreen = False
            self.root.attributes("-fullscreen", False)

    def show_help(self) -> None:
        messagebox.showinfo(
            "快捷鍵",
            "Ctrl + O：開啟資料夾\n"
            "Space / ↓：向後滾動\n"
            "Shift + Space / ↑：向前滾動\n"
            "F / Enter / →：下一頁\n"
            "D / ←：上一頁\n"
            "Home / End：第一頁 / 最後一頁\n"
            "PageDown / PageUp：下一本 / 上一本\n"
            "Ctrl + 滑鼠滾輪：縮放\n"
            "Ctrl + +/-/0：縮放 / 重設\n"
            "F11：全螢幕\n"
            "Esc：離開全螢幕\n"
            "Delete：只從列表移除目前漫畫，不會刪除硬碟檔案\n\n"
            "使用方式：選擇一本漫畫的資料夾，或選擇包含多個子資料夾的父資料夾。"
        )

    def update_status_page(self) -> None:
        book = self.current_book
        if not book:
            return
        mode = self.view_mode.get()
        fit = "適合寬度" if self.fit_width.get() else "原圖比例"
        self._set_status(
            f"{book.title}｜第 {self.page_index + 1}/{book.page_count} 頁｜{mode}｜{fit}｜縮放 {int(self.zoom.get() * 100)}%"
        )

    def _set_status(self, text: str) -> None:
        self.status_bar.configure(text="  " + text)


def main() -> None:
    # Help Windows handle high-DPI screens better.
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    root = tk.Tk()
    app = MangaReaderApp(root)

    def report_callback_exception(exc, val, tb):
        error_text = "".join(traceback.format_exception(exc, val, tb))
        messagebox.showerror("程式錯誤", error_text)

    root.report_callback_exception = report_callback_exception
    root.mainloop()


if __name__ == "__main__":
    main()
