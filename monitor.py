"""
Kuya-Gen NFC + LTE Monitor
ESP32 NodeMCU-32S  |  COM10  |  115200 baud

Serial protocol (pipe-delimited):
  ESP32 -> PC : NFC|TAG|<uid>  NFC|FOUND|PN532|<ver>
                LTE|TX|<cmd>   LTE|RX|<resp>  LTE|INIT  LTE|READY
                LTE|SIM|OK     LTE|NET|<status>  LTE|IP|<addr>
                LTE|ERROR|<msg>  LTE|SENDING|<tag>  LTE|SENT|<tag>
                LED|<1|2>|<ON|OFF>   LOG|<msg>
  PC -> ESP32 : AT|<command>   LED|<1|2>|<ON|OFF|TOGGLE>   PING
"""

import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox
import serial
import serial.tools.list_ports
import threading
import queue
from datetime import datetime
import sys

DEFAULT_PORT = "COM10"
DEFAULT_BAUD = 115200

# ── Color palette (Catppuccin Mocha) ──────────────────────────────────────────
BG      = "#1e1e2e"
PANEL   = "#2a2a3e"
PANEL2  = "#313244"
FG      = "#cdd6f4"
ACCENT  = "#89b4fa"
GREEN   = "#a6e3a1"
YELLOW  = "#f9e2af"
RED     = "#f38ba8"
CYAN    = "#89dceb"
SUBTEXT = "#a6adc8"
DARK    = "#11111b"

FONT_MONO  = ("Consolas", 9)
FONT_MONO_B= ("Consolas", 9, "bold")
FONT_UI    = ("Segoe UI", 9)
FONT_UI_B  = ("Segoe UI", 9, "bold")
FONT_TITLE = ("Segoe UI", 12, "bold")


