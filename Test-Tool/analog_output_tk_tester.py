#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Smart Farm analog-output device simulator (Tkinter, Python standard library).

Simulates an ESP32 polling pending analog commands and acknowledging applied values.
It does NOT generate a physical voltage or PWM signal.
"""
import json
import math
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import tkinter as tk
from tkinter import ttk, messagebox


class Simulator:
    def __init__(self, root):
        self.root = root
        root.title("Smart Farm - 模拟输出设备测试器")
        root.geometry("850x610")
        self.events = queue.Queue()
        self.stop_event = threading.Event()
        self.worker = None
        self.pending = {}
        self.values = {}
        self.base = tk.StringVar(value="http://127.0.0.1:5000")
        self.device = tk.StringVar()
        self.key = tk.StringVar()
        self.interval = tk.StringVar(value="2")
        self.auto_ack = tk.BooleanVar(value=True)
        self.status = tk.StringVar(value="未连接")
        self.manual_value = tk.StringVar()

        config = ttk.LabelFrame(root, text="连接设置")
        config.pack(fill="x", padx=12, pady=8)
        for row, (label, variable) in enumerate((("服务器地址", self.base), ("设备名称", self.device),
                                                 ("设备 API Key", self.key), ("轮询间隔（秒）", self.interval))):
            ttk.Label(config, text=label).grid(row=row, column=0, sticky="w", padx=8, pady=5)
            entry = ttk.Entry(config, textvariable=variable, width=66 if row == 0 else 40,
                              show="*" if row == 2 else "")
            entry.grid(row=row, column=1, sticky="ew", padx=8, pady=5)
        config.columnconfigure(1, weight=1)
        ttk.Checkbutton(config, text="自动确认收到的模拟量命令（模拟设备执行）", variable=self.auto_ack).grid(
            row=4, column=1, sticky="w", padx=8, pady=5)
        actions = ttk.Frame(root)
        actions.pack(fill="x", padx=12, pady=5)
        self.start_btn = ttk.Button(actions, text="开始轮询", command=self.start)
        self.start_btn.pack(side="left", padx=4)
        self.stop_btn = ttk.Button(actions, text="停止", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=4)
        ttk.Label(actions, textvariable=self.status).pack(side="left", padx=20)

        frame = ttk.LabelFrame(root, text="模拟输出组件（选择一行可手动确认）")
        frame.pack(fill="both", expand=True, padx=12, pady=6)
        self.table = ttk.Treeview(frame, columns=("name", "target", "version", "actual", "state"),
                                  show="headings", height=9)
        for col, label, width in (("name", "组件名称", 180), ("target", "待执行目标值", 130),
                                  ("version", "命令版本", 95), ("actual", "模拟实际值", 130),
                                  ("state", "状态", 150)):
            self.table.heading(col, text=label)
            self.table.column(col, width=width, anchor="center")
        self.table.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.table.yview)
        scroll.pack(side="right", fill="y")
        self.table.configure(yscrollcommand=scroll.set)
        self.table.bind("<<TreeviewSelect>>", self.on_select)

        manual = ttk.Frame(root)
        manual.pack(fill="x", padx=12, pady=5)
        ttk.Label(manual, text="手动确认值（留空使用目标值）").pack(side="left")
        ttk.Entry(manual, textvariable=self.manual_value, width=16).pack(side="left", padx=8)
        ttk.Button(manual, text="确认所选命令", command=self.ack_selected).pack(side="left")
        ttk.Button(manual, text="立即轮询一次", command=self.poll_once).pack(side="left", padx=8)

        logs = ttk.LabelFrame(root, text="运行日志")
        logs.pack(fill="both", expand=True, padx=12, pady=(4, 12))
        self.logbox = tk.Text(logs, height=8, state="disabled", wrap="word")
        self.logbox.pack(fill="both", expand=True)
        root.after(100, self.drain_events)
        root.protocol("WM_DELETE_WINDOW", self.close)

    def log(self, message):
        self.events.put(("log", message))

    def request(self, method, path, payload=None, config=None):
        base, device, key = config
        url = base.rstrip("/") + path
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"X-API-Key": key, "Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=8) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read(500).decode("utf-8", errors="replace")
            raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc

    def configuration(self):
        base = self.base.get().strip()
        device = self.device.get().strip()
        key = self.key.get().strip()
        if not base.startswith(("http://", "https://")) or not device or not key:
            raise ValueError("请填写有效的 http(s) 服务器地址、设备名称和 API Key")
        return base, device, key

    def poll(self, config, auto_ack):
        _, device, _ = config
        query = urllib.parse.urlencode({"device": device})
        result = self.request("GET", "/api/device/analogs?" + query, config=config)
        commands = result.get("commands", [])
        if not isinstance(commands, list):
            raise ValueError("服务器返回的 commands 不是列表")
        self.events.put(("commands", commands))
        self.log(f"轮询成功，待执行命令 {len(commands)} 条")
        if auto_ack:
            for command in commands:
                self.ack(config, command, command.get("value"))

    def ack(self, config, command, value):
        _, device, _ = config
        name = command["name"]
        version = command["version"]
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("模拟量必须是有限数值")
        result = self.request("POST", "/api/device/analogs/ack",
                              {"device": device, "name": name, "version": version, "value": number}, config)
        if result.get("ok") is not True:
            raise RuntimeError(f"确认失败：{result}")
        self.events.put(("acked", (name, number, version)))
        self.log(f"已确认 {name}: 实际值={number:g}, 版本={version}")

    def start(self):
        if self.worker and self.worker.is_alive():
            return
        try:
            config = self.configuration()
            interval = float(self.interval.get())
            if not math.isfinite(interval) or interval < 0.5:
                raise ValueError("轮询间隔必须不小于 0.5 秒")
        except ValueError as exc:
            messagebox.showerror("配置错误", str(exc))
            return
        self.stop_event.clear()
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.status.set("轮询中")
        auto_ack = self.auto_ack.get()

        def loop():
            while not self.stop_event.is_set():
                try:
                    self.poll(config, auto_ack)
                except Exception as exc:
                    self.log(f"轮询失败：{exc}")
                self.stop_event.wait(interval)
            self.events.put(("stopped", None))

        self.worker = threading.Thread(target=loop, daemon=True)
        self.worker.start()

    def stop(self):
        self.stop_event.set()
        self.status.set("正在停止")

    def poll_once(self):
        try:
            config = self.configuration()
        except ValueError as exc:
            messagebox.showerror("配置错误", str(exc))
            return
        threading.Thread(target=self.single_poll, args=(config, self.auto_ack.get()), daemon=True).start()

    def single_poll(self, config, auto_ack):
        try:
            self.poll(config, auto_ack)
        except Exception as exc:
            self.log(f"轮询失败：{exc}")

    def on_select(self, _event):
        selected = self.table.selection()
        if selected:
            name = selected[0]
            cmd = self.pending.get(name)
            self.manual_value.set(str(cmd["value"]) if cmd else "")

    def ack_selected(self):
        selected = self.table.selection()
        if not selected or selected[0] not in self.pending:
            messagebox.showinfo("提示", "请选择一条待执行命令")
            return
        command = dict(self.pending[selected[0]])
        try:
            config = self.configuration()
            value = self.manual_value.get().strip() or command["value"]
            value = float(value)
            if not math.isfinite(value):
                raise ValueError("请输入有效的有限数值")
        except ValueError as exc:
            messagebox.showerror("输入错误", str(exc))
            return
        def work():
            try:
                self.ack(config, command, value)
            except Exception as exc:
                self.log(f"确认失败：{exc}")
        threading.Thread(target=work, daemon=True).start()

    def refresh_table(self):
        selection = self.table.selection()
        for row in self.table.get_children():
            self.table.delete(row)
        for name in sorted(set(self.pending) | set(self.values)):
            cmd = self.pending.get(name)
            actual = self.values.get(name)
            state = "待确认" if cmd else "已确认（本次运行）"
            self.table.insert("", "end", iid=name, values=(name,
                str(cmd.get("value")) if cmd else "-",
                str(cmd.get("version")) if cmd else "-",
                f"{actual:g}" if actual is not None else "未报告", state))
        if selection and self.table.exists(selection[0]):
            self.table.selection_set(selection[0])

    def drain_events(self):
        try:
            while True:
                kind, data = self.events.get_nowait()
                if kind == "log":
                    self.logbox.configure(state="normal")
                    self.logbox.insert("end", time.strftime("%H:%M:%S") + "  " + str(data) + "\n")
                    self.logbox.see("end")
                    self.logbox.configure(state="disabled")
                elif kind == "commands":
                    for cmd in data:
                        if isinstance(cmd, dict) and "name" in cmd and "version" in cmd and "value" in cmd:
                            name = str(cmd["name"])
                            old = self.pending.get(name)
                            if old is None or int(cmd["version"]) >= int(old["version"]):
                                self.pending[name] = cmd
                    self.refresh_table()
                elif kind == "acked":
                    name, value, version = data
                    self.values[name] = value
                    if name in self.pending and self.pending[name]["version"] == version:
                        del self.pending[name]
                    self.refresh_table()
                elif kind == "stopped":
                    self.start_btn.configure(state="normal")
                    self.stop_btn.configure(state="disabled")
                    self.status.set("已停止")
        except queue.Empty:
            pass
        self.root.after(100, self.drain_events)

    def close(self):
        self.stop_event.set()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    Simulator(root)
    root.mainloop()
