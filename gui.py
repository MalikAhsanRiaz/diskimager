"""DiskImager GUI - pick a source, pick a destination, press IMAGE.

Black/red theme, no commands needed. The source is only ever read,
never written to. Hashes are worked out while imaging and saved in a
manifest next to the image, same as the command line version.
"""
import os
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from imager import __version__, create_image, parse_size, verify_image


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("DiskImager %s - Disk Imaging" % __version__)
        self.geometry("680x560")
        self.configure(bg="#0a0a0f")
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("red.Horizontal.TProgressbar",
                        troughcolor="#12121a", background="#c1121f")

        tk.Label(self, text="DiskImager", font=("Segoe UI", 26, "bold"),
                 fg="#ff2e4d", bg="#0a0a0f").pack(pady=(16, 2))
        tk.Label(self, text="Raw disk image + SHA-256/MD5 hashes. "
                            "Source is read-only, never written to.",
                 fg="#cccccc", bg="#0a0a0f").pack()

        self.src = tk.StringVar()
        self.dst = tk.StringVar(value=os.path.join(os.getcwd(), "disk.img"))
        self._row("Source file/drive:", self.src, self._pick_source)
        self._row("Save image as:", self.dst, self._pick_dest)

        opts = tk.Frame(self, bg="#0a0a0f")
        opts.pack(fill="x", padx=16, pady=6)
        self.sha_var = tk.BooleanVar(value=True)
        self.md5_var = tk.BooleanVar(value=True)
        for text, var in (("SHA-256", self.sha_var), ("MD5", self.md5_var)):
            tk.Checkbutton(opts, text=text, variable=var, fg="#eeeeee",
                           bg="#0a0a0f", selectcolor="#12121a",
                           activebackground="#0a0a0f",
                           activeforeground="#ff2e4d").pack(side="left", padx=4)
        tk.Label(opts, text="Block:", fg="#eeeeee",
                 bg="#0a0a0f").pack(side="left", padx=(14, 4))
        self.block_var = tk.StringVar(value="1MB")
        ttk.Combobox(opts, textvariable=self.block_var, width=8,
                     values=["64KB", "256KB", "512KB", "1MB", "4MB"]
                     ).pack(side="left")
        tk.Label(opts, text="Split (blank = one file):", fg="#eeeeee",
                 bg="#0a0a0f").pack(side="left", padx=(14, 4))
        self.split_var = tk.StringVar()
        tk.Entry(opts, textvariable=self.split_var, width=9).pack(side="left")

        buttons = tk.Frame(self, bg="#0a0a0f")
        buttons.pack(pady=14)
        self.image_btn = tk.Button(
            buttons, text="▶  CREATE IMAGE", font=("Segoe UI", 14, "bold"),
            bg="#c1121f", fg="white", activebackground="#ff2e4d",
            command=self.start_imaging)
        self.image_btn.pack(side="left", ipadx=24, ipady=8, padx=6)
        tk.Button(buttons, text="Verify image", font=("Segoe UI", 12),
                  bg="#12121a", fg="#eeeeee", activebackground="#1d1d2b",
                  command=self.verify).pack(side="left", ipadx=14, ipady=8,
                                            padx=6)

        self.progress = ttk.Progressbar(
            self, style="red.Horizontal.TProgressbar", maximum=100)
        self.progress.pack(fill="x", padx=16)
        self.status = tk.Label(self, text="", fg="#cccccc", bg="#0a0a0f")
        self.status.pack(pady=4)

        self.log = tk.Text(self, height=11, bg="#12121a", fg="#e8e8ee",
                           insertbackground="white")
        self.log.pack(fill="both", expand=True, padx=16, pady=(4, 16))
        self.say("Tip: pehle demo file bana kar test karein, phir asal "
                 "USB/card ki image banayen.")
        self.say("Note: image hamesha doosri drive par save karein, "
                 "usi drive par nahi jis ki image ban rahi hai.")
        # The imaging thread never touches Tk directly (that crashes:
        # "main thread is not in main loop"). It drops messages in this
        # queue and the main thread picks them up.
        self._queue = queue.Queue()
        self.after(100, self._poll_queue)

    def _row(self, label, var, cmd):
        frame = tk.Frame(self, bg="#0a0a0f")
        frame.pack(fill="x", padx=16, pady=6)
        tk.Label(frame, text=label, fg="#eeeeee", bg="#0a0a0f",
                 width=18, anchor="w").pack(side="left")
        tk.Entry(frame, textvariable=var).pack(side="left", fill="x",
                                               expand=True)
        tk.Button(frame, text="Browse…", command=cmd).pack(side="left",
                                                           padx=6)

    def _pick_source(self):
        path = filedialog.askopenfilename(
            title="Source file select karein (drive ke liye path type karein)",
            filetypes=[("All files", "*.*")])
        if path:
            self.src.set(path)

    def _pick_dest(self):
        path = filedialog.asksaveasfilename(
            title="Image kahan save ho?", defaultextension=".img",
            filetypes=[("Disk image", "*.img"), ("All files", "*.*")])
        if path:
            self.dst.set(path)

    def say(self, text):
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.update_idletasks()

    def start_imaging(self):
        src, dst = self.src.get().strip(), self.dst.get().strip()
        if not src:
            messagebox.showerror("DiskImager", "Pehle source select karein.")
            return
        if not dst:
            messagebox.showerror("DiskImager",
                                 "Image save karne ki jagah select karein.")
            return
        if not self.sha_var.get() and not self.md5_var.get():
            messagebox.showerror("DiskImager",
                                 "Kam az kam ek hash (SHA-256 ya MD5) "
                                 "select karein.")
            return
        if os.path.exists(dst) or os.path.exists(dst + ".001"):
            if not messagebox.askyesno(
                    "DiskImager",
                    "%s pehle se mojood hai. Overwrite kar dein?" % dst):
                return
        split = self.split_var.get().strip() or None
        try:
            if split:
                parse_size(split)
            block = parse_size(self.block_var.get())
        except ValueError:
            messagebox.showerror("DiskImager",
                                 "Block/split size ghalat hai. Misal: 1MB, "
                                 "100MB")
            return
        self.image_btn.config(state="disabled")
        self.progress["value"] = 0
        self.say("\nImaging %s -> %s" % (src, dst))
        # Read the checkboxes here, on the main thread: Tk variables
        # are not safe to touch from the worker thread.
        thread = threading.Thread(
            target=self._image_worker,
            args=(src, dst, block, split,
                  self.sha_var.get(), self.md5_var.get()), daemon=True)
        thread.start()

    def _image_worker(self, src, dst, block, split, sha, md5):
        try:
            manifest = create_image(
                src, dst, block_size=block, split_bytes=split,
                compute_sha256=sha, compute_md5=md5,
                progress=lambda info: self._queue.put(("progress", info)),
                force=True)
        except (OSError, ValueError) as exc:
            self._queue.put(("failed", str(exc)))
            return
        self._queue.put(("done", manifest))

    def _poll_queue(self):
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "progress":
                    self._on_progress(payload)
                elif kind == "done":
                    self._done(payload)
                elif kind == "failed":
                    self._failed(payload)
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)

    def _on_progress(self, info):
        if info["percent"] is not None:
            self.progress["value"] = info["percent"]
        eta = info["eta_seconds"]
        eta_text = "--:--" if eta is None else "%02d:%02d" % (
            int(eta) // 60, int(eta) % 60)
        self.status.config(
            text="%.1f%%  %.2f MB/s  ETA %s  bad blocks: %d"
                 % (info["percent"] or 0, info["speed_mbps"], eta_text,
                    info["bad_blocks"]))

    def _done(self, manifest):
        self.progress["value"] = 100
        self.image_btn.config(state="normal")
        self.say("Done. Image size: %d bytes" % manifest["image_size"])
        if manifest["sha256"]:
            self.say("SHA-256: %s" % manifest["sha256"])
        if manifest["md5"]:
            self.say("MD5:     %s" % manifest["md5"])
        self.say("Bad blocks skipped: %d" % manifest["bad_blocks"])
        self.say("Manifest: %s" % manifest["manifest_file"])
        messagebox.showinfo("DiskImager", "Image ban gayi!\n%s"
                            % manifest["destination"])

    def _failed(self, message):
        self.image_btn.config(state="normal")
        self.say("Error: %s" % message)
        messagebox.showerror("DiskImager", message)

    def verify(self):
        dst = self.dst.get().strip()
        if not dst:
            messagebox.showerror("DiskImager", "Pehle image select karein.")
            return
        try:
            ok, details = verify_image(dst)
        except (OSError, ValueError) as exc:
            messagebox.showerror("DiskImager", str(exc))
            return
        self.say("\nVerify %s: %s" % (dst, "PASSED" if ok else "FAILED"))
        self.say("Expected SHA-256: %s" % details["expected"]["sha256"])
        self.say("Actual   SHA-256: %s" % details["actual"]["sha256"])
        if ok:
            messagebox.showinfo("DiskImager",
                                "Verify PASSED - image unchanged hai.")
        else:
            messagebox.showerror("DiskImager",
                                 "Verify FAILED - image manifest se "
                                 "match nahi karti.")


if __name__ == "__main__":
    App().mainloop()
