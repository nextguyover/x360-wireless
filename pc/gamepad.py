# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 nextguyover
"""Use a wireless Xbox 360 controller on a PC, through the ESP32. THE ESP32 TRANSMITS while this runs.

gamepad.py [--port COM7]      Windows with the ViGEmBus driver, or Linux. See pc/README.md.
"""
import argparse,json,queue,signal,sys,threading,time
try:
    import tkinter as tk
    from tkinter import messagebox
except ImportError:tk=messagebox=None # Then only --no-window works.
from collections import deque
from datetime import datetime
from pathlib import Path
import link
if sys.platform=='linux':import chatpad_linux as chatpad,virtual_pad_linux as virtual_pad
else:import virtual_pad;chatpad=None
from virtual_pad import NEUTRAL,encode

SILENCE=1. # Seconds without a word from the ESP32 until everything is released. It speaks five times a second.
CHATPAD_SILENCE=4. # Seconds until a chatpad counts as taken off. It speaks once a second.
RUMBLE_LIMIT=30. # Windows can leave the vibration of a killed game on, and hides it when a game repeats a level. So stop unchanged levels.

class Asks:
    """Lines for the ESP32, in place of a queue. Of the vibration only the latest levels count, and only if they changed."""
    def __init__(self):
        self.lock=threading.Lock();self.lines=deque();self.want=[(0,0)]*link.PLACES;self.sent=list(self.want)
    def put(self,line):
        with self.lock:self.lines.append(line)
    def motors(self,left,right,number=0):
        with self.lock:self.want[number]=(left,right)
    def empty(self):
        with self.lock:return not self.lines and self.want==self.sent
    def get(self):
        with self.lock:
            if self.lines and self.want==self.sent:return self.lines.popleft()
            n=next(k for k in range(link.PLACES) if self.want[k]!=self.sent[k]);self.sent[n]=self.want[n]
            return 'V%s %d %d'%(n+1 if n else '',*self.sent[n])

class Slot:
    """One wireless controller and its virtual one, which is plugged in only while the wireless one is connected."""
    def __init__(self,asks,make,number=0,keyboard=None):
        self.asks,self.make,self.number=asks,make,number;self.state=0;self.battery=None
        self.plug=keyboard;self.keyboard=None;self.typed=-100
        self.pad=self.token=None;self.lock=threading.Lock();self.moved=0;self.tried=-100;self.last=NEUTRAL;self.error=''
    def connect(self):
        if self.pad:return
        self.tried=time.monotonic();self.token=token=object()
        try:self.pad=self.make(lambda large,small:self.rumble(token,large,small));self.error=''
        except Exception as exc:self.token=None;self.error=str(exc)
    def rumble(self,token,large,small):
        with self.lock:
            if token is not self.token:return # From a virtual controller that is gone.
            self.moved=time.monotonic();self.asks.motors(large,small,self.number) # The left motor is the large one.
    def update(self,report):
        self.last=report
        if not self.pad and time.monotonic()-self.tried>1:self.connect()
        if not self.pad:return
        try:self.pad.update(report)
        except Exception as exc:self.release();self.error=str(exc)
    def type(self,body):
        """Five bytes from the chatpad. It becomes a keyboard once it has been started."""
        now=time.monotonic()
        try:
            if self.plug and not self.keyboard and now-self.typed>1 and body[:2]!=b'\xf0\3':self.typed=now;self.keyboard=self.plug(self.number);self.error=''
            if self.keyboard:self.typed=now;self.keyboard.update(body)
        except Exception as exc:self.unplug();self.error=str(exc)
    def unplug(self):
        keyboard,self.keyboard=self.keyboard,None
        if keyboard:keyboard.close()
    def release(self):
        """Everything up, motors off, unplugged."""
        self.unplug()
        with self.lock:self.token=None;self.asks.motors(0,0,self.number)
        pad,self.pad,self.last=self.pad,None,NEUTRAL
        if pad:pad.close()
    def tick(self,now):
        if self.keyboard and now-self.typed>CHATPAD_SILENCE:self.unplug()
        with self.lock:
            if self.asks.want[self.number]!=(0,0) and now-self.moved>RUMBLE_LIMIT:self.asks.motors(0,0,self.number)

