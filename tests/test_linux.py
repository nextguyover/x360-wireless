# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 nextguyover
"""The Linux side without a driver or a window: what is sent to uinput, when vibration ends, and gamepad.py --no-window.

Runs on Linux. tests/check_virtual_pad_linux.py checks the real driver.
"""
import os,pty,signal,subprocess,sys,tempfile,threading,time,tty
from pathlib import Path
PC=Path(__file__).resolve().parents[1]/'pc'
sys.path.insert(0,str(PC))
import virtual_pad_linux as v
from virtual_pad import NEUTRAL,encode

# Buttons and axes. Up is negative, and no value leaves the range.
def report(pressed='',LT=0,RT=0,LX=0,LY=0,RX=0,RY=0):return encode(dict(pressed=pressed,LT=LT,RT=RT,LX=LX,LY=LY,RX=RX,RY=RY))
rest=v.state(NEUTRAL)
def changed(r):return {k:x for k,x in v.state(r).items() if x!=rest[k]}
for name,c in v.KEYS.items():assert changed(report(name))=={(v.KEY,c):1},name
for name,c,x in(('DL',v.HATX,-1),('DR',v.HATX,1),('DU',v.HATY,-1),('DD',v.HATY,1)):assert changed(report(name))=={(v.ABS,c):x},name
s=v.state(report(LT=7,RT=255,LX=-32768,LY=-32768,RX=32767,RY=32767))
assert [s[v.ABS,a] for a in(v.AX,v.AY,v.ARX,v.ARY,v.AZ,v.ARZ)]==[-32768,32767,32767,-32768,7,255]

# Vibration: the strongest counts, each ends by itself, and one without a length goes on.
m=v.Motors();m.effects={1:(300,200,10),2:(0,50,60)}
m.play(1,1,10.);m.play(2,1,10.);levels,left=m.now(10.);assert levels==(200,60) and abs(left-.3)<1e-6
assert m.now(10.31)==((50,60),None);m.play(2,0,11.);assert m.now(11.)==((0,0),None)
m.play(1,3,20.);assert m.now(20.8)[0]==(200,10) and m.now(20.91)[0]==(0,0)
m.play(9,1,20.);assert m.now(20.)==((0,0),None) # Unknown.

# gamepad.py --no-window as a program, with a pretended ESP32 on a pseudo terminal and a pretended uinput.
FAKE='''
import sys,types
sys.path.insert(0,{pc!r});sys.modules['tkinter']=None # As on a system without it.
import link,virtual_pad_linux as v
class Pad:
    def __init__(self,on_rumble=None,plug=True):
        self.r=on_rumble
        if plug:print('PLUG',flush=True)
    def update(self,b):print('PAD',b.hex(),flush=True);b[0]&2 and self.r(200,64)
    def close(self):print('UNPLUG',flush=True)
    check=classmethod(lambda cls:None)
v.Pad=Pad
import pathlib;link.HOME=pathlib.Path({home!r})
sys.argv=['gamepad.py','--no-window','--port',{port!r}]
import runpy;runpy.run_path({pc!r}+'/gamepad.py',run_name='__main__')
'''
master,slave=pty.openpty();tty.setraw(master);tty.setraw(slave);heard=[];out=[]
def esp32():
    part=b''
    while True:
        try:part+=os.read(master,4096)
        except OSError:return
        *lines,part=part.split(b'\n')
        for line in lines:
            line=line.decode();line and heard.append(line)
            if line=='ID':os.write(master,b'xbox360-host 13 radio off connect 1\nPAIRED 1 learned 0 fixed 0 light 0\nOK\n')
            elif line.split()[:1] and line.split()[0] in('AMP','AUTO','LEAD','START','STOP'):os.write(master,b'OK\n')
def tell(text):os.write(master,text.encode()+b'\n')
def wait(check,what):
    end=time.monotonic()+8
    while time.monotonic()<end:
        if check():return
        time.sleep(.01)
    raise AssertionError(f'{what}\n{heard}\n{out}')
threading.Thread(target=esp32,daemon=True).start()
with tempfile.TemporaryDirectory() as home:
    p=subprocess.Popen([sys.executable,'-c',FAKE.format(pc=str(PC),home=home,port=os.ttyname(slave))],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    threading.Thread(target=lambda:out.extend(l.strip() for l in p.stdout),daemon=True).start()
    try:
        wait(lambda:'LIVE' in heard,'starts');assert 'PAIR' not in heard and 'PLUG' not in out
        p.stdin.write('\n');p.stdin.flush();wait(lambda:'PAIR' in heard,'Enter opens pairing')
        tell('L 1 5 1122334455667788 0');wait(lambda:'PLUG' in out and 'Connected (1)' in out,'connects')
        tell('L2 1 5 1122334455667799 0');wait(lambda:out.count('PLUG')==2 and '2 controllers connected (1, 2)' in out,'the second one')
        want=report('DD A',LT=9,LX=-5) # The controller's own twelve bytes are the same.
        tell('R2 9 5 '+want.hex());wait(lambda:'PAD '+want.hex() in out,'a report')
        wait(lambda:'V2 200 64' in heard,'vibration goes to the second one')
        tell('L2 20 0 1122334455667799 2');wait(lambda:'UNPLUG' in out and 'V2 0 0' in heard,'leaves')
        p.send_signal(signal.SIGTERM);assert p.wait(8)==0
        wait(lambda:out[-1]=='Stopped' and out.count('UNPLUG')==2,'ends cleanly');wait(lambda:heard[-2:]==['STOP','RESET'],'radio off')
    finally:p.kill()
print('Linux passed')
