# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 nextguyover
"""Use a wireless Xbox 360 controller on a PC, through the ESP32. THE ESP32 TRANSMITS while this runs.

gamepad.py [--port COM7]      Windows, with the ViGEmBus driver. See pc/README.md.
"""
import argparse,json,queue,threading,time
import tkinter as tk
from tkinter import messagebox
from collections import deque
from datetime import datetime
from pathlib import Path
import link,virtual_pad
from virtual_pad import NEUTRAL,encode

SILENCE=1. # Seconds without a word from the ESP32 until everything is released. It speaks five times a second.
RUMBLE_LIMIT=30. # Windows can leave the vibration of a killed game on, and hides it when a game repeats a level. So stop unchanged levels.

class Asks:
    """Lines for the ESP32, in place of a queue. Of the vibration only the latest levels count, and only if they changed."""
    def __init__(self):
        self.lock=threading.Lock();self.lines=deque();self.want=self.sent=(0,0)
    def put(self,line):
        with self.lock:self.lines.append(line)
    def motors(self,left,right):
        with self.lock:self.want=(left,right)
    def empty(self):
        with self.lock:return not self.lines and self.want==self.sent
    def get(self):
        with self.lock:
            if self.lines and self.want==self.sent:return self.lines.popleft()
            self.sent=self.want
            return 'V %d %d'%self.sent

class Slot:
    """One wireless controller and its virtual one, which is plugged in only while the wireless one is connected."""
    def __init__(self,asks,make):
        self.asks,self.make=asks,make
        self.pad=self.token=None;self.lock=threading.Lock();self.moved=0;self.tried=-100;self.last=NEUTRAL;self.error=''
    def connect(self):
        if self.pad:return
        self.tried=time.monotonic();self.token=token=object()
        try:self.pad=self.make(lambda large,small:self.rumble(token,large,small));self.error=''
        except Exception as exc:self.token=None;self.error=str(exc)
    def rumble(self,token,large,small):
        with self.lock:
            if token is not self.token:return # From a virtual controller that is gone.
            self.moved=time.monotonic();self.asks.motors(large,small) # The left motor is the large one.
    def update(self,report):
        self.last=report
        if not self.pad and time.monotonic()-self.tried>1:self.connect()
        if not self.pad:return
        try:self.pad.update(report)
        except Exception as exc:self.release();self.error=str(exc)
    def release(self):
        """Everything up, motors off, unplugged."""
        with self.lock:self.token=None;self.asks.motors(0,0)
        pad,self.pad,self.last=self.pad,None,NEUTRAL
        if pad:pad.close()
    def tick(self,now):
        with self.lock:
            if self.asks.want!=(0,0) and now-self.moved>RUMBLE_LIMIT:self.asks.motors(0,0)

class Bridge:
    """One run of the ESP32: its events go to the virtual controller, the game's vibration goes back."""
    def __init__(self,port,log=None,make=virtual_pad.Pad,monitor=None):
        self.asks=Asks();self.slots=[Slot(self.asks,make)] # Up to four later. An event may then carry its number as 'pad'.
        self.events=queue.Queue();self.stop=threading.Event();self.done=threading.Event()
        self.state=None;self.message='Starting the radio on '+port;self.error='';self.battery=None;self.counts=deque(maxlen=26);self.heard=time.monotonic()
        self.reader=threading.Thread(target=monitor or link.monitor,args=(port,log,self.events,self.stop,self.asks),daemon=True)
        self.worker=threading.Thread(target=self._work,daemon=True)
        self.reader.start();self.worker.start()
    @property
    def ended(self):return self.state==-1 or bool(self.error)
    def _work(self):
        while not self.done.is_set():
            try:e=self.events.get(timeout=.1)[1]
            except queue.Empty:e=None
            now=time.monotonic()
            if e:self._handle(e,now)
            if self.state==5 and now-self.heard>SILENCE:
                for s in self.slots:
                    s.asks.motors(0,0)
                    if s.last!=NEUTRAL:s.update(NEUTRAL)
            for s in self.slots:s.tick(now)
        for s in self.slots:s.release()
    def _handle(self,e,now):
        kind=e['kind'];slot=self.slots[e.get('pad',0)]
        if kind in('packet','counts','item','link'):self.heard=now
        if kind=='packet':
            if e['report'] and self.state==5:slot.update(encode(e['report']))
        elif kind=='link':
            self.state=e['state']
            if self.state==5:slot.connect()
            else:slot.release();self.battery=None;self.counts.clear()
        elif kind=='counts':self.counts.append(e)
        elif kind=='item':
            if e['number']==1:self.battery=link.battery_percent(e['value'])
        elif kind=='status':self.message=e['message']
        elif kind=='fatal':self.error=e['message'];self.state=-1;slot.release()
    def received(self):
        """Share of the controller's packets that arrived in the last seconds, in percent."""
        c=list(self.counts)
        return 100*(c[-1]['intact']-c[0]['intact'])/max(1,c[-1]['slots']-c[0]['slots']) if len(c)>1 else None
    def close(self):
        """Releases the virtual controller first, then stops the motors, then the radio."""
        self.done.set();self.worker.join(3)
        end=time.monotonic()+.4
        while not self.ended and not self.asks.empty() and time.monotonic()<end:time.sleep(.01)
        self.stop.set();self.reader.join(3)