class Bridge:
    """One run of the ESP32: its events go to the virtual controllers, the games' vibration goes back."""
    def __init__(self,port,log=None,make=virtual_pad.Pad,monitor=None,keyboard=chatpad and chatpad.Keyboard):
        self.asks=Asks();self.slots=[Slot(self.asks,make,k,keyboard) for k in range(link.PLACES)] # Events carry the number as 'pad'.
        self.events=queue.Queue();self.stop=threading.Event();self.done=threading.Event()
        self.state=None;self.message='Starting the radio on '+port;self.error='';self.counts=deque(maxlen=26);self.heard=time.monotonic()
        self.reader=threading.Thread(target=monitor or link.monitor,args=(port,log,self.events,self.stop,self.asks),daemon=True)
        self.worker=threading.Thread(target=self._work,daemon=True)
        self.reader.start();self.worker.start()
    @property
    def connected(self):return [s for s in self.slots if s.state==5]
    @property
    def ended(self):return self.state==-1 or bool(self.error)
    def _work(self):
        while not self.done.is_set():
            try:e=self.events.get(timeout=.1)[1]
            except queue.Empty:e=None
            now=time.monotonic()
            if e:self._handle(e,now)
            if now-self.heard>SILENCE:
                for s in self.connected:
                    s.asks.motors(0,0,s.number);s.unplug()
                    if s.last!=NEUTRAL:s.update(NEUTRAL)
            for s in self.slots:s.tick(now)
        for s in self.slots:s.release()
    def _handle(self,e,now):
        kind=e['kind'];slot=self.slots[e.get('pad',0)]
        if kind in('packet','counts','item','link','chatpad'):self.heard=now
        if kind=='packet':
            if e['report'] and slot.state==5:slot.update(encode(e['report']))
        elif kind=='chatpad':
            if slot.state==5:slot.type(e['body'])
        elif kind=='link':
            if e['state']<0: # The run has ended.
                self.state=-1
                for s in self.slots:s.state=0;s.release()
                return
            before=len(self.connected);slot.state=e['state'];self.state=max(s.state for s in self.slots)
            if slot.state==5:slot.connect()
            else:slot.release();slot.battery=None
            if len(self.connected)!=before:self.counts.clear()
        elif kind=='counts':self.counts.append(e)
        elif kind=='item':
            if e['number']==1:slot.battery=link.battery_percent(e['value'])
        elif kind=='status':self.message=e['message']
        elif kind=='fatal':self.error=e['message'];self.state=-1;[s.release() for s in self.slots]
    def received(self):
        """Share of the controllers' packets that arrived in the last seconds, in percent."""
        c=list(self.counts)
        return 100*(c[-1]['intact']-c[0]['intact'])/max(1,c[-1]['expected']-c[0]['expected']) if len(c)>1 else None
    def close(self):
        """Releases the virtual controllers first, then stops the motors, then the radio."""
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
    def __init__(self,root,output,port=None,make=virtual_pad.Pad,monitor=None,check=virtual_pad.Pad.check,look=link.find,present=link.ports,sure=messagebox and messagebox.askyesno,logs=None):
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
            asks,on=self.bridge.asks,self.bridge.connected
            for s in on:s.moved=time.monotonic();asks.motors(160,160,s.number)
            self.root.after(500,lambda:[asks.motors(0,0,s.number) for s in on])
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
        on=b.connected if b else [];error=next((s.error for s in b.slots if s.error),'') if b else ''
        self.title.config(text='No controller' if not on else 'Controller connected' if len(on)==1 else f'{len(on)} controllers connected',fg=MINT if on else INK)
        self.status.config(text=(error or (self.note[0] if not on and b.state==0 and time.monotonic()<self.note[1] else '')+b.message) if b else 'Switch the controller on with Guide, near the ESP32' if self.adding else 'Looking for the ESP32' if self.busy else self.problem or 'Stopped',fg=GOLD if not on or error else DIM)
        keys,sticks=words(on[0].last if on else NEUTRAL)
        if len(on)>1:keys,sticks='\n'.join(f'{s.number+1}   {words(s.last)[0]}' for s in on),'' # A line for each.
        self.keys.config(text=keys if on else '');self.sticks.config(text=sticks if on else '')
        rate=b.received() if on else None
        self.radio.config(text=(f'{self.current}   /   TRANSMITTING' if b and b.state is not None and b.state>=0 else 'TRANSMITTING' if self.adding else 'Radio off')+(f'   /   {rate:.0f}% received' if rate is not None else '')
                          +('   /   Battery '+', '.join(f'{s.battery}%' for s in on if s.battery is not None) if any(s.battery is not None for s in on) else ''))
        for name,use in(('Pair',b and len(on)<link.PLACES),('Vibrate',on),('Controller off',on),('Clear paired',not self.busy),('Add controller',not self.busy and not on),('Stop',not self.busy or self.adding)):self.buttons[name].config(state='normal' if use else 'disabled')
        self.buttons['Stop'].config(text='Stop' if b or self.adding else 'Start')
        self.root.after(50,self.tick)

