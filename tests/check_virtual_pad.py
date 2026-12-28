# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 nextguyover
"""Plugs a virtual controller into this PC for a few seconds and reads it back through XInput. Needs ViGEmBus, no hardware.

Sends only a bumper and values too small to move anything. Then measures the delay and checks vibration.
"""
import ctypes as C,struct,subprocess,sys,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pc'))
from virtual_pad import Pad,encode
from ctypes import wintypes as W
x=C.WinDLL('xinput1_4')
KILLED="import ctypes,time;x=ctypes.WinDLL('xinput1_4');x.XInputSetState({n},ctypes.c_char_p(b'\\0\\x80\\0\\x40'));time.sleep(60)"
def state(n):
    b=C.create_string_buffer(16);return None if x.XInputGetState(n,b) else b.raw[4:]
def wait(check,seconds=3):
    end=time.perf_counter()+seconds
    while time.perf_counter()<end:
        if check():return True
    return False
free=[n for n in range(4) if state(n) is None]
heard=[];pad=Pad(lambda *m:heard.append((time.perf_counter(),m)))
try:
    assert wait(lambda:any(state(k)==bytes(12) for k in free)) # No drift before the first report.
    mark=struct.pack('<HBB4h',0,0,0,321,-123,0,0);pad.update(mark)
    assert wait(lambda:any(state(k)==mark for k in free));n=next(k for k in free if state(k)==mark)
    small=encode(dict(pressed='LB',LT=5,RT=3,LX=-300,LY=400,RX=500,RY=-600))
    pad.update(small);assert wait(lambda:state(n)==small),state(n)
    delay=[]
    for k in range(300):
        want=encode(dict(pressed='',LT=k%9+1,RT=0,LX=k,LY=0,RX=0,RY=0))
        t=time.perf_counter();pad.update(want);assert wait(lambda:state(n)==want);delay.append((time.perf_counter()-t)*1000)
    delay.sort();print(f'Virtual controller {n}: update to XInput {delay[150]:.2f} ms median, {delay[297]:.2f} ms at 99%')
    for k in range(2000):pad.update(encode(dict(pressed='LB' if k%2 else '',LT=0,RT=0,LX=k,LY=0,RX=0,RY=0)))
    pad.update(small);assert wait(lambda:state(n)==small),state(n) # As fast as possible, nothing may be lost.
    print(f'2000 updates at full speed, driver was busy {pad.retries} times')
    x.XInputSetState(n,C.c_char_p(b'\0\x80\0\x40'));assert wait(lambda:heard and heard[-1][1]==(128,64)),heard
    x.XInputSetState(n,C.c_char_p(bytes(4)));assert wait(lambda:heard[-1][1]==(0,0)),heard
    game=subprocess.Popen([sys.executable,'-c',KILLED.format(n=n)]);assert wait(lambda:heard[-1][1]==(128,64),8),heard
    game.kill();print('A killed game '+('stops its vibration' if wait(lambda:heard[-1][1]==(0,0)) else 'LEAVES THE VIBRATION ON'))
    pad.update(small);assert wait(lambda:state(n)==small)
finally:pad.close()
assert wait(lambda:state(n) is None);print('Unplugged. Virtual controller passed')
owner=subprocess.Popen([sys.executable,'-c',f"import sys,time;sys.path.insert(0,{str(Path(__file__).resolve().parents[1]/'pc')!r});from virtual_pad import Pad;p=Pad();time.sleep(60)"])
appeared=wait(lambda:any(state(k) is not None for k in free),8);owner.kill()
assert appeared and wait(lambda:all(state(k) is None for k in free));print('The controller of a killed program disappears')
