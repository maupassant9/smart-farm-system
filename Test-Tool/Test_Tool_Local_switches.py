"""Smart Farm switch device simulator, Python standard library only.
Simulates ESP32 command polling and acknowledgements. Never drives GPIO.
"""
import json
import threading
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode

DEFAULT_URL = 'http://192.168.100.23:8000'
DEFAULT_KEY = 'f95204debd90e8277adf4a7b59024ef54b5acc02ac47731fec07c166a4bd023f'
#DEFAULT_KEY = '55491bfb00e1c23b4ec396e25d5238440446a43ef82f41bcf494315458090e17'

class App:
    def __init__(self, root):
        self.root = root
        root.title('Smart Farm 开关设备测试工具（模拟 ESP32）')
        root.geometry('780x650')
        self.busy = False
        self.commands = []
        self.url = tk.StringVar(value=DEFAULT_URL)
        self.device = tk.StringVar(value='ESP32-01')
        self.key = tk.StringVar(value=DEFAULT_KEY)
        self.selected = tk.StringVar()
        self.state = tk.BooleanVar(value=False)
        self.version = tk.StringVar(value='')
        self.status = tk.StringVar(value='就绪：不会操作真实 GPIO')
        frame = ttk.Frame(root, padding=16)
        frame.pack(fill='both', expand=True)
        for row, (label, var, show) in enumerate([('服务器地址',self.url,None),('设备名称',self.device,None),('ESP32 API Key',self.key,'*')]):
            ttk.Label(frame,text=label).grid(row=row,column=0,sticky='w',pady=5)
            ttk.Entry(frame,textvariable=var,show=show or '',width=72).grid(row=row,column=1,columnspan=3,sticky='ew',pady=5)
        ttk.Button(frame,text='获取待执行指令',command=self.poll).grid(row=3,column=0,columnspan=2,sticky='ew',pady=10)
        ttk.Button(frame,text='预览请求（不发送）',command=self.preview).grid(row=3,column=2,columnspan=2,sticky='ew',pady=10)
        ttk.Label(frame,text='待执行开关指令').grid(row=4,column=0,sticky='w')
        self.listbox = tk.Listbox(frame,height=7,exportselection=False)
        self.listbox.grid(row=5,column=0,columnspan=4,sticky='nsew')
        self.listbox.bind('<<ListboxSelect>>',self.select)
        ttk.Checkbutton(frame,text='模拟实际状态：开启（取消为关闭）',variable=self.state).grid(row=6,column=0,columnspan=3,sticky='w',pady=8)
        ttk.Button(frame,text='确认执行并上报 ACK',command=self.ack).grid(row=6,column=3,sticky='ew')
        ttk.Label(frame,textvariable=self.status).grid(row=7,column=0,columnspan=4,sticky='w',pady=8)
        self.log = scrolledtext.ScrolledText(frame,height=16,wrap='word')
        self.log.grid(row=8,column=0,columnspan=4,sticky='nsew')
        frame.columnconfigure(1,weight=1)
        frame.rowconfigure(8,weight=1)
        self.write('本工具模拟农场 ESP32 轮询和 ACK；网页开启/关闭需在 /switches 页面登录后操作。')
        self.write('注意：ACK 仅为模拟报告，不代表继电器或水泵实际动作。')

    def write(self,text):
        self.log.insert('end',text+'\n')
        self.log.see('end')

    def config(self):
        base=self.url.get().strip().rstrip('/')
        device=self.device.get().strip()
        key=self.key.get().strip()
        if not base.startswith(('https://','http://')) or not device or not key:
            raise ValueError('请填写有效服务器 URL、设备名称和 API Key')
        #if not base.startswith('https://') and not base.startswith('http://localhost') and not base.startswith('http://127.0.0.1'):
        #    raise ValueError('远程服务器必须使用 HTTPS')
        return base,device,key

    def request(self,method,path,key,payload=None):
        body=None if payload is None else json.dumps(payload,ensure_ascii=False).encode('utf-8')
        req=Request(path,data=body,method=method,headers={'X-API-Key':key,'Accept':'application/json',**({'Content-Type':'application/json'} if body else {})})
        try:
            with urlopen(req,timeout=12) as response:
                raw=response.read(200000).decode('utf-8','replace')
                return response.status,raw
        except HTTPError as exc:
            return exc.code,exc.read(3000).decode('utf-8','replace')

    def run(self,work,done):
        if self.busy:return
        self.busy=True
        self.status.set('正在请求服务器...')
        def task():
            try: result=work(); error=None
            except (ValueError,URLError,OSError,TimeoutError) as exc: result=None;error=str(exc)
            except Exception as exc: result=None;error='请求失败：'+str(exc)
            self.root.after(0,lambda:self.finish(result,error,done))
        threading.Thread(target=task,daemon=True).start()

    def finish(self,result,error,done):
        self.busy=False
        if error:
            self.status.set('请求失败')
            self.write('错误：'+error)
        else:
            done(result)

    def poll(self):
        try: base,device,key=self.config()
        except ValueError as exc:messagebox.showerror('参数错误',str(exc));return
        path=base+'/api/device/switches?'+urlencode({'device':device})
        self.run(lambda:self.request('GET',path,key),self.poll_done)

    def poll_done(self,result):
        code,raw=result
        self.write(f'GET /api/device/switches → HTTP {code}\n{raw}')
        self.status.set(f'HTTP {code}')
        self.commands=[];self.listbox.delete(0,'end')
        if code!=200:return
        try:
            commands=json.loads(raw)['commands']
            if not isinstance(commands,list):raise ValueError('commands 非列表')
            for item in commands:
                if not isinstance(item,dict) or not isinstance(item.get('name'),str) or type(item.get('version')) is not int or item.get('desired') not in (0,1):continue
                self.commands.append(item)
                self.listbox.insert('end',f"{item['name']} | 目标={'开' if item['desired'] else '关'} | 版本={item['version']}")
            self.status.set(f'待执行指令：{len(self.commands)} 条')
        except (ValueError,KeyError,TypeError) as exc:self.write('响应解析失败：'+str(exc))

    def select(self,event=None):
        ids=self.listbox.curselection()
        if ids and ids[0]<len(self.commands):
            self.state.set(bool(self.commands[ids[0]]['desired']))

    def ack(self):
        ids=self.listbox.curselection()
        if not ids or ids[0]>=len(self.commands):messagebox.showinfo('提示','请先获取并选择一条指令');return
        try:base,device,key=self.config()
        except ValueError as exc:messagebox.showerror('参数错误',str(exc));return
        item=self.commands[ids[0]]
        payload={'device':device,'name':item['name'],'version':item['version'],'state':self.state.get()}
        if not messagebox.askyesno('确认模拟上报',f"将模拟确认 {item['name']} 为 {'开' if payload['state'] else '关'}，并写入云端状态。继续？"):
            return
        self.run(lambda:self.request('POST',base+'/api/device/switches/ack',key,payload),lambda result:self.ack_done(result,payload))

    def ack_done(self,result,payload):
        code,raw=result
        self.write(f'POST /api/device/switches/ack\n{json.dumps(payload,ensure_ascii=False)}\nHTTP {code}\n{raw}')
        self.status.set(f'ACK HTTP {code}；这只是模拟状态')
        if code==200:self.poll()

    def preview(self):
        try:base,device,key=self.config()
        except ValueError as exc:messagebox.showerror('参数错误',str(exc));return
        self.write('预览：GET '+base+'/api/device/switches?'+urlencode({'device':device})+'\nX-API-Key: [已隐藏]')

if __name__=='__main__':
    root=tk.Tk()
    App(root)
    root.mainloop()
