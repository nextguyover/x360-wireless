# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 nextguyover
"""Gamepad Bridge against a pretend host that prints what the firmware prints, and a pretend virtual controller. No port, no driver.

test_gamepad.py [FILE.png for a screenshot]
"""
import queue,sys,tempfile,threading,time,tkinter as tk
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pc'))
import subprocess
subprocess.run([sys.executable,str(Path(__file__).resolve().parents[1]/'pc/gamepad.py'),'--help'],check=True,stdout=subprocess.DEVNULL,cwd=tempfile.gettempdir()) # Starts by itself, without this file's paths.
import link,gamepad
from virtual_pad import BUTTONS,NEUTRAL,encode
from link import BUTTON_BITS
said=[];lines=queue.Queue();broken=threading.Event()
class Port:
    def write(self,b):
        said.append(b.decode().strip())
        if b==b'STOP\n':lines.put('OK')
    def readline(self):
        if broken.is_set():raise OSError('port gone')
        try:t=lines.get(timeout=.02)
        except queue.Empty:return b''
        if isinstance(t,tuple):sent[t[1]]=time.perf_counter();t=t[0]
        return t.encode()+b'\n'
class Host:
    def __init__(self,port):self.s=Port()
    def __enter__(self):return self
    def __exit__(self,*_):pass
    def ready(self,*a,**k):pass
    def ask(self,line,timeout=0):
        said.append(line)
        if line=='FORGET':
            if stuck:raise RuntimeError('no answer []')
            memory[0]=0
        return ['xbox360-host 13 radio off connect 1',f'PAIRED {memory[0]} learned 0 fixed 0 light 0']
    def send(self,line):said.append(line)
stuck=[];memory=[2] # Paired controllers in the simulated host.
link.Host=Host
sent={};got=[];pads=[]
class Pad:
    def __init__(self,on_rumble):self.on_rumble,self.all,self.open=on_rumble,[],True;pads.append(self)
    def update(self,r):assert self.open;self.all.append(r);got.append((time.perf_counter(),r))
    def close(self):self.open=False
def wait(check,what='',seconds=3):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        if check():return
        time.sleep(.002)
    raise AssertionError(what or [said[-5:],pads and pads[-1].all[-3:]])
def body(keys=0,lt=0,rt=0,*sticks):return bytes([keys>>8,keys&255,lt,rt])+b''.join(k.to_bytes(2,'little',signed=True) for k in(sticks or(0,)*4))
def report(b,slot=1):return f'R {slot} 5 '+b.hex()

# Every input. The controller's own twelve bytes are what Windows expects, apart from nothing.
for byte,mask,name in BUTTON_BITS:
    raw=bytearray(12);raw[byte]=mask;assert encode(link.unpack(raw))==bytes(raw) and int.from_bytes(raw[:2],'little')==BUTTONS[name],name
assert len(BUTTON_BITS)==len(BUTTONS)==15
raw=body(0,1,255,-32768,32767,-2,258);assert encode(link.unpack(raw))==raw

# Asks: the latest levels only, only changes.
a=gamepad.Asks();assert a.empty();a.motors(9,9);a.motors(200,10);a.put('OFF');assert a.get()=='V 200 10' and a.get()=='OFF' and a.empty()
a.motors(200,10);assert a.empty();a.motors(0,0);assert a.get()=='V 0 0' and a.empty()
a.motors(1,2,3);a.motors(3,4,1);assert [a.get(),a.get()]==['V2 3 4','V4 1 2'] and a.empty()

folder=Path(tempfile.mkdtemp())
link.HOME=folder/'home'
def bridge(name):return gamepad.Bridge('COM7',folder/f'{name}.jsonl',Pad)
who='11'*8;gamepad.RUMBLE_LIMIT=.5;gamepad.SILENCE=.4
def alive(slot=1):lines.put(f'T {slot} state 5 found 1 intact 1 fixed 0 late 0')
b=bridge('a');wait(lambda:any(x.startswith('LIVE') for x in said))
lines.put(report(body(0x0010)));time.sleep(.1);assert not pads # Not connected, no controller.
lines.put('L 300 4 '+who);lines.put('L 301 5 '+who);wait(lambda:pads and pads[0].open)
lines.put('I 305 5 13e2');wait(lambda:b.slots[0].battery==100)
assert [link.battery_percent(k<<6|0x13) for k in range(4)]==[25,50,75,100]
lines.put(report(raw));wait(lambda:pads[0].all[-1:]==[raw])
pads[0].on_rumble(200,30);wait(lambda:'V 200 30' in said) # Left is the large motor.
n=len(said);pads[0].on_rumble(200,30);alive();time.sleep(.1);assert not [x for x in said[n:] if x.startswith('V')]
for _ in range(4):alive();time.sleep(.2) # A killed game.
wait(lambda:said.count('V 0 0')==1)
lines.put(report(raw));wait(lambda:pads[0].all[-1]==raw);wait(lambda:pads[0].all[-1]==NEUTRAL,'silent host leaves buttons down')

