"""
Company Instagram & Contact Finder
-----------------------------------
Load an Excel file of companies -> tick which rows and which fields to
scrape -> Start. A visible Chrome window drives the Instagram/search steps;
if a captcha/verification wall pops up, the script auto-pauses, tells you
in the log, and waits for you to click Resume after solving it by hand in
that same window. A plain Instagram login wall (not a captcha) does NOT
pause the run - see README for why.

Also handles: resuming interrupted runs (skips rows that already have
data unless "Force Refresh" is ticked), periodic autosave, a background
internet-connectivity monitor that pauses (not crashes) on disconnect,
and a structured per-row log file plus an end-of-run summary report.
"""

import concurrent.futures
import gc
import os
import queue
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import filedialog, messagebox, ttk

import scraper.browser as browser_module
from scraper.browser import make_driver, human_delay
from scraper.config import CONFIG
from scraper.contact import get_contact_info
from scraper.excel_io import load_excel, save_excel, COLUMNS
from scraper.instagram import visit_profile
from scraper.matching import normalize_domain
from scraper.pipeline import find_and_verify_instagram
from scraper.structured_log import StructuredLogger
from scraper.utils import is_online, reset_domain_failures

SPEED_PRESETS = {
    "Safe (recommended)": 1.0,
    "Balanced": 0.5,
    "Fast (higher block risk)": 0.2,
}

DISPLAY_COLUMNS = COLUMNS  # what's shown in the table; same as saved columns


class ScraperApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Company Instagram & Contact Finder")
        self.geometry("1180x680")

        self.rows = []          # list of dicts, one per company
        self.row_vars = []      # bool per row (selected?)
        self.file_path = None

        self.worker_thread = None
        self.stop_event = threading.Event()
        self.pause_event = threading.Event()      # captcha pause
        self.pause_event.set()
        self.network_pause_event = threading.Event()  # connectivity pause
        self.network_pause_event.set()
        self.connectivity_thread = None
        self.connectivity_stop = threading.Event()

        self.log_queue = queue.Queue()
        self.struct_logger = None
        self.save_lock = threading.Lock()  # prevents two threads (autosave + connectivity
                                            # monitor) writing the same file at once

        self._build_ui()
        self.after(200, self._drain_log_queue)

    # ---------------- UI layout ----------------
    def _build_ui(self):
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")

        ttk.Button(top, text="Load Excel...", command=self.load_file).pack(side="left")
        self.file_label = ttk.Label(top, text="No file loaded")
        self.file_label.pack(side="left", padx=10)

        ttk.Button(top, text="Log into Instagram...", command=self.open_login_browser).pack(side="left", padx=10)

        ttk.Button(top, text="Select All", command=lambda: self._set_all_rows(True)).pack(side="right")
        ttk.Button(top, text="Deselect All", command=lambda: self._set_all_rows(False)).pack(side="right", padx=5)

        # Task checkboxes
        tasks = ttk.LabelFrame(self, text="What to scrape", padding=8)
        tasks.pack(fill="x", padx=8, pady=4)

        self.var_instagram = tk.BooleanVar(value=True)
        self.var_followers = tk.BooleanVar(value=True)
        self.var_contact = tk.BooleanVar(value=True)
        self.var_mobile = tk.BooleanVar(value=True)
        self.var_force_refresh = tk.BooleanVar(value=False)

        ttk.Checkbutton(tasks, text="Find Instagram URL", variable=self.var_instagram).pack(side="left", padx=6)
        ttk.Checkbutton(tasks, text="Get Follower Count", variable=self.var_followers).pack(side="left", padx=6)
        ttk.Checkbutton(tasks, text="Get Contact Number", variable=self.var_contact).pack(side="left", padx=6)
        ttk.Checkbutton(tasks, text="Get Mobile Number", variable=self.var_mobile).pack(side="left", padx=6)
        ttk.Checkbutton(tasks, text="Force Refresh (re-scrape rows that already have data)",
                         variable=self.var_force_refresh).pack(side="left", padx=6)

        self.var_check_posts = tk.BooleanVar(value=False)
        ttk.Checkbutton(tasks, text="Check post captions (slower, needs Instagram login)",
                         variable=self.var_check_posts, command=self._on_check_posts_toggle).pack(side="left", padx=6)

        self.var_india_only = tk.BooleanVar(value=False)
        ttk.Checkbutton(tasks, text="India-only businesses", variable=self.var_india_only,
                         command=self._on_india_only_toggle).pack(side="left", padx=6)

        self.var_website_only = tk.BooleanVar(value=False)
        ttk.Checkbutton(tasks, text="Only take Instagram from website (no search fallback)",
                         variable=self.var_website_only, command=self._on_website_only_toggle).pack(side="left", padx=6)

        ttk.Label(tasks, text="   Speed:").pack(side="left", padx=(20, 4))
        self.var_speed = tk.StringVar(value="Safe (recommended)")
        speed_menu = ttk.OptionMenu(tasks, self.var_speed, self.var_speed.get(),
                                     *SPEED_PRESETS.keys(), command=self._on_speed_change)
        speed_menu.pack(side="left")

        # Table of rows
        table_frame = ttk.Frame(self)
        table_frame.pack(fill="both", expand=True, padx=8, pady=4)

        columns = ("sel",) + tuple(DISPLAY_COLUMNS)
        self.tree = ttk.Treeview(table_frame, columns=columns, show="headings", selectmode="none")
        self.tree.heading("sel", text="✓")
        self.tree.column("sel", width=30, anchor="center")
        for col in DISPLAY_COLUMNS:
            self.tree.heading(col, text=col)
            self.tree.column(col, width=120, anchor="w")
        self.tree.pack(side="left", fill="both", expand=True)

        vsb = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        vsb.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=vsb.set)

        self.tree.bind("<Button-1>", self._on_tree_click)

        # Status line: counters + ETA
        status = ttk.Frame(self, padding=(8, 0))
        status.pack(fill="x")
        self.status_label = ttk.Label(status, text="Processed: 0 | Success: 0 | Failed: 0 | ETA: -")
        self.status_label.pack(side="left")

        # Controls
        controls = ttk.Frame(self, padding=8)
        controls.pack(fill="x")

        self.start_btn = ttk.Button(controls, text="Start Scraping", command=self.start_scraping)
        self.start_btn.pack(side="left")

        self.resume_btn = ttk.Button(controls, text="Resume (captcha solved)", command=self.resume, state="disabled")
        self.resume_btn.pack(side="left", padx=6)

        self.stop_btn = ttk.Button(controls, text="Stop", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left")

        ttk.Button(controls, text="Save As...", command=self.save_file).pack(side="right")

        self.progress = ttk.Progressbar(controls, length=250, mode="determinate")
        self.progress.pack(side="right", padx=10)

        # Log box
        log_frame = ttk.LabelFrame(self, text="Log", padding=4)
        log_frame.pack(fill="both", expand=False, padx=8, pady=4)
        self.log_text = tk.Text(log_frame, height=10, state="disabled")
        self.log_text.pack(fill="both", expand=True)

    def _on_speed_change(self, value):
        browser_module.DELAY_MULTIPLIER = SPEED_PRESETS[value]
        self.log(f"Speed set to '{value}' (delay x{SPEED_PRESETS[value]})")

    def _on_check_posts_toggle(self):
        CONFIG.check_post_captions = self.var_check_posts.get()
        if CONFIG.check_post_captions:
            self.log("Post caption checking ON - make sure you're logged into Instagram "
                     "(button above) or this will mostly come back empty. This adds "
                     f"{CONFIG.max_post_captions} extra page loads per account, so it's slower.")
        else:
            self.log("Post caption checking OFF.")

    def _on_india_only_toggle(self):
        CONFIG.india_only = self.var_india_only.get()
        if CONFIG.india_only:
            self.log("India-only filter ON - candidates with clear signs of being a "
                     "non-Indian business (mentions of USA, UK, etc.) will be penalized, "
                     "and Indian markers (.in domain, India/city mentions, +91) get a small boost.")
        else:
            self.log("India-only filter OFF.")

    def _on_website_only_toggle(self):
        CONFIG.website_only_discovery = self.var_website_only.get()
        if CONFIG.website_only_discovery:
            self.log("Website-only mode ON - will only accept an Instagram link found on the "
                     "company's own website. No DuckDuckGo search fallback, so many more rows "
                     "will come back blank, but every match found is backed by the company's own site.")
        else:
            self.log("Website-only mode OFF - search fallback restored.")

    def open_login_browser(self):
        def worker():
            self.log("Opening a browser window for Instagram login...")
            self.log("Log in there, then just close that Chrome window when done - "
                     "the login will be remembered for future scraping runs.")
            try:
                driver = make_driver(headless=False)
                driver.get("https://www.instagram.com/accounts/login/")
            except Exception as e:
                self.log(f"Failed to open browser: {e}")
        threading.Thread(target=worker, daemon=True).start()

    # ---------------- File handling ----------------
    def load_file(self):
        path = filedialog.askopenfilename(filetypes=[("Excel files", "*.xlsx")])
        if not path:
            return
        try:
            self.rows = load_excel(path)
        except Exception as e:
            messagebox.showerror("Error loading file", str(e))
            return

        self.file_path = path
        self.file_label.config(text=path.split("/")[-1].split("\\")[-1])
        self._refresh_table()
        self.log(f"Loaded {len(self.rows)} companies from {path}")

    def save_file(self, path: str = None, silent: bool = False):
        if not self.rows:
            if not silent:
                messagebox.showinfo("Nothing to save", "Load a file first.")
            return
        if path is None:
            path = filedialog.asksaveasfilename(defaultextension=".xlsx",
                                                 filetypes=[("Excel files", "*.xlsx")])
            if not path:
                return
        try:
            with self.save_lock:
                save_excel(path, self.rows)
        except PermissionError:
            # Very common cause of "corrupted" saves: the file is open in
            # Excel right now, which locks it. Tell the user plainly
            # instead of silently failing or half-writing.
            self.log(f"    Could not save to {path} - it looks like it's open in "
                     f"Excel right now. Close it there and try again.")
            return
        except Exception as e:
            self.log(f"    Save failed: {e}")
            return
        if not silent:
            self.log(f"Saved results to {path}")

    def _refresh_table(self):
        self.tree.delete(*self.tree.get_children())
        self.row_vars = [True] * len(self.rows)
        for i, row in enumerate(self.rows):
            values = ("☑",) + tuple(row.get(c, "") for c in DISPLAY_COLUMNS)
            self.tree.insert("", "end", iid=str(i), values=values)

    def _on_tree_click(self, event):
        region = self.tree.identify("region", event.x, event.y)
        if region != "cell":
            return
        row_id = self.tree.identify_row(event.y)
        if row_id:
            # Clicking anywhere on the row toggles it - much easier to
            # hit than the old requirement of clicking exactly the
            # narrow checkbox column.
            idx = int(row_id)
            self.row_vars[idx] = not self.row_vars[idx]
            mark = "☑" if self.row_vars[idx] else "☐"
            self.tree.set(row_id, "sel", mark)

    def _set_all_rows(self, value: bool):
        for i in range(len(self.row_vars)):
            self.row_vars[i] = value
            self.tree.set(str(i), "sel", "☑" if value else "☐")

    # ---------------- Logging ----------------
    def log(self, msg: str):
        self.log_queue.put(msg)

    def _drain_log_queue(self):
        while not self.log_queue.empty():
            msg = self.log_queue.get_nowait()
            self.log_text.config(state="normal")
            self.log_text.insert("end", msg + "\n")
            self.log_text.see("end")
            self.log_text.config(state="disabled")
        self.after(200, self._drain_log_queue)

    # ---------------- Scraping control ----------------
    def start_scraping(self):
        if not self.rows:
            messagebox.showinfo("No data", "Load an Excel file first.")
            return
        if self.worker_thread and self.worker_thread.is_alive():
            return

        self.stop_event.clear()
        self.pause_event.set()
        self.network_pause_event.set()
        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")

        log_path = self._log_file_path()
        self.struct_logger = StructuredLogger(log_path)
        self.log(f"Structured log: {log_path}")

        self.connectivity_stop.clear()
        self.connectivity_thread = threading.Thread(target=self._monitor_connectivity, daemon=True)
        self.connectivity_thread.start()

        self.worker_thread = threading.Thread(target=self._run_scrape, daemon=True)
        self.worker_thread.start()

    def _log_file_path(self) -> str:
        base_dir = os.path.dirname(self.file_path) if self.file_path else os.getcwd()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return os.path.join(base_dir, f"scrape_log_{stamp}.jsonl")

    def _autosave_path(self) -> str:
        base_dir = os.path.dirname(self.file_path) if self.file_path else os.getcwd()
        return os.path.join(base_dir, "autosave.xlsx")

    def stop(self):
        self.stop_event.set()
        self.pause_event.set()          # unblock captcha pause if active
        self.network_pause_event.set()  # unblock network pause if active
        self.stop_btn.config(state="disabled")
        self.start_btn.config(state="normal")
        self.log("Stopping after current row...")

    def resume(self):
        self.pause_event.set()
        self.resume_btn.config(state="disabled")
        self.log("Resumed.")

    def _pause_for_captcha(self, where: str):
        self.log(f"⚠ Captcha / verification wall detected during: {where}")
        self.log("A browser window is open — please solve it there, then click 'Resume'.")
        self.pause_event.clear()
        self.resume_btn.config(state="normal")
        self.pause_event.wait()  # blocks worker thread until resume() is called

    # ---------------- Connectivity monitor ----------------
    def _monitor_connectivity(self):
        was_online = True
        while not self.connectivity_stop.is_set():
            online = is_online()
            if was_online and not online:
                self.log(f"[{datetime.now().isoformat(timespec='seconds')}] "
                         f"Internet connection lost. Waiting for reconnection...")
                self.network_pause_event.clear()
                self.save_file(self._autosave_path(), silent=True)
            elif not was_online and online:
                self.log(f"[{datetime.now().isoformat(timespec='seconds')}] "
                         f"Connection restored. Resuming...")
                self.network_pause_event.set()
            was_online = online
            time.sleep(CONFIG.connectivity_check_interval)

    def _wait_for_network(self):
        self.network_pause_event.wait()

    # ---------------- Worker ----------------
    def _run_scrape(self):
        do_insta = self.var_instagram.get()
        do_followers = self.var_followers.get()
        do_contact = self.var_contact.get()
        do_mobile = self.var_mobile.get()
        force_refresh = self.var_force_refresh.get()

        need_browser = do_insta or do_followers
        driver = None
        if need_browser:
            self.log("Opening browser window...")
            try:
                driver = make_driver(headless=False)
            except Exception as e:
                self.log(f"Failed to start browser: {e}")
                self._finish()
                return

        selected_indices = [i for i, v in enumerate(self.row_vars) if v]
        total = len(selected_indices)
        self.progress["maximum"] = total
        self.progress["value"] = 0

        success_count = 0
        failed_count = 0
        run_start = time.time()

        # Cache of website -> full result dict, so if the same website
        # appears on more than one row (duplicate/near-duplicate company
        # entries), it's only actually scraped once. Bounded so it can't
        # grow unbounded across a 10,000+ row run.
        website_result_cache = {}

        # Contact/mobile scraping is plain HTTP to each company's own site -
        # unrelated to Instagram/DuckDuckGo, so it's safe to run in parallel
        # in the background instead of serialized inside the slow browser loop.
        contact_executor = None
        if do_contact or do_mobile:
            contact_executor = concurrent.futures.ThreadPoolExecutor(
                max_workers=CONFIG.contact_scrape_workers
            )
            for idx in selected_indices:
                row = self.rows[idx]
                already_done = row.get("email") or row.get("contact_number") or row.get("mobile_number")
                if already_done and not force_refresh:
                    self.struct_logger.note_duplicate_skipped()
                    continue
                contact_executor.submit(self._scrape_contact_row, idx, do_contact, do_mobile)

        for count, idx in enumerate(selected_indices, start=1):
            if self.stop_event.is_set():
                break
            self._wait_for_network()
            if self.stop_event.is_set():
                break

            row = self.rows[idx]
            name = row.get("company_name", "")
            website = row.get("website", "")
            self.log(f"[{count}/{total}] {name}")

            already_have = row.get("instagram_url") and row.get("followers_count")
            if already_have and not force_refresh:
                self.log("    already scraped - skipping (tick Force Refresh to redo)")
                self.struct_logger.note_duplicate_skipped()
                self.progress["value"] = count
                self._refresh_row(idx)
                continue

            row_start = time.time()
            result = None
            try:
                if (do_insta or do_followers) and not row.get("instagram_url"):
                    cache_key = normalize_domain(website) if website else None
                    if cache_key and cache_key in website_result_cache:
                        result = website_result_cache[cache_key]
                        self.log(f"    (reusing result already found for {cache_key} on an earlier row)")
                    else:
                        result = find_and_verify_instagram(driver, name, website, log=self.log)
                        if result["blocked"]:
                            self._pause_for_captcha(f"searching for {name}")
                            if self.stop_event.is_set():
                                break
                            result = find_and_verify_instagram(driver, name, website, log=self.log)
                        if cache_key and result["instagram_url"]:
                            if len(website_result_cache) >= CONFIG.website_cache_max_entries:
                                website_result_cache.clear()
                            website_result_cache[cache_key] = result

                    if result["instagram_url"] and do_insta:
                        row["instagram_url"] = result["instagram_url"]
                        self.log(f"    instagram: {result['instagram_url']} "
                                 f"(confidence {result['confidence']}/100, via {result['verification_method']})")
                    elif do_insta:
                        self.log(f"    instagram: not found / no confident match (status: {result['status']})")

                    if do_followers:
                        if result["followers"] is not None:
                            row["followers_count"] = result["followers"]
                            self.log(f"    followers: {result['followers']}")
                        if result["following"] is not None:
                            row["following_count"] = result["following"]
                        if result["posts"] is not None:
                            row["posts_count"] = result["posts"]
                        if result["bio"]:
                            row["bio"] = result["bio"]
                        if result.get("post_captions"):
                            row["post_captions"] = result["post_captions"]
                        if result["verified"] is not None:
                            row["verified"] = result["verified"]
                        if result["category"]:
                            row["category"] = result["category"]

                    row["confidence"] = result["confidence"]
                    row["needs_review"] = "REVIEW" if result.get("needs_review") else ""
                    if result.get("needs_review"):
                        self.log("    ⚑ tagged for manual review (borderline confidence, "
                                 "login wall, high follower count, or industry/location mismatch)")
                    row["match_reasons"] = "; ".join(result["reasons"])
                    row["verification_method"] = result["verification_method"]
                    row["status"] = result["status"]
                    row["last_updated"] = datetime.now().isoformat(timespec="seconds")
                    human_delay()

                elif do_followers and row.get("instagram_url"):
                    # Already have a URL (e.g. from the spreadsheet) - just
                    # need the follower/following/post counts.
                    info = visit_profile(driver, row["instagram_url"], log=self.log)
                    if info["blocked"]:
                        self._pause_for_captcha(f"opening profile for {name}")
                        if self.stop_event.is_set():
                            break
                        info = visit_profile(driver, row["instagram_url"], log=self.log)
                    if info["followers"] is not None:
                        row["followers_count"] = info["followers"]
                        self.log(f"    followers: {info['followers']}")
                    if info["following"] is not None:
                        row["following_count"] = info["following"]
                    if info["posts"] is not None:
                        row["posts_count"] = info["posts"]
                    if info["bio"]:
                        row["bio"] = info["bio"]
                    row["last_updated"] = datetime.now().isoformat(timespec="seconds")
                    human_delay()

            except Exception as e:
                self.log(f"    error on {name}: {e}")
                row["status"] = f"error: {e}"

            if self.struct_logger:
                self.struct_logger.log_row(
                    company=name, website=website,
                    search_method=(result or {}).get("search_method", "n/a"),
                    candidates=(result or {}).get("candidates_tried", []),
                    selected_account=row.get("instagram_url") or None,
                    confidence=(result or {}).get("confidence"),
                    status=row.get("status", "n/a"),
                    runtime_seconds=time.time() - row_start,
                )

            if row.get("instagram_url"):
                success_count += 1
            else:
                failed_count += 1

            self.progress["value"] = count
            self._refresh_row(idx)
            self._update_status_line(count, total, success_count, failed_count, run_start)

            if count % CONFIG.autosave_every_n_rows == 0:
                self.save_file(self._autosave_path(), silent=True)
                self.log(f"    (autosaved progress after {count} rows)")

            if count % CONFIG.gc_every_n_rows == 0:
                gc.collect()

            if driver and count % CONFIG.browser_recycle_every_n_rows == 0 and count < total:
                self.log(f"    (recycling browser session after {count} rows to keep memory in check...)")
                try:
                    driver.quit()
                except Exception:
                    pass
                try:
                    driver = make_driver(headless=False)
                except Exception as e:
                    self.log(f"    Failed to reopen browser after recycling: {e}")
                    break
                reset_domain_failures()

        if driver:
            try:
                driver.quit()
            except Exception:
                pass

        if contact_executor:
            self.log("Waiting for contact/mobile lookups to finish in the background...")
            contact_executor.shutdown(wait=True, cancel_futures=self.stop_event.is_set())
            for idx in selected_indices:
                self._refresh_row(idx)

        self.connectivity_stop.set()

        if self.struct_logger:
            report = self.struct_logger.build_report()
            self.log("\n" + report)
            report_path = self._log_file_path().replace(".jsonl", "_report.txt")
            try:
                with open(report_path, "w", encoding="utf-8") as f:
                    f.write(report)
                self.log(f"Report saved to {report_path}")
            except Exception as e:
                self.log(f"Could not save report file: {e}")
            self.struct_logger.close()

        self.log("Done." if not self.stop_event.is_set() else "Stopped.")
        self._finish()

    def _update_status_line(self, count, total, success, failed, run_start):
        elapsed = time.time() - run_start
        avg_per_row = elapsed / count if count else 0
        remaining = total - count
        eta_seconds = avg_per_row * remaining
        eta_str = f"{eta_seconds/60:.1f} min" if eta_seconds > 0 else "almost done"
        self.status_label.config(
            text=f"Processed: {count}/{total} | Success: {success} | Failed: {failed} | ETA: {eta_str}"
        )

    def _scrape_contact_row(self, idx: int, do_contact: bool, do_mobile: bool):
        row = self.rows[idx]
        name = row.get("company_name", "")
        website = row.get("website", "")
        if not website:
            return
        try:
            info = get_contact_info(website)
            if do_contact and info.get("contact_number"):
                row["contact_number"] = info["contact_number"]
            if do_mobile and info.get("mobile_number"):
                row["mobile_number"] = info["mobile_number"]
            if info.get("email"):
                row["email"] = info["email"]
            if info.get("whatsapp_number"):
                row["whatsapp_number"] = info["whatsapp_number"]
            self.log(f"    [contact] {name}: "
                     f"contact={row.get('contact_number') or '-'} "
                     f"mobile={row.get('mobile_number') or '-'} "
                     f"email={row.get('email') or '-'}")
        except Exception as e:
            self.log(f"    [contact] error on {name}: {e}")

    def _refresh_row(self, idx: int):
        row = self.rows[idx]
        mark = "☑" if self.row_vars[idx] else "☐"
        self.tree.item(str(idx), values=(mark,) + tuple(row.get(c, "") for c in DISPLAY_COLUMNS))

    def _finish(self):
        self.start_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        self.resume_btn.config(state="disabled")


if __name__ == "__main__":
    app = ScraperApp()
    app.mainloop()
