# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 nextguyover
"""The viewer against a pretend host that prints what the firmware prints. No port, nothing is sent.

test_viewer.py [FOLDER for screenshots]
"""
import queue,sys,tempfile,time,tkinter as tk
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pc'))
import link,viewer
shots=Path(sys.argv[1]) if len(sys.argv)>1 else None
said=[];lines=queue.Queue()
class Port:
    def write(self,b):
        said.append(b.decode().strip())
        if b==b'STOP\n':lines.put('OK')
    def readline(self):
        try:return lines.get(timeout=.02).encode()+b'\n'
        except queue.Empty:return b''
class Host:
    def __init__(self,port):self.s=Port()
    def __enter__(self):return self
    def __exit__(self,*_):pass
    def ready(self,*a,**k):pass
    def ask(self,line,timeout=0):said.append(line);return []
    def send(self,line):said.append(line)
link.Host=Host
link.HOME=Path(tempfile.mkdtemp())
root=tk.Tk();v=viewer.Viewer(root,'COM7')
def run(seconds=.35):
    end=time.time()+seconds
    while time.time()<end:root.update();time.sleep(.01)
def text(k):return v.c.itemcget(k,'text')
def shot(name):
    if shots:
        import picture
        run(.3);picture.save(root,shots/f'{name}.png')
end=time.time()+5
while 'Waiting for a controller' not in text(v.status) and time.time()<end:run(.05)
assert 'TRANSMITTING' in text(v.role) and text(v.note)=='No controller connected';shot('waiting')
who='11'*8
lines.put('L 300 4 '+who);run(.2);assert 'welcoming' in text(v.status)
lines.put('L 301 5 '+who);lines.put('O offset_hz -27000 trim 0 next -10');lines.put('K paired 1 trim -20 kept');lines.put('I 305 5 13e2')
for k in range(4):lines.put(f'T {325+25*k} state 5 found {25*k} intact {25*k-(k>2)} fixed 1 late 0')
lines.put('R 420 5 0010c8000000008000000000');run()
assert text(v.status).startswith('Connected') and 'Battery 100%' in text(v.status) and v.lastkeys=={'A'} and v.values=={'LT':200,'RT':0} and v.stickvalues['LY']==-32768,(text(v.status),v.lastkeys,v.values,v.stickvalues)
assert '98.7% received' in text(v.count) and '1 repaired' in text(v.count) and '1 reports' in text(v.count),text(v.count);shot('connected')
lines.put('R 430 5 '+'00'*12);run(.2);assert not v.lastkeys
v.ask('V 160 0');run(.2);assert 'V 160 0' in said and text(v.rumble_ui[0][2])=='160';run(.7);assert said.count('V 0 0')==1
lines.put('R 440 5 0020'+'00'*10);v.ask('OFF');run(.2);assert 'Switching' in text(v.status) and 'OFF' in said
lines.put('L 500 0 '+who);run(.2);assert text(v.status).startswith('Switched off. Waiting') and not v.lastkeys,text(v.status)
lines.put('L 600 5 '+who);lines.put('L 900 0 '+who+' 3');run(.2);assert text(v.status).startswith('Controller lost.')
assert text(v.powertext)=='Power 100'
v.set_power(v.power-10);run(.2);assert 'AMP 90' in said and text(v.powertext)=='Power 90'
for _ in range(20):v.set_power(v.power+10)
run(.2);assert said[-1]=='AMP 100' or 'AMP 100' in said and not any(x.startswith('AMP 1') and x not in('AMP 100','AMP 10') for x in said)
v.ask('PAIR');lines.put('L 1000 1 '+who);run(.2);assert 'hold Sync' in text(v.status) and 'PAIR' in said
lines.put('OK');run(.2);assert 'NOT TRANSMITTING' in text(v.role) and text(v.status).startswith('Not sending') and text(v.note)=='Radio off';shot('stopped')
assert 'LIVE' in said and 'RESET' in said
v.close();run(.3) if v.thread.is_alive() else None
print('Viewer passed')
