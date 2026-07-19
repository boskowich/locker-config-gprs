"""Lock Board Config Tool — cellular board profile (single-page UI)."""

from __future__ import annotations

import sys
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Optional

from . import protocol as proto
from .transport import (
    FrameSession,
    HidTransport,
    SerialTransport,
    TransportError,
    hid_available,
    list_serial_ports,
)


APP_TITLE = "Lock Board Config Tool"


def _resource_path(*parts: str) -> Path:
    """Resolve asset path for source runs and PyInstaller frozen EXE."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        base = Path(sys._MEIPASS)
    else:
        base = Path(__file__).resolve().parent.parent
    return base.joinpath(*parts)


class LabeledEntry(ttk.Frame):
    def __init__(self, master, label: str, width: int = 32):
        super().__init__(master)
        ttk.Label(self, text=label, width=16, anchor="e").pack(side="left", padx=(0, 6))
        self.var = tk.StringVar()
        self.entry = ttk.Entry(self, textvariable=self.var, width=width)
        self.entry.pack(side="left", fill="x", expand=True)

    def get(self) -> str:
        return self.var.get().strip()

    def set(self, value: str) -> None:
        self.var.set(value)

    def clear(self) -> None:
        self.var.set("")


class LabeledCombo(ttk.Frame):
    def __init__(self, master, label: str, values: tuple[str, ...], width: int = 30):
        super().__init__(master)
        ttk.Label(self, text=label, width=16, anchor="e").pack(side="left", padx=(0, 6))
        self.var = tk.StringVar()
        self.combo = ttk.Combobox(
            self, textvariable=self.var, values=values, state="readonly", width=width
        )
        self.combo.pack(side="left", fill="x", expand=True)

    def current(self) -> int:
        return self.combo.current()

    def set_current(self, index: int) -> None:
        if 0 <= index < len(self.combo["values"]):
            self.combo.current(index)

    def clear(self) -> None:
        self.var.set("")


class ConfigForm(ttk.LabelFrame):
    def __init__(self, master):
        super().__init__(master, text="Board parameters", padding=12)
        self.server_address = LabeledEntry(self, "Server Address")
        self.server_port = LabeledEntry(self, "Server Port")
        self.board_id = LabeledEntry(self, "Board ID")
        self.protocol_header = LabeledEntry(self, "Protocol Header")
        self.lock_type = LabeledCombo(self, "Lock type", proto.LOCK_TYPES)
        for w in (
            self.server_address,
            self.server_port,
            self.board_id,
            self.protocol_header,
            self.lock_type,
        ):
            w.pack(fill="x", pady=4)
        self.clear()

    def get_config(self) -> proto.GprsConfig:
        lock = self.lock_type.current()
        if lock < 0:
            raise ValueError("Please select lock type")
        return proto.GprsConfig(
            board_id=self.board_id.get(),
            protocol_header=self.protocol_header.get(),
            lock_type=lock,
            server_address=self.server_address.get(),
            server_port=int(self.server_port.get() or "0"),
        )

    def set_config(self, cfg: proto.GprsConfig) -> None:
        self.board_id.set(cfg.board_id)
        self.protocol_header.set(cfg.protocol_header)
        self.lock_type.set_current(cfg.lock_type if cfg.lock_type in (0, 1) else 0)
        self.server_address.set(cfg.server_address)
        self.server_port.set(str(cfg.server_port) if cfg.server_port else "")

    def clear(self) -> None:
        self.server_address.clear()
        self.server_port.clear()
        self.board_id.clear()
        self.protocol_header.clear()
        self.lock_type.clear()


class ConfigApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.resizable(False, False)
        self._set_app_icon()
        self.session: Optional[FrameSession] = None
        self._build()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(200, self.refresh_ports)

    def _set_app_icon(self) -> None:
        """Replace the default Tk feather with our logo (window + taskbar)."""
        ico = _resource_path("assets", "app.ico")
        png = _resource_path("assets", "logo64.png")
        try:
            if ico.is_file():
                self.iconbitmap(default=str(ico))
                self.iconbitmap(str(ico))
        except Exception:
            pass
        try:
            if png.is_file():
                # Keep a reference so Tk doesn't garbage-collect the image
                self._icon_photo = tk.PhotoImage(file=str(png))
                self.iconphoto(True, self._icon_photo)
        except Exception:
            pass

    def _build(self) -> None:
        top = ttk.Frame(self, padding=10)
        top.pack(fill="x")

        ttk.Label(top, text="Serial Port").grid(row=0, column=0, sticky="e", padx=4)
        self.port_var = tk.StringVar()
        self.port_combo = ttk.Combobox(
            top, textvariable=self.port_var, width=18, state="readonly"
        )
        self.port_combo.grid(row=0, column=1, padx=4)

        ttk.Label(top, text="Baud Rate").grid(row=0, column=2, sticky="e", padx=4)
        self.baud_var = tk.StringVar(value="115200")
        self.baud_combo = ttk.Combobox(
            top,
            textvariable=self.baud_var,
            values=proto.SERIAL_BAUDS,
            width=10,
            state="readonly",
        )
        self.baud_combo.grid(row=0, column=3, padx=4)
        self.baud_combo.current(len(proto.SERIAL_BAUDS) - 1)

        self.connect_btn = ttk.Button(top, text="Connect", command=self.toggle_connect, width=12)
        self.connect_btn.grid(row=0, column=4, padx=4)

        self.refresh_btn = ttk.Button(top, text="Refresh", command=self.refresh_ports, width=10)
        self.refresh_btn.grid(row=0, column=5, padx=4)

        self.form = ConfigForm(self)
        self.form.pack(fill="both", expand=True, padx=10, pady=6)

        bottom = ttk.Frame(self, padding=10)
        bottom.pack(fill="x")
        self.save_btn = ttk.Button(bottom, text="Save", command=self.save_config, width=14)
        self.save_btn.pack(side="right")
        self.status = ttk.Label(bottom, text="Disconnected", anchor="w")
        self.status.pack(side="left", fill="x", expand=True)
        self._set_connected_ui(False)

    def _set_connected_ui(self, connected: bool) -> None:
        self.save_btn.configure(state=("normal" if connected else "disabled"))
        self.port_combo.configure(state=("disabled" if connected else "readonly"))
        self.baud_combo.configure(state=("disabled" if connected else "readonly"))
        self.refresh_btn.configure(state=("disabled" if connected else "normal"))

    def refresh_ports(self) -> None:
        if self.session:
            return
        ports: list[str] = []
        if hid_available():
            ports.append("USB-HID")
        ports.extend(list_serial_ports())
        current = self.port_var.get()
        self.port_combo["values"] = ports
        if current in ports:
            self.port_var.set(current)
        elif ports:
            self.port_var.set(ports[0])
        else:
            self.port_var.set("")
        if ports:
            self.status.configure(text=f"Disconnected — {len(ports)} port(s) available")
        else:
            self.status.configure(text="Disconnected — no ports detected")

    def toggle_connect(self) -> None:
        if self.session:
            self.disconnect()
        else:
            self.connect()

    def connect(self) -> None:
        port = self.port_var.get()
        if not port:
            messagebox.showerror(APP_TITLE, "No serial port found or occupied")
            return
        try:
            if port == "USB-HID":
                transport = HidTransport()
            else:
                if not self.baud_var.get():
                    messagebox.showerror(APP_TITLE, "Please select baud rate")
                    return
                transport = SerialTransport(port, int(self.baud_var.get()))
            self.session = FrameSession(transport, self._on_frame)
            self.session.start()
        except TransportError as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return
        except Exception as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return

        self.connect_btn.configure(text="Disconnect")
        self._set_connected_ui(True)
        self.status.configure(text=f"Connected ({port})")
        # Settle, then query mode; board needs a short gap before follow-up cmds
        self.after(100, lambda: self.session and self.session.send(proto.Cmd.QUERY_MODE))

    def disconnect(self) -> None:
        if self.session:
            self.session.stop()
            self.session = None
        self.form.clear()
        self.connect_btn.configure(text="Connect")
        self._set_connected_ui(False)
        self.status.configure(text="Disconnected")
        self.refresh_ports()

    def save_config(self) -> None:
        if not self.session:
            messagebox.showerror(APP_TITLE, "Please open the serial port first")
            return
        try:
            payload = self.form.get_config().to_payload()
        except ValueError as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return
        except Exception as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return
        self.session.send(proto.Cmd.GPRS_WRITE, payload)
        self.status.configure(text=f"Connected ({self.port_var.get()}) — saving…")

    def _on_frame(self, cmd: int, payload: bytes) -> None:
        self.after(0, lambda: self._handle_frame(cmd, payload))

    def _handle_frame(self, cmd: int, payload: bytes) -> None:
        if not self.session:
            return
        port = self.port_var.get()
        try:
            if cmd == proto.Cmd.QUERY_MODE:
                mode = proto.query_mode(payload)
                if mode is None:
                    self.status.configure(text=f"Connected ({port}) — unexpected mode reply")
                    return
                if mode != proto.MODE_GPRS:
                    messagebox.showerror(
                        APP_TITLE,
                        f"Unsupported board mode ({mode}).",
                    )
                    self.disconnect()
                    return
                self.status.configure(text=f"Connected ({port}) — reading config…")
                self.after(100, lambda: self.session and self.session.send(proto.Cmd.GPRS_READ))
                return

            if cmd == proto.Cmd.GPRS_WRITE:
                if proto.response_ok(payload):
                    messagebox.showinfo(APP_TITLE, "Configuration success")
                    self.status.configure(text=f"Connected ({port}) — configuration success")
                    self.after(100, lambda: self.session and self.session.send(proto.Cmd.GPRS_READ))
                else:
                    messagebox.showerror(APP_TITLE, "Configuration failure")
                    self.status.configure(text=f"Connected ({port}) — configuration failure")
                return

            if cmd == proto.Cmd.GPRS_READ:
                if not proto.response_ok(payload):
                    self.status.configure(text=f"Connected ({port}) — read failed")
                    return
                cfg = proto.GprsConfig.from_payload(payload)
                self.form.set_config(cfg)
                self.status.configure(text=f"Connected ({port}) — config loaded")
                return
        except Exception as exc:
            self.status.configure(text=f"Connected ({port}) — error: {exc}")

    def _on_close(self) -> None:
        self.disconnect()
        self.destroy()


def main() -> None:
    app = ConfigApp()
    app.mainloop()


if __name__ == "__main__":
    main()
