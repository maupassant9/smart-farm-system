"""Python Tkinter 测试程序：模拟输出型设备的开关类组件与模拟类组件。

功能：
1. 配置服务器地址、API_KEY、设备名、开关名/模拟量名。
2. 开关类组件：
   - 手动切换 ON / OFF 并通过 POST /api/device/switches/report 主动上报；
   - 可选定时自动翻转上报；
   - 可选轮询 GET /api/device/switches 拉取指令并调用 POST /api/device/switches/ack 确认。
3. 模拟类组件：
   - 手动输入/滑动设置数值并通过 POST /api/device/analogs/report 主动上报；
   - 可选定时自动波动上报；
   - 可选轮询 GET /api/device/analogs 拉取指令并调用 POST /api/device/analogs/ack 确认。

仅使用 Python 标准库（tkinter / urllib / json / threading / queue）。
"""
import json
import queue
import random
import threading
import time
import tkinter as tk
from tkinter import ttk, scrolledtext
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_URL = 'https://smart-farm-system-pgxrd0zl-maupassant9.cloady.io'
DEFAULT_KEY = 'sf_ptrrlH2ygBAecITkeZlai3Fnd2o65Lxb'

class OutputSimulatorApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Smart Farm 输出型设备模拟器 (开关 / 模拟量)")
        self.root.geometry("680x620")
        self.log_queue: queue.Queue[str] = queue.Queue()
        self.switch_state = tk.BooleanVar(value=False)
        self.analog_value = tk.DoubleVar(value=50.0)
        self.switch_auto_report = tk.BooleanVar(value=False)
        self.switch_poll_cmd = tk.BooleanVar(value=False)
        self.analog_auto_report = tk.BooleanVar(value=False)
        self.analog_poll_cmd = tk.BooleanVar(value=False)
        self._stop_event = threading.Event()

        self._build_ui()
        self._drain_logs()
        self._schedule_tasks()

    def _build_ui(self) -> None:
        pad = {"padx": 8, "pady": 4}

        # 连接配置
        conn_frame = ttk.LabelFrame(self.root, text="连接配置")
        conn_frame.pack(fill="x", padx=10, pady=6)

        ttk.Label(conn_frame, text="服务器地址:").grid(row=0, column=0, sticky="w", **pad)
        self.base_url_var = tk.StringVar(value=DEFAULT_URL)
        ttk.Entry(conn_frame, textvariable=self.base_url_var, width=32).grid(row=0, column=1, sticky="ew", **pad)

        ttk.Label(conn_frame, text="API Key:").grid(row=0, column=2, sticky="w", **pad)
        self.api_key_var = tk.StringVar(value=DEFAULT_KEY)
        ttk.Entry(conn_frame, textvariable=self.api_key_var, width=22).grid(row=0, column=3, sticky="ew", **pad)

        ttk.Label(conn_frame, text="设备名 (device):").grid(row=1, column=0, sticky="w", **pad)
        self.device_var = tk.StringVar(value="device-1")
        ttk.Entry(conn_frame, textvariable=self.device_var, width=24).grid(row=1, column=1, sticky="ew", **pad)

        ttk.Label(conn_frame, text="周期 (秒):").grid(row=1, column=2, sticky="w", **pad)
        self.interval_var = tk.DoubleVar(value=3.0)
        ttk.Spinbox(conn_frame, from_=0.5, to=60.0, increment=0.5, textvariable=self.interval_var, width=10).grid(
            row=1, column=3, sticky="w", **pad
        )
        conn_frame.columnconfigure(1, weight=1)

        # 开关类组件
        sw_frame = ttk.LabelFrame(self.root, text="开关类组件 (Switch)")
        sw_frame.pack(fill="x", padx=10, pady=6)

        ttk.Label(sw_frame, text="组件名 (name):").grid(row=0, column=0, sticky="w", **pad)
        self.switch_name_var = tk.StringVar(value="pump")
        ttk.Entry(sw_frame, textvariable=self.switch_name_var, width=20).grid(row=0, column=1, sticky="w", **pad)

        self.switch_status_lbl = ttk.Label(sw_frame, text="当前模拟状态: OFF")
        self.switch_status_lbl.grid(row=0, column=2, sticky="w", **pad)

        btn_frame = ttk.Frame(sw_frame)
        btn_frame.grid(row=1, column=0, columnspan=3, sticky="w", **pad)
        ttk.Button(btn_frame, text="置为 ON 并上报", command=lambda: self.set_and_report_switch(True)).pack(side="left", padx=4)
        ttk.Button(btn_frame, text="置为 OFF 并上报", command=lambda: self.set_and_report_switch(False)).pack(side="left", padx=4)
        ttk.Button(btn_frame, text="立即上报当前状态", command=self.report_switch).pack(side="left", padx=4)
        ttk.Button(btn_frame, text="拉取并确认指令", command=self.poll_switch_commands).pack(side="left", padx=4)

        chk_sw = ttk.Frame(sw_frame)
        chk_sw.grid(row=2, column=0, columnspan=3, sticky="w", **pad)
        ttk.Checkbutton(chk_sw, text="定时自动翻转并上报", variable=self.switch_auto_report).pack(side="left", padx=4)
        ttk.Checkbutton(chk_sw, text="定时轮询并确认网页指令", variable=self.switch_poll_cmd).pack(side="left", padx=12)

        # 模拟类组件
        an_frame = ttk.LabelFrame(self.root, text="模拟类组件 (Analog)")
        an_frame.pack(fill="x", padx=10, pady=6)

        ttk.Label(an_frame, text="组件名 (name):").grid(row=0, column=0, sticky="w", **pad)
        self.analog_name_var = tk.StringVar(value="valve")
        ttk.Entry(an_frame, textvariable=self.analog_name_var, width=20).grid(row=0, column=1, sticky="w", **pad)

        ttk.Label(an_frame, text="最小:").grid(row=0, column=2, sticky="e", **pad)
        self.analog_min_var = tk.DoubleVar(value=0.0)
        ttk.Entry(an_frame, textvariable=self.analog_min_var, width=8).grid(row=0, column=3, sticky="w", **pad)

        ttk.Label(an_frame, text="最大:").grid(row=0, column=4, sticky="e", **pad)
        self.analog_max_var = tk.DoubleVar(value=100.0)
        ttk.Entry(an_frame, textvariable=self.analog_max_var, width=8).grid(row=0, column=5, sticky="w", **pad)

        ttk.Label(an_frame, text="当前数值:").grid(row=1, column=0, sticky="w", **pad)
        ttk.Entry(an_frame, textvariable=self.analog_value, width=12).grid(row=1, column=1, sticky="w", **pad)

        an_btn_frame = ttk.Frame(an_frame)
        an_btn_frame.grid(row=2, column=0, columnspan=6, sticky="w", **pad)
        ttk.Button(an_btn_frame, text="立即上报数值", command=self.report_analog).pack(side="left", padx=4)
        ttk.Button(an_btn_frame, text="随机波动并上报", command=self.randomize_and_report_analog).pack(side="left", padx=4)
        ttk.Button(an_btn_frame, text="拉取并确认指令", command=self.poll_analog_commands).pack(side="left", padx=4)

        chk_an = ttk.Frame(an_frame)
        chk_an.grid(row=3, column=0, columnspan=6, sticky="w", **pad)
        ttk.Checkbutton(chk_an, text="定时自动波动并上报", variable=self.analog_auto_report).pack(side="left", padx=4)
        ttk.Checkbutton(chk_an, text="定时轮询并确认网页指令", variable=self.analog_poll_cmd).pack(side="left", padx=12)

        # 日志区
        log_frame = ttk.LabelFrame(self.root, text="通信日志")
        log_frame.pack(fill="both", expand=True, padx=10, pady=6)
        self.log_box = scrolledtext.ScrolledText(log_frame, height=14, state="disabled", font=("Consolas", 9))
        self.log_box.pack(fill="both", expand=True, padx=6, pady=6)

        ttk.Button(self.root, text="清空日志", command=self._clear_log).pack(anchor="e", padx=12, pady=(0, 8))

    def _log(self, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        self.log_queue.put(f"[{ts}] {msg}")

    def _drain_logs(self) -> None:
        try:
            while True:
                line = self.log_queue.get_nowait()
                self.log_box.configure(state="normal")
                self.log_box.insert("end", line + "\n")
                self.log_box.see("end")
                self.log_box.configure(state="disabled")
        except queue.Empty:
            pass
        self.root.after(150, self._drain_logs)

    def _clear_log(self) -> None:
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def _request(self, method: str, path: str, payload: dict | None = None, query: dict | None = None) -> tuple[int, str]:
        base = self.base_url_var.get().strip().rstrip("/")
        url = base + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        headers = {"X-API-Key": self.api_key_var.get().strip()}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                return resp.status, resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            return exc.code, body
        except Exception as exc:
            return 0, str(exc)

    def _run_async(self, fn) -> None:
        threading.Thread(target=fn, daemon=True).start()

    def _update_switch_label(self) -> None:
        self.switch_status_lbl.config(text=f"当前模拟状态: {'ON' if self.switch_state.get() else 'OFF'}")

    def set_and_report_switch(self, state: bool) -> None:
        self.switch_state.set(state)
        self._update_switch_label()
        self.report_switch()

    def report_switch(self) -> None:
        device = self.device_var.get().strip()
        name = self.switch_name_var.get().strip()
        state = bool(self.switch_state.get())
        payload = {"device": device, "name": name, "state": state}

        def task() -> None:
            code, body = self._request("POST", "/api/device/switches/report", payload=payload)
            self._log(f"SWITCH REPORT ({device}/{name}={state}) -> HTTP {code}: {body}")

        self._run_async(task)

    def poll_switch_commands(self) -> None:
        device = self.device_var.get().strip()
        target_name = self.switch_name_var.get().strip()

        def task() -> None:
            code, body = self._request("GET", "/api/device/switches", query={"device": device})
            if code != 200:
                self._log(f"SWITCH POLL ({device}) -> HTTP {code}: {body}")
                return
            try:
                commands = json.loads(body).get("commands", [])
            except json.JSONDecodeError:
                self._log(f"SWITCH POLL parse error: {body}")
                return
            for cmd in commands:
                cname = cmd.get("name")
                desired = bool(cmd.get("desired"))
                version = cmd.get("version")
                if target_name and cname != target_name:
                    continue
                self.root.after(0, lambda s=desired: (self.switch_state.set(s), self._update_switch_label()))
                ack_code, ack_body = self._request(
                    "POST",
                    "/api/device/switches/ack",
                    payload={"device": device, "name": cname, "version": version, "state": desired},
                )
                self._log(f"SWITCH ACK ({device}/{cname} v{version}={desired}) -> HTTP {ack_code}: {ack_body}")

        self._run_async(task)

    def report_analog(self) -> None:
        device = self.device_var.get().strip()
        name = self.analog_name_var.get().strip()
        try:
            value = float(self.analog_value.get())
        except (tk.TclError, ValueError):
            self._log("ANALOG REPORT error: 无效数值")
            return
        payload = {"device": device, "name": name, "value": value}

        def task() -> None:
            code, body = self._request("POST", "/api/device/analogs/report", payload=payload)
            self._log(f"ANALOG REPORT ({device}/{name}={value}) -> HTTP {code}: {body}")

        self._run_async(task)

    def randomize_and_report_analog(self) -> None:
        try:
            lo = float(self.analog_min_var.get())
            hi = float(self.analog_max_var.get())
            if lo >= hi:
                self._log("ANALOG error: 最小值必须小于最大值")
                return
            val = round(random.uniform(lo, hi), 2)
        except (tk.TclError, ValueError):
            self._log("ANALOG error: 范围数值无效")
            return
        self.analog_value.set(val)
        self.report_analog()

    def poll_analog_commands(self) -> None:
        device = self.device_var.get().strip()
        target_name = self.analog_name_var.get().strip()

        def task() -> None:
            code, body = self._request("GET", "/api/device/analogs", query={"device": device})
            if code != 200:
                self._log(f"ANALOG POLL ({device}) -> HTTP {code}: {body}")
                return
            try:
                commands = json.loads(body).get("commands", [])
            except json.JSONDecodeError:
                self._log(f"ANALOG POLL parse error: {body}")
                return
            for cmd in commands:
                cname = cmd.get("name")
                val = float(cmd.get("value"))
                version = cmd.get("version")
                if target_name and cname != target_name:
                    continue
                self.root.after(0, lambda v=val: self.analog_value.set(v))
                ack_code, ack_body = self._request(
                    "POST",
                    "/api/device/analogs/ack",
                    payload={"device": device, "name": cname, "version": version, "value": val},
                )
                self._log(f"ANALOG ACK ({device}/{cname} v{version}={val}) -> HTTP {ack_code}: {ack_body}")

        self._run_async(task)

    def _schedule_tasks(self) -> None:
        if self._stop_event.is_set():
            return
        if self.switch_poll_cmd.get():
            self.poll_switch_commands()
        if self.switch_auto_report.get():
            self.set_and_report_switch(not self.switch_state.get())
        if self.analog_poll_cmd.get():
            self.poll_analog_commands()
        if self.analog_auto_report.get():
            self.randomize_and_report_analog()
        try:
            ms = max(500, int(float(self.interval_var.get()) * 1000))
        except (tk.TclError, ValueError):
            ms = 3000
        self.root.after(ms, self._schedule_tasks)


def main() -> None:
    root = tk.Tk()
    app = OutputSimulatorApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
