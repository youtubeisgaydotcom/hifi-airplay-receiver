"""Windows GUI Installer (HF-AP1-Setup.exe) for HF-AP1 AirPlay Receiver."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import tkinter as tk
import winreg
import zipfile
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

APP_NAME = "HF-AP1 AirPlay Receiver"
APP_VERSION = "0.1.0"
PUBLISHER = "HF-AP1"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\HF-AP1"


def _resource_path(rel: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / rel


def _create_shortcut(lnk_path: Path, target_exe: Path, icon_path: Path, args: str = "") -> None:
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut('{str(lnk_path)}'); "
        f"$s.TargetPath = '{str(target_exe)}'; "
        f"$s.Arguments = '{args}'; "
        f"$s.WorkingDirectory = '{str(target_exe.parent)}'; "
        f"$s.IconLocation = '{str(icon_path)}'; "
        "$s.Save()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
        check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


def _register_uninstall(install_dir: Path, icon_path: Path) -> None:
    uninstall_ps = (
        f"powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command "
        f"\"Stop-Process -Name HF-AP1 -Force -ErrorAction SilentlyContinue; "
        f"Remove-Item -LiteralPath '{install_dir}' -Recurse -Force -ErrorAction SilentlyContinue; "
        f"Remove-Item -LiteralPath '$env:APPDATA\\Microsoft\\Windows\\Start Menu\\Programs\\HF-AP1.lnk' -Force -ErrorAction SilentlyContinue; "
        f"Remove-Item -LiteralPath '$env:USERPROFILE\\Desktop\\HF-AP1.lnk' -Force -ErrorAction SilentlyContinue; "
        f"Remove-Item -Path 'HKCU:\\{UNINSTALL_KEY}' -Force -ErrorAction SilentlyContinue\""
    )
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
        winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, APP_VERSION)
        winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, PUBLISHER)
        winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, str(install_dir))
        winreg.SetValueEx(key, "DisplayIcon", 0, winreg.REG_SZ, str(icon_path))
        winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, uninstall_ps)
        winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)


class InstallerApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"{APP_NAME} Setup")
        self.geometry("500x320")
        self.resizable(False, False)
        self.configure(bg="#17181b")

        ico = _resource_path("assets/icon.ico")
        if ico.exists():
            try:
                self.iconbitmap(str(ico))
            except Exception:
                pass

        default_dir = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Programs" / "HF-AP1"
        self.dir_var = tk.StringVar(value=str(default_dir))
        self.desktop_var = tk.BooleanVar(value=True)
        self.launch_var = tk.BooleanVar(value=True)
        self.status_var = tk.StringVar(value="Ready to install HF-AP1 AirPlay Receiver.")

        self._build_ui()

    def _build_ui(self) -> None:
        tk.Label(self, text="HF-AP1", font=("Segoe UI", 20, "bold"), fg="#ffb547", bg="#17181b").pack(anchor="w", padx=24, pady=(20, 0))
        tk.Label(self, text="Windows Hi-Fi AirPlay Receiver Setup", font=("Segoe UI", 10), fg="#9aa0a6", bg="#17181b").pack(anchor="w", padx=24, pady=(0, 16))

        tk.Label(self, text="Install Folder:", font=("Segoe UI", 9), fg="#d9dbe0", bg="#17181b").pack(anchor="w", padx=24)
        row = tk.Frame(self, bg="#17181b")
        row.pack(fill="x", padx=24, pady=(4, 12))
        tk.Entry(row, textvariable=self.dir_var, bg="#101113", fg="#ffb547", insertbackground="#ffb547", relief="flat", font=("Consolas", 9)).pack(side="left", fill="x", expand=True, ipady=5)
        tk.Button(row, text="Browse…", command=self._browse, bg="#2b2d32", fg="#d9dbe0", relief="flat", padx=10).pack(side="left", padx=(8, 0))

        tk.Checkbutton(self, text="Create Desktop shortcut", variable=self.desktop_var, bg="#17181b", fg="#d9dbe0", selectcolor="#101113", activebackground="#17181b").pack(anchor="w", padx=24)
        tk.Checkbutton(self, text="Launch HF-AP1 after install", variable=self.launch_var, bg="#17181b", fg="#d9dbe0", selectcolor="#101113", activebackground="#17181b").pack(anchor="w", padx=24, pady=(2, 12))

        self.progress = ttk.Progressbar(self, mode="determinate", maximum=100)
        self.progress.pack(fill="x", padx=24, pady=(4, 6))
        tk.Label(self, textvariable=self.status_var, font=("Segoe UI", 9), fg="#9aa0a6", bg="#17181b").pack(anchor="w", padx=24)

        btns = tk.Frame(self, bg="#17181b")
        btns.pack(fill="x", padx=24, pady=(16, 0))
        self.install_btn = tk.Button(btns, text="Install", command=self._start_install, bg="#ffb547", fg="#17181b", font=("Segoe UI", 10, "bold"), relief="flat", padx=22, pady=6)
        self.install_btn.pack(side="right")
        tk.Button(btns, text="Cancel", command=self.destroy, bg="#2b2d32", fg="#d9dbe0", relief="flat", padx=16, pady=6).pack(side="right", padx=(0, 8))

    def _browse(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.dir_var.get())
        if chosen:
            self.dir_var.set(str(Path(chosen) / "HF-AP1"))

    def _start_install(self) -> None:
        self.install_btn.config(state="disabled")
        threading.Thread(target=self._install_worker, daemon=True).start()

    def _install_worker(self) -> None:
        try:
            install_dir = Path(self.dir_var.get())
            payload = _resource_path("HF-AP1-payload.zip")
            if not payload.exists():
                raise FileNotFoundError("Installer payload missing.")

            self._set_status("Stopping any running HF-AP1 instance…", 10)
            subprocess.run(["taskkill", "/F", "/IM", "HF-AP1.exe"], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)

            self._set_status(f"Extracting files to {install_dir}…", 35)
            if install_dir.exists():
                shutil.rmtree(install_dir, ignore_errors=True)
            install_dir.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(payload, "r") as zf:
                zf.extractall(install_dir)

            exe_path = install_dir / "HF-AP1.exe"
            icon_path = install_dir / "_internal" / "assets" / "icon.ico"
            if not icon_path.exists():
                icon_path = exe_path

            self._set_status("Creating shortcuts…", 75)
            start_menu = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "HF-AP1.lnk"
            _create_shortcut(start_menu, exe_path, icon_path)
            if self.desktop_var.get():
                desktop = Path.home() / "Desktop" / "HF-AP1.lnk"
                _create_shortcut(desktop, exe_path, icon_path)

            self._set_status("Registering uninstaller…", 90)
            _register_uninstall(install_dir, icon_path)
            self._set_status("Installation complete!", 100)

            if self.launch_var.get() and exe_path.exists():
                subprocess.Popen([str(exe_path)], cwd=str(install_dir))

            self.after(0, lambda: (messagebox.showinfo(APP_NAME, "HF-AP1 AirPlay Receiver has been installed!"), self.destroy()))
        except Exception as exc:
            self._set_status(f"Failed: {exc}", 0)
            self.after(0, lambda: (messagebox.showerror("Install Failed", str(exc)), self.install_btn.config(state="normal")))

    def _set_status(self, text: str, pct: int) -> None:
        self.after(0, lambda: (self.status_var.set(text), self.progress.configure(value=pct)))


if __name__ == "__main__":
    InstallerApp().mainloop()