# Lost with a button down and the motors on: all released, unplugged, late words ignored. Then a new controller.
lines.put(report(raw));pads[0].on_rumble(90,0);wait(lambda:'V 90 0' in said and pads[0].all[-1]==raw)
n=len(said);lines.put('L 900 0 '+who+' 3');wait(lambda:not pads[0].open and 'V 0 0' in said[n:])
lines.put(report(raw));pads[0].on_rumble(255,255);time.sleep(.1);assert len(pads)==1 and 'V 255 255' not in said
lines.put('L 950 5 '+who);wait(lambda:len(pads)==2 and pads[1].open);assert not pads[1].all

# Delay from the serial line to the virtual controller, with a new report in every 8 ms slot.
got.clear()
for k in range(250):lines.put((report(body(0,0,0,k+1,0,0,0)),k));time.sleep(.008)
wait(lambda:len(got)==250);assert [r for _,r in got]==[body(0,0,0,k+1,0,0,0) for k in range(250)] # None missing, in order.
delay=sorted((t-sent[k])*1000 for k,(t,_) in enumerate(got));print(f'Serial line to virtual controller: {delay[125]:.2f} ms median, {delay[247]:.2f} ms at 99%')
assert delay[125]<4

# Closing with everything held: V 0 0 goes out before STOP.
lines.put(report(raw));pads[1].on_rumble(70,70);wait(lambda:'V 70 70' in said);n=len(said);b.close()
assert not pads[1].open and said[n:].index('V 0 0')<said[n:].index('STOP') and 'RESET' in said and not b.reader.is_alive(),said[n:]

# The driver fails while playing: unplugged, tried again.
class Bad(Pad):
    def update(self,r):
        if len(pads)==3:raise RuntimeError('driver gone')
        super().update(r)
b=gamepad.Bridge('COM7',None,Bad);lines.put('L 1 5 '+who);wait(lambda:len(pads)==3)
lines.put(report(raw));wait(lambda:not pads[2].open and 'driver gone' in b.slots[0].error)
b.slots[0].tried=0;lines.put(report(raw));wait(lambda:len(pads)==4 and pads[3].all[-1:]==[raw] and not b.slots[0].error);b.close()

# Four at once: each has its own virtual controller, its own vibration, and leaves alone.
said.clear();first=len(pads);b=gamepad.Bridge('COM7',None,Pad);lines.put('L 1 5 '+who)
for k in(2,3,4):lines.put(f'L{k} {k} 5 '+who);lines.put(f'I{k} {k} 5 1{k-1}'+'{:x}'.format((k-1)<<2|1)+'3')
wait(lambda:len(pads)==first+4 and len(b.connected)==4);four=pads[first:];assert [s.pad for s in b.slots]==four
for k in range(4):lines.put(f"R{k+1 if k else ''} 9 5 "+body(0x10<<k).hex())
wait(lambda:all(p.all for p in four));assert [p.all for p in four]==[[body(0x10<<k)] for k in range(4)]
four[2].on_rumble(5,6);four[0].on_rumble(7,8);wait(lambda:{'V3 5 6','V 7 8'}<=set(said))
lines.put('T 100 state 5 found 1 intact 0 fixed 0 late 0');lines.put('T 125 state 5 found 1 intact 99 fixed 0 late 0');wait(lambda:len(b.counts)==2);assert b.received()==99
lines.put('L2 200 0 '+who+' 3');wait(lambda:not four[1].open);assert [p.open for p in four]==[True,False,True,True] and b.state==5 and b.message=='Controller lost. 3 controllers connected',b.message
n=len(said);b.close();assert not any(p.open for p in four) and {'V3 0 0','V 0 0'}<=set(said[n:said.index('STOP')])

# The window: connects, pairs, survives unplugging the ESP32, and explains a missing driver.
said.clear();answer=[False];here=['COM7'];gamepad.SILENCE=5
root=tk.Tk();app=gamepad.App(root,folder/'out',make=Pad,check=lambda:None,look=lambda saved:'COM7',present=lambda:here,sure=lambda *a,**k:answer[0])
def until(check,seconds=4):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        root.update()
        if check():return
        time.sleep(.01)
    raise AssertionError([w.cget('text') for w in(app.title,app.status,app.keys,app.radio)])