BG,PANEL,INK,DIM,MINT,GOLD='#0d151c','#1a2934','#eff7fa','#a4bac9','#6fedbb','#ffcc77'
def words(report):
    """What is pressed, for the window."""
    keys=int.from_bytes(report[:2],'little');out=[k for k,bit in virtual_pad.BUTTONS.items() if keys&bit]
    out+=[f'{k} {v}' for k,v in(('LT',report[2]),('RT',report[3])) if v]
    sticks=[int.from_bytes(report[k:k+2],'little',signed=True) for k in(4,6,8,10)]
    return '  '.join(out) or 'Nothing pressed','Sticks   %+d %+d   /   %+d %+d'%tuple(sticks)

class App:
    def __init__(self,root,output,port=None,make=virtual_pad.Pad,monitor=None,check=virtual_pad.Pad.check,look=link.find,present=link.ports,sure=messagebox.askyesno,logs=None):
        self.root,self.output,self.port,self.make,self.monitor,self.check,self.look,self.present,self.sure=root,output,port,make,monitor,check,look,present,sure
        self.settings=output/'gamepad.json';self.bridge=None;self.found=queue.Queue();self.busy=False;self.problem='';self.lost=None;self.closing=False;self.note=('',0);self.logs=logs;self.adding=None
        root.title('Gamepad Bridge');root.configure(bg=BG);root.resizable(False,False);root.protocol('WM_DELETE_WINDOW',self.close)
        def label(size,color=INK,weight='normal'):
            w=tk.Label(root,bg=BG,fg=color,font=('Segoe UI',-size,weight),anchor='w',width=1,justify='left',wraplength=640);w.pack(fill='x',padx=22,pady=(8,0));return w
        self.title=label(19,INK,'bold');self.status=label(14,DIM);self.keys=label(14);self.sticks=label(12,DIM);self.radio=label(12,DIM)
        row=tk.Frame(root,bg=BG);row.pack(padx=18,pady=16);self.buttons={}
        for name,act in(('Add controller',self.add),('Pair',self.pair),('Vibrate',self.vibrate),('Controller off',lambda:self.ask('OFF')),('Clear paired',self.clear),('Stop',self.toggle)):
            b=tk.Button(row,text=name,command=act,width=12,relief='flat',bg=PANEL,fg=INK,activebackground=MINT,disabledforeground='#50626e',font=('Segoe UI',-13));b.pack(side='left',padx=4);self.buttons[name]=b
        self.start();self.tick()
    def start(self,clear=False,connect=True,add=False):
        """Looks for the driver and the ESP32 in the background, clears the paired controllers or adds one if asked to, then connects."""
        if self.busy:return
        self.busy=True;self.problem='';self.lost=None
        try:saved=json.loads(self.settings.read_text())['port']
        except(OSError,ValueError,KeyError,TypeError):saved=None
        def work():
            try:
                if connect:self.check()
                port=self.port or self.look(saved)
                if add:
                    self.adding=threading.Event()
                    try:link.add(port,stop=self.adding.is_set)
                    finally:self.adding=None
                    self.note=('Controller added. ',time.monotonic()+15)
                if clear:link.forget(port);self.note=('Paired controllers cleared. ',time.monotonic()+15)
                self.found.put((port,'') if connect else (None,'Paired controllers cleared'))
            except Exception as exc:self.found.put((None,str(exc)))
        threading.Thread(target=work,daemon=True).start()
    def halt(self):
        bridge,self.bridge=self.bridge,None
        if bridge:bridge.close()
    def toggle(self):
        if self.adding:self.adding.set();return
        if self.bridge:self.halt()
        else:self.start()
    def add(self):
        if self.busy:return
        self.halt();self.start(add=True)
    def clear(self):
        if self.busy or not self.sure('Clear paired controllers','The ESP32 will forget every paired controller. To use one again, click Add controller or Pair.\n\nClear them?',icon='warning',default='no'):return
        going=bool(self.bridge);self.halt();self.start(True,going)
    def pair(self):
        self.ask('PAIR')
    def ask(self,line):
        if self.bridge:self.bridge.asks.put(line)
    def vibrate(self):
        if self.bridge:
            asks=self.bridge.asks;asks.motors(160,160);self.bridge.slots[0].moved=time.monotonic();self.root.after(500,lambda:asks.motors(0,0))
    def close(self):
        self.closing=True
        if self.adding:self.adding.set() # It ends within one run of 3 s, and so does the program.
        self.halt();self.root.destroy()
    def tick(self):
        if self.closing:return
        while not self.found.empty():
            port,self.problem=self.found.get();self.busy=False
            if port:
                self.output.mkdir(parents=True,exist_ok=True);self.settings.write_text(json.dumps(dict(port=port)))
                self.current=port;self.bridge=Bridge(port,self.logs and self.logs/datetime.now().strftime('%Y%m%d-%H%M%S-%f.jsonl'),self.make,self.monitor)
        b=self.bridge
        if b and b.ended:
            self.problem=b.error or b.message
            gone=b.error and self.current not in self.present()
            self.halt();b=None
            if gone:self.lost=self.current;self.problem='The ESP32 was unplugged. Waiting for it'
        if self.lost and self.lost in self.present():self.start() # Plugged in again.
        slot=b.slots[0] if b else None;on=bool(b and b.state==5)
        self.title.config(text='Controller connected' if on else 'No controller',fg=MINT if on else INK)
        self.status.config(text=(slot.error or (self.note[0] if not on and b.state==0 and time.monotonic()<self.note[1] else '')+b.message) if b else 'Switch the controller on with Guide, near the ESP32' if self.adding else 'Looking for the ESP32' if self.busy else self.problem or 'Stopped',fg=GOLD if not on or slot.error else DIM)
        keys,sticks=words(slot.last if on else NEUTRAL)
        self.keys.config(text=keys if on else '');self.sticks.config(text=sticks if on else '')
        rate=b.received() if on else None
        self.radio.config(text=(f'{self.current}   /   TRANSMITTING' if b and b.state is not None and b.state>=0 else 'TRANSMITTING' if self.adding else 'Radio off')+(f'   /   {rate:.0f}% received' if rate is not None else '')
                          +(f'   /   Battery {b.battery}%' if on and b.battery is not None else ''))
        for name,use in(('Pair',b and not on),('Vibrate',on),('Controller off',on),('Clear paired',not self.busy),('Add controller',not self.busy and not on),('Stop',not self.busy or self.adding)):self.buttons[name].config(state='normal' if use else 'disabled')
        self.buttons['Stop'].config(text='Stop' if b or self.adding else 'Start')
        self.root.after(50,self.tick)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--port',help='for example COM7. Without it, the program looks for the ESP32')
    p.add_argument('--log',type=Path,metavar='FOLDER',help='keep a log of every run there')
    a=p.parse_args()
    root=tk.Tk();App(root,link.HOME,a.port,logs=a.log);root.mainloop()
