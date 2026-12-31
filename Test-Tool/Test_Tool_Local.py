#!/usr/bin/env python3
"""ESP32 Flask 传感器模拟上传 GUI。仅点击上传时发起网络请求。"""
import json
import math
import os
import threading
import tkinter as tk
from tkinter import ttk, messagebox
import urllib.request
import urllib.error
from urllib.parse import urlsplit

DEFAULT_URL = 'http://localhost:8000/api/data'
#DEFAULT_KEY = '55491bfb00e1c23b4ec396e25d5238440446a43ef82f41bcf494315458090e17'
DEFAULT_KEY = 'f95204debd90e8277adf4a7b59024ef54b5acc02ac47731fec07c166a4bd023f'


def build_payload(device, sensor, value, count, interval):
    device, sensor = device.strip(), sensor.strip()
    if not device or not sensor or len(device) > 64 or len(sensor) > 64:
        raise ValueError('设备和传感器名称必须为 1～64 个字符')
    value = float(value)
    count, interval = int(count), int(interval)
    if not math.isfinite(value):
        raise ValueError('测量值必须为有限数字')
    if not 1 <= count <= 500:
        raise ValueError('上传点数必须在 1～500 之间')
    if not 0 <= interval <= 86400000 or (count - 1) * interval > 86400000:
        raise ValueError('采样间隔无效，最大历史跨度为 24 小时')
    return {'device': device, 'readings': [
        {'sensor': sensor, 'value': round(value + 2 * math.sin(i / 5), 3),
         'age_ms': (count - i - 1) * interval}
        for i in range(count)
    ]}


class UploadApp:
    def __init__(self, root):
        self.root = root
        root.title('ESP32 测量数据上传测试工具')
        root.geometry('780x670')
        root.minsize(560, 540)
        self.vars = {
            'url': tk.StringVar(value=DEFAULT_URL),
            'key': tk.StringVar(value=DEFAULT_KEY),
            'device': tk.StringVar(value='esp32-test'),
            'sensor': tk.StringVar(value='temperature'),
            'value': tk.StringVar(value='25.5'),
            'count': tk.StringVar(value='60'),
            'interval': tk.StringVar(value='1000'),
            'timeout': tk.StringVar(value='15'),
        }
        frame = ttk.Frame(root, padding=16)
        frame.pack(fill='both', expand=True)
        frame.columnconfigure(1, weight=1)
        labels = [
            ('url', 'POST 接口地址'), ('key', 'ESP32 API Key'),
            ('device', '设备名称'), ('sensor', '传感器名称'),
            ('value', '最新测量值'), ('count', '模拟点数 (1～500)'),
            ('interval', '采样间隔 (毫秒)'), ('timeout', '请求超时 (秒)'),
        ]
        for row, (name, label) in enumerate(labels):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky='w', pady=5, padx=(0, 12))
            entry = ttk.Entry(frame, textvariable=self.vars[name], show='*' if name == 'key' else '')
            entry.grid(row=row, column=1, sticky='ew', pady=5)
        ttk.Label(frame, text='API Key 仅用于本次请求；也可预先设置本机 API_KEY 环境变量。', foreground='#666').grid(
            row=8, column=0, columnspan=2, sticky='w', pady=(3, 8))
        buttons = ttk.Frame(frame)
        buttons.grid(row=9, column=0, columnspan=2, sticky='ew', pady=8)
        self.send_button = ttk.Button(buttons, text='上传测试数据', command=self.upload)
        self.send_button.pack(side='left', padx=(0, 10))
        ttk.Button(buttons, text='预览 JSON', command=self.preview).pack(side='left', padx=(0, 10))
        ttk.Button(buttons, text='随机测量值', command=self.random_value).pack(side='left', padx=(0, 10))
        ttk.Button(buttons, text='清空日志', command=lambda: self.set_log('')).pack(side='left')
        self.status = tk.StringVar(value='准备就绪。点击“预览 JSON”不会上传数据。')
        ttk.Label(frame, textvariable=self.status, wraplength=700).grid(row=10, column=0, columnspan=2, sticky='w', pady=8)
        ttk.Label(frame, text='请求预览 / 响应日志').grid(row=11, column=0, columnspan=2, sticky='w')
        log_frame = ttk.Frame(frame)
        log_frame.grid(row=12, column=0, columnspan=2, sticky='nsew')
        frame.rowconfigure(12, weight=1)
        self.log = tk.Text(log_frame, wrap='word', height=12, state='disabled')
        scroll = ttk.Scrollbar(log_frame, orient='vertical', command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        self.log.pack(side='left', fill='both', expand=True)
        scroll.pack(side='right', fill='y')
        self.root.bind('<Control-Return>', lambda _event: self.upload())

    def set_log(self, text):
        self.log.configure(state='normal')
        self.log.delete('1.0', 'end')
        self.log.insert('end', text)
        self.log.configure(state='disabled')

    def inputs(self):
        v = {name: var.get() for name, var in self.vars.items()}
        url = v['url'].strip()
        parts = urlsplit(url)
        if parts.scheme not in ('http', 'https') or not parts.netloc or parts.username or parts.password:
            raise ValueError('请输入有效的 http(s) POST 地址')
        timeout = float(v['timeout'])
        if not math.isfinite(timeout) or not 0 < timeout <= 120:
            raise ValueError('超时必须在 0～120 秒之间')
        return url, v['key'].strip(), timeout, build_payload(
            v['device'], v['sensor'], v['value'], v['count'], v['interval'])

    def preview(self):
        try:
            url, _key, _timeout, payload = self.inputs()
            self.set_log('POST ' + url + '\nContent-Type: application/json\nX-API-Key: [已隐藏]\n\n' +
                         json.dumps(payload, ensure_ascii=False, indent=2))
            self.status.set('预览完成，未发送请求。')
        except (ValueError, OverflowError) as error:
            messagebox.showerror('输入错误', str(error))

    def random_value(self):
        import random
        self.vars['value'].set(f'{random.uniform(18, 33):.2f}')
        self.status.set('已生成随机测量值。')

    def upload(self):
        try:
            url, key, timeout, payload = self.inputs()
            if not key:
                raise ValueError('请填写 ESP32 API Key')
        except (ValueError, OverflowError) as error:
            messagebox.showerror('输入错误', str(error))
            return
        self.send_button.configure(state='disabled')
        self.status.set('正在上传，请稍候...')
        self.set_log(f'POST {url}\n设备：{payload["device"]}；数据点数：{len(payload["readings"])}\n')
        threading.Thread(target=self._worker, args=(url, key, timeout, payload), daemon=True).start()

    def _worker(self, url, key, timeout, payload):
        req = urllib.request.Request(url, data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                                     headers={'Content-Type': 'application/json', 'X-API-Key': key}, method='POST')
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                code = response.status
                body = response.read(8192).decode('utf-8', errors='replace')
            status = f'上传成功：HTTP {code}'
        except urllib.error.HTTPError as error:
            code = error.code
            body = error.read(8192).decode('utf-8', errors='replace')
            status = f'上传失败：HTTP {code}'
            if code == 401:
                status += '，请检查 API Key'
            elif code == 404:
                status += '，请检查接口路径'
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            status = '网络请求失败'
            body = str(error)
        self.root.after(0, lambda: self._complete(status, body))

    def _complete(self, status, body):
        self.status.set(status)
        self.set_log(status + '\n\n服务器响应：\n' + body)
        self.send_button.configure(state='normal')


def main():
    root = tk.Tk()
    UploadApp(root)
    root.mainloop()


if __name__ == '__main__':
    main()