until(lambda:'press Guide' in app.status.cget('text') and 'TRANSMITTING' in app.radio.cget('text'))
app.buttons['Pair'].invoke();until(lambda:'PAIR' in said)
lines.put('L 1 5 '+who);lines.put('I 2 5 13e2');lines.put(report(body(0x0111,40,0,-900,12000,0,0)))
for k in range(1,4):lines.put(f'T {25*k} state 5 found {25*k} intact {25*k-(k>2)} fixed 0 late 0')
until(lambda:'A' in app.keys.cget('text').split() and 'LT 40' in app.keys.cget('text') and '98% received' in app.radio.cget('text'))
if len(sys.argv)>1:
    import picture
    picture.save(root,sys.argv[1])
app.buttons['Vibrate'].invoke();until(lambda:'V 160 160' in said and said[-1:]!=['V 160 160'] and 'V 0 0' in said)
app.buttons['Controller off'].invoke();until(lambda:'OFF' in said)
lines.put('L3 90 5 '+who);lines.put('R3 91 5 '+body(0x0020).hex());until(lambda:app.title.cget('text')=='2 controllers connected' and app.keys.cget('text').split('\n')[1:]==['3   B'])
assert app.buttons['Pair'].cget('state')=='normal';lines.put('L3 92 0 '+who+' 2');until(lambda:app.title.cget('text')=='Controller connected')
held=next(p for p in reversed(pads) if p.open);here.clear();broken.set();until(lambda:'Waiting for it' in app.status.cget('text'));assert not held.open
broken.clear();here.append('COM7');until(lambda:app.bridge and app.bridge.state==0)
lines.put('OK');until(lambda:app.status.cget('text').startswith('Not sending') and app.buttons['Stop'].cget('text')=='Start')
def missing():raise RuntimeError('The ViGEmBus driver is not installed')
app.check=missing;n=len(said);app.buttons['Stop'].invoke();until(lambda:'not installed' in app.status.cget('text'));assert len(said)==n # Nothing sent.
app.check=lambda:None;app.buttons['Stop'].invoke();until(lambda:app.bridge and app.bridge.state==0);lines.put('L 1 5 '+who);until(lambda:pads[-1].open)

# Clearing the paired controllers: only after a yes, after the run has ended, then on again. While stopped the radio stays off.
n=len(said);app.buttons['Clear paired'].invoke();root.update();assert 'FORGET' not in said and memory==[2] and pads[-1].open
answer[0]=True;app.buttons['Clear paired'].invoke();assert not pads[-1].open
until(lambda:app.bridge and app.bridge.state==0 and app.status.cget('text').startswith('Paired controllers cleared. Waiting'))
new=said[n:];assert memory==[0] and new.index('STOP')<new.index('RESET')<new.index('FORGET')<new.index('LIVE'),new
app.buttons['Stop'].invoke();until(lambda:not app.bridge);memory[0]=1;n=len(said)
app.buttons['Clear paired'].invoke();until(lambda:app.status.cget('text')=='Paired controllers cleared');assert memory==[0] and 'LIVE' not in said[n:] and not app.bridge
stuck.append(1);memory[0]=1;app.buttons['Clear paired'].invoke();until(lambda:'Could not clear' in app.status.cget('text'));stuck.clear()

# Adding a controller that belongs to an Xbox: found in the third run, remembered, then connected.
app.buttons['Stop'].invoke();app.lost=None;until(lambda:not app.busy)
added=[];real=link.add
link.add=lambda port,stop:added.append((port,stop()))
n=len(said);app.buttons['Add controller'].invoke();until(lambda:app.bridge and app.bridge.state==0 and app.status.cget('text').startswith('Controller added. Waiting'));assert added==[('COM7',False)]
app.buttons['Stop'].invoke();link.add=lambda port,stop:[time.sleep(.01) for _ in iter(stop,True)] and link.oops()
def oops():raise RuntimeError('Stopped')
link.oops=oops;app.buttons['Add controller'].invoke();until(lambda:'Guide' in app.status.cget('text') and app.radio.cget('text')=='TRANSMITTING')
app.buttons['Stop'].invoke();until(lambda:app.status.cget('text')=='Stopped' and not app.busy)
app.close()
text=(folder/'a.jsonl').read_text();assert who not in text and 'R 1 5' in text # The log is without identifiers.
print('Gamepad Bridge passed')