def no_window(output,port=None,logs=None,make=virtual_pad.Pad,check=virtual_pad.Pad.check,monitor=None,say=lambda text:print(text,flush=True)):
    """Gamepad Bridge in a terminal or as a service. Enter opens pairing. Ends with Ctrl+C or SIGTERM, and waits for the ESP32 if it is unplugged."""
    settings=output/'gamepad.json';bridge=None;told=''
    def tell(text):
        nonlocal told
        if text!=told:say(text);told=text
    def end(*_):raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,end)
    def enter():
        for _ in sys.stdin:
            if bridge:bridge.asks.put('PAIR')
    if sys.stdin:threading.Thread(target=enter,daemon=True).start()
    try:
        check()
        while True:
            try:saved=json.loads(settings.read_text())['port']
            except(OSError,ValueError,KeyError,TypeError):saved=None
            try:found=port or link.find(saved)
            except RuntimeError as exc:tell(str(exc));time.sleep(2);continue
            try:output.mkdir(parents=True,exist_ok=True);settings.write_text(json.dumps(dict(port=found)))
            except OSError:pass # A read-only system, such as a MiSTer. Then it looks for the ESP32 each time.
            bridge=Bridge(found,logs and logs/datetime.now().strftime('%Y%m%d-%H%M%S-%f.jsonl'),make,monitor)
            while not bridge.ended:
                if not bridge.events.empty():time.sleep(.01);continue # First all that belongs together.
                on=bridge.connected;error=next((s.error for s in bridge.slots if s.error),'')
                tell(error or bridge.message+(' ('+', '.join(str(s.number+1) for s in on)+')' if on else ''));time.sleep(.1)
            tell(bridge.error or bridge.message);bridge.close();bridge=None;time.sleep(2)
    except KeyboardInterrupt:pass
    finally:
        if bridge:bridge.close()
    tell('Stopped')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--port',help='for example COM7. Without it, the program looks for the ESP32')
    p.add_argument('--log',type=Path,metavar='FOLDER',help='keep a log of every run there')
    p.add_argument('--no-window',action='store_true',help='run in the terminal, for example on a PC without a desktop. Enter opens pairing')
    a=p.parse_args()
    if a.no_window:
        try:no_window(link.HOME,a.port,a.log)
        except virtual_pad.NoDriver as exc:sys.exit(str(exc))
        sys.exit()
    if not tk:sys.exit('Python has no tkinter here. Install it (python3-tk), or use --no-window')
    root=tk.Tk();App(root,link.HOME,a.port,logs=a.log);root.mainloop()