class KuyaGenMonitor:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Kuya-Gen  |  NFC + LTE Monitor")
        self.root.geometry("1000x700")
        self.root.minsize(800, 560)
        self.root.configure(bg=BG)

        self.ser: serial.Serial | None = None
        self.running = False
        self.rx_queue: queue.Queue = queue.Queue()

        self._build_ui()
        self._poll_queue()

    # ── UI Construction ────────────────────────────────────────────────────────
    def _build_ui(self):
        self._setup_styles()

        # Top bar
        self._build_topbar()

        # Main area (NFC left, LTE right)
        main = tk.Frame(self.root, bg=BG)
        main.pack(fill="both", expand=True, padx=8, pady=(4, 0))

        self._build_nfc_panel(main)
        self._build_lte_panel(main)

        # System log
        self._build_log_panel()

        # Command bar
        self._build_cmdbar()

    def _setup_styles(self):
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TCombobox",
                        fieldbackground=PANEL2, background=PANEL2,
                        foreground=FG, selectbackground=PANEL2,
                        selectforeground=FG, arrowcolor=FG)

    def _build_topbar(self):
        bar = tk.Frame(self.root, bg=PANEL, pady=7, padx=12)
        bar.pack(fill="x")

        tk.Label(bar, text="Kuya-Gen  |  NFC + LTE Monitor",
                 bg=PANEL, fg=ACCENT, font=FONT_TITLE).pack(side="left")

        right = tk.Frame(bar, bg=PANEL)
        right.pack(side="right")

        # Port
        tk.Label(right, text="Port:", bg=PANEL, fg=SUBTEXT,
                 font=FONT_UI).pack(side="left", padx=(0, 3))
        self.port_var = tk.StringVar(value=DEFAULT_PORT)
        tk.Entry(right, textvariable=self.port_var, width=7,
                 bg=PANEL2, fg=FG, insertbackground=FG,
                 font=FONT_MONO, relief="flat", bd=0
                 ).pack(side="left", padx=(0, 8), ipady=2)

        # Baud
        tk.Label(right, text="Baud:", bg=PANEL, fg=SUBTEXT,
                 font=FONT_UI).pack(side="left", padx=(0, 3))
        self.baud_var = tk.StringVar(value=str(DEFAULT_BAUD))
        baud_cb = ttk.Combobox(right, textvariable=self.baud_var, width=8,
                               values=["9600", "19200", "38400", "57600", "115200"],
                               state="readonly")
        baud_cb.pack(side="left", padx=(0, 10))

        # Status indicator
        self.dot = tk.Label(right, text="●", bg=PANEL, fg=RED, font=("Segoe UI", 13))
        self.dot.pack(side="left", padx=(0, 3))
        self.status_lbl = tk.Label(right, text="Disconnected",
                                   bg=PANEL, fg=RED, font=FONT_UI_B)
        self.status_lbl.pack(side="left", padx=(0, 10))

        self.conn_btn = tk.Button(
            right, text="Connect", bg=PANEL2, fg=FG,
            font=FONT_UI_B, relief="flat", padx=12, pady=2,
            activebackground=ACCENT, activeforeground=DARK,
            cursor="hand2", command=self._toggle_connect)
        self.conn_btn.pack(side="left")

    def _panel_frame(self, parent, title, color=ACCENT):
        frame = tk.Frame(parent, bg=PANEL, bd=0)
        header = tk.Frame(frame, bg=PANEL)
        header.pack(fill="x", padx=8, pady=(6, 2))
        tk.Label(header, text="●", bg=PANEL, fg=color,
                 font=("Segoe UI", 10)).pack(side="left")
        tk.Label(header, text=f"  {title}", bg=PANEL, fg=FG,
                 font=("Segoe UI", 10, "bold")).pack(side="left")
        return frame

    def _build_nfc_panel(self, parent):
        frame = self._panel_frame(parent, "NFC Events", GREEN)
        frame.pack(side="left", fill="both", expand=True, padx=(0, 4))

        # LED status row
        led_row = tk.Frame(frame, bg=PANEL)
        led_row.pack(fill="x", padx=8, pady=(0, 4))
        tk.Label(led_row, text="LED 1:", bg=PANEL, fg=SUBTEXT, font=FONT_UI).pack(side="left")
        self.led1_dot = tk.Label(led_row, text="●", bg=PANEL, fg=PANEL2, font=("Segoe UI", 12))
        self.led1_dot.pack(side="left", padx=(2, 10))
        tk.Label(led_row, text="LED 2:", bg=PANEL, fg=SUBTEXT, font=FONT_UI).pack(side="left")
        self.led2_dot = tk.Label(led_row, text="●", bg=PANEL, fg=PANEL2, font=("Segoe UI", 12))
        self.led2_dot.pack(side="left", padx=(2, 0))

        self.nfc_box = scrolledtext.ScrolledText(
            frame, bg=DARK, fg=GREEN, font=FONT_MONO,
            relief="flat", wrap="word", state="disabled", height=14,
            selectbackground=PANEL2)
        self.nfc_box.pack(fill="both", expand=True, padx=6, pady=(0, 6))
        self.nfc_box.tag_configure("ts",  foreground=SUBTEXT)
        self.nfc_box.tag_configure("tag", foreground=GREEN, font=FONT_MONO_B)
        self.nfc_box.tag_configure("hdr", foreground=ACCENT)

    def _build_lte_panel(self, parent):
        frame = self._panel_frame(parent, "LTE / AT Console", YELLOW)
        frame.pack(side="left", fill="both", expand=True, padx=(4, 0))

        # LTE status row
        lte_row = tk.Frame(frame, bg=PANEL)
        lte_row.pack(fill="x", padx=8, pady=(0, 4))
        self.lte_status_dot = tk.Label(lte_row, text="●", bg=PANEL, fg=PANEL2, font=("Segoe UI", 12))
        self.lte_status_dot.pack(side="left")
        self.lte_status_lbl = tk.Label(lte_row, text="  LTE: —", bg=PANEL,
                                       fg=SUBTEXT, font=FONT_UI)
        self.lte_status_lbl.pack(side="left")
        self.lte_ip_lbl = tk.Label(lte_row, text="", bg=PANEL, fg=CYAN, font=FONT_UI_B)
        self.lte_ip_lbl.pack(side="left", padx=(10, 0))

        self.lte_box = scrolledtext.ScrolledText(
            frame, bg=DARK, fg=YELLOW, font=FONT_MONO,
            relief="flat", wrap="word", state="disabled", height=14,
            selectbackground=PANEL2)
        self.lte_box.pack(fill="both", expand=True, padx=6, pady=(0, 6))
        self.lte_box.tag_configure("ts",   foreground=SUBTEXT)
        self.lte_box.tag_configure("tx",   foreground=ACCENT)
        self.lte_box.tag_configure("rx",   foreground=YELLOW)
        self.lte_box.tag_configure("err",  foreground=RED, font=FONT_MONO_B)
        self.lte_box.tag_configure("ok",   foreground=GREEN)
        self.lte_box.tag_configure("send", foreground=CYAN)

    def _build_log_panel(self):
        frame = self._panel_frame(self.root, "System Log", SUBTEXT)
        frame.pack(fill="x", padx=8, pady=(4, 0))

        self.log_box = scrolledtext.ScrolledText(
            frame, bg=DARK, fg=FG, font=FONT_MONO,
            relief="flat", wrap="word", state="disabled", height=4,
            selectbackground=PANEL2)
        self.log_box.pack(fill="x", padx=6, pady=(0, 6))
        self.log_box.tag_configure("ts",  foreground=SUBTEXT)
        self.log_box.tag_configure("msg", foreground=FG)

    def _build_cmdbar(self):
        bar = tk.Frame(self.root, bg=PANEL, pady=8, padx=10)
        bar.pack(fill="x", pady=(4, 0))

        tk.Label(bar, text="Send:", bg=PANEL, fg=SUBTEXT,
                 font=FONT_UI_B).pack(side="left", padx=(0, 5))

        self.cmd_var = tk.StringVar()
        self.cmd_entry = tk.Entry(
            bar, textvariable=self.cmd_var,
            bg=DARK, fg=FG, insertbackground=FG,
            font=FONT_MONO, relief="flat", width=36)
        self.cmd_entry.pack(side="left", ipady=4, padx=(0, 6))
        self.cmd_entry.bind("<Return>", lambda _: self._send_command())

        tk.Button(bar, text="Send", bg=ACCENT, fg=DARK,
                  font=FONT_UI_B, relief="flat", padx=12, pady=2,
                  activebackground=FG, cursor="hand2",
                  command=self._send_command).pack(side="left", padx=(0, 14))

        # Quick buttons
        tk.Label(bar, text="Quick:", bg=PANEL, fg=SUBTEXT,
                 font=FONT_UI).pack(side="left", padx=(0, 5))

        quick = [
            ("Ping",     "PING"),
            ("AT",       "AT|AT"),
            ("Signal",   "AT|AT+CSQ"),
            ("Network",  "AT|AT+CREG?"),
            ("IP",       "AT|AT+CGPADDR=1"),
            ("LED 1 ⟳",  "LED|1|TOGGLE"),
            ("LED 2 ⟳",  "LED|2|TOGGLE"),
        ]
        for label, cmd in quick:
            tk.Button(bar, text=label, bg=PANEL2, fg=FG,
                      font=("Segoe UI", 8), relief="flat", padx=7, pady=2,
                      activebackground=ACCENT, activeforeground=DARK,
                      cursor="hand2",
                      command=lambda c=cmd: self._send_command(c)
                      ).pack(side="left", padx=2)

    # ── Serial connection ──────────────────────────────────────────────────────
    def _toggle_connect(self):
        if self.running:
            self._disconnect()
        else:
            self._connect()

    def _connect(self):
        port = self.port_var.get().strip()
        baud = int(self.baud_var.get())
        try:
            self.ser = serial.Serial(port, baud, timeout=0.1)
            self.running = True
            threading.Thread(target=self._read_loop, daemon=True).start()
            self._set_conn_status(True, port)
            self.conn_btn.config(text="Disconnect", bg=RED, fg=DARK)
            self._log(f"Connected to {port} @ {baud} baud")
            print(f"[CONNECTED] {port} @ {baud}", flush=True)
        except serial.SerialException as e:
            messagebox.showerror("Connection Failed", str(e))

    def _disconnect(self):
        self.running = False
        if self.ser and self.ser.is_open:
            self.ser.close()
        self._set_conn_status(False)
        self.conn_btn.config(text="Connect", bg=PANEL2, fg=FG)
        self._log("Disconnected")
        print("[DISCONNECTED]", flush=True)

    def _set_conn_status(self, connected: bool, port: str = ""):
        if connected:
            self.dot.config(fg=GREEN)
            self.status_lbl.config(text=f"Connected: {port}", fg=GREEN)
        else:
            self.dot.config(fg=RED)
            self.status_lbl.config(text="Disconnected", fg=RED)

    # ── Serial read thread ─────────────────────────────────────────────────────
    def _read_loop(self):
        while self.running:
            try:
                if self.ser and self.ser.in_waiting:
                    raw = self.ser.readline()
                    line = raw.decode("utf-8", errors="replace").strip()
                    if line:
                        self.rx_queue.put(line)
                        print(f"[RX] {line}", flush=True)
            except serial.SerialException:
                self.rx_queue.put("__DISCONNECTED__")
                break
            except Exception:
                pass

    # ── Queue poll (main thread) ───────────────────────────────────────────────
    def _poll_queue(self):
        try:
            while True:
                line = self.rx_queue.get_nowait()
                if line == "__DISCONNECTED__":
                    self._disconnect()
                else:
                    self._parse(line)
        except queue.Empty:
            pass
        self.root.after(40, self._poll_queue)

    # ── Protocol parser ────────────────────────────────────────────────────────
    def _parse(self, line: str):
        ts = datetime.now().strftime("%H:%M:%S")
        parts = line.split("|")
        kind = parts[0]

        if kind == "NFC":
            sub = parts[1] if len(parts) > 1 else ""
            if sub == "TAG":
                tag = parts[2] if len(parts) > 2 else "?"
                self._nfc_append(f"[{ts}]  TAG: ", "ts")
                self._nfc_append(f"{tag}\n", "tag")
                self._log(f"[{ts}] NFC tag: {tag}")
            elif sub == "FOUND":
                chip = parts[2] if len(parts) > 2 else "PN532"
                ver  = parts[3] if len(parts) > 3 else ""
                self._nfc_append(f"[{ts}]  {chip} firmware v{ver} — ready\n", "hdr")
                self._log(f"[{ts}] NFC: {chip} v{ver} found")

        elif kind == "LTE":
            sub  = parts[1] if len(parts) > 1 else ""
            data = parts[2] if len(parts) > 2 else ""

            if sub == "TX":
                self._lte_append(f"[{ts}]  → {data}\n", "tx")
            elif sub == "RX":
                col = "err" if "ERROR" in data.upper() else ("ok" if "OK" in data else "rx")
                self._lte_append(f"[{ts}]  ← {data}\n", col)
            elif sub == "INIT":
                self._lte_status("initializing", YELLOW)
                self._lte_append(f"[{ts}]  LTE initializing…\n", "rx")
                self._log(f"[{ts}] LTE init started")
            elif sub == "SIM":
                self._lte_append(f"[{ts}]  SIM {data}\n", "ok")
                self._log(f"[{ts}] SIM: {data}")
            elif sub == "NET":
                self._lte_append(f"[{ts}]  Network: {data}\n", "rx")
                self._log(f"[{ts}] Network: {data}")
            elif sub == "IP":
                self.lte_ip_lbl.config(text=f"IP: {data}")
                self._lte_append(f"[{ts}]  IP address: {data}\n", "ok")
                self._log(f"[{ts}] LTE IP: {data}")
            elif sub == "READY":
                self._lte_status("ready", GREEN)
                self._lte_append(f"[{ts}]  LTE ready\n", "ok")
                self._log(f"[{ts}] LTE ready")
            elif sub == "ERROR":
                self._lte_status("error", RED)
                self._lte_append(f"[{ts}]  ERROR: {data}\n", "err")
                self._log(f"[{ts}] LTE error: {data}")
            elif sub == "SENDING":
                self._lte_append(f"[{ts}]  Sending tag {data}…\n", "send")
            elif sub == "SENT":
                code = parts[3] if len(parts) > 3 else ""
                label = f" (HTTP {code})" if code else ""
                self._lte_append(f"[{ts}]  Sent {data} ✓{label}\n", "ok")
                self._nfc_append(f"[{ts}]  Delivered: {data}{label}\n", "hdr")
            else:
                self._lte_append(f"[{ts}]  {line}\n", "rx")
                self._log(f"[{ts}] {line}")

        elif kind == "LED":
            num   = parts[1] if len(parts) > 1 else "?"
            state = parts[2] if len(parts) > 2 else "?"
            if num == "1":
                self.led1_dot.config(fg=GREEN if state == "ON" else PANEL2)
            elif num == "2":
                self.led2_dot.config(fg=GREEN if state == "ON" else PANEL2)
            self._log(f"[{ts}] LED {num}: {state}")

        elif kind == "LOG":
            msg = "|".join(parts[1:])
            if msg == "PONG":
                self._log(f"[{ts}] PONG ← ESP32 alive")
            else:
                self._log(f"[{ts}] {msg}")
        else:
            # Raw unrecognized line
            self._log(f"[{ts}] {line}")

    def _lte_status(self, text: str, color: str):
        self.lte_status_dot.config(fg=color)
        self.lte_status_lbl.config(text=f"  LTE: {text}", fg=color)

    # ── Send command ───────────────────────────────────────────────────────────
    def _send_command(self, cmd: str | None = None):
        if cmd is None:
            cmd = self.cmd_var.get().strip()
            self.cmd_var.set("")
        if not cmd:
            return
        if not self.running or not self.ser:
            messagebox.showwarning("Not Connected", "Connect to ESP32 first.")
            return
        try:
            self.ser.write((cmd + "\n").encode("utf-8"))
            ts = datetime.now().strftime("%H:%M:%S")
            self._lte_append(f"[{ts}]  ► {cmd}\n", "tx")
            self._log(f"[{ts}] SENT: {cmd}")
            print(f"[TX] {cmd}", flush=True)
        except serial.SerialException as e:
            messagebox.showerror("Send Failed", str(e))

    # ── Widget helpers ─────────────────────────────────────────────────────────
    def _nfc_append(self, text: str, tag: str = ""):
        self.nfc_box.config(state="normal")
        self.nfc_box.insert("end", text, tag)
        self.nfc_box.see("end")
        self.nfc_box.config(state="disabled")

    def _lte_append(self, text: str, tag: str = ""):
        self.lte_box.config(state="normal")
        self.lte_box.insert("end", text, tag)
        self.lte_box.see("end")
        self.lte_box.config(state="disabled")

    def _log(self, msg: str):
        self.log_box.config(state="normal")
        ts_end = msg.find("]") + 1
        if ts_end > 0:
            self.log_box.insert("end", msg[:ts_end], "ts")
            self.log_box.insert("end", msg[ts_end:] + "\n", "msg")
        else:
            self.log_box.insert("end", msg + "\n", "msg")
        self.log_box.see("end")
        self.log_box.config(state="disabled")
        print(f"[LOG] {msg}", flush=True)


# ── Entry point ────────────────────────────────────────────────────────────────
def main():
    root = tk.Tk()
    app = KuyaGenMonitor(root)

    def on_close():
        if app.running:
            app._disconnect()
        root.destroy()
        sys.exit(0)

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.mainloop()


if __name__ == "__main__":
    main()
