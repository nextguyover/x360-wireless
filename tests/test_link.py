# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 nextguyover
"""Adding a controller and the parts of link.py that need no window, against a pretend ESP32. No port, no radio."""
import sys
from pathlib import Path
root=Path(__file__).resolve().parents[1];sys.path[:0]=[str(root/k) for k in('pc','reference')]
import link,x360_protocol as x

MINE,OTHER=bytes(range(0x11,0x99,0x11)),bytes([0x77]*8)
def raw(bits):return x.octets(bits)
def line(bits,slot=20):
    """An F line as main.c prints it."""
    r=raw(bits);return f'F {slot} state 0 kind 0 opening {r[7]&15:x} type {r[11]:02x} wrong 0 fixed 0 late_us 0.12 offset_hz -6000 level 90 {r.hex()}'
def bad(bits):return bits[:100]+'10'[int(bits[100])]+bits[101:]
join=lambda who:line(x.controller_packet(x.JOIN,who))

# The PC's own copies of the pattern and the parity agree with the reference.
assert link.MASK==x.octets(x.cover('0'*160,0))
for kind in(x.JOIN,x.FILLER,x.REPORT):p=x.controller_packet(kind,b'\x01\x02');assert link.intact(raw(p)) and not link.intact(raw(bad(p)))
body=x.report(('A','LB','Guide'),lt=7,rt=250,lx=-32768,ly=1,rx=-2,ry=32767)
assert link.unpack(body)==dict(pressed='A Guide LB',LT=7,RT=250,LX=-32768,LY=1,RX=-2,RY=32767)

# Only an intact connection packet counts.
assert link.asking(['RUN slots 1','S 0 1010',join(MINE),join(MINE)])=={MINE}
assert not link.asking([line(bad(x.controller_packet(x.JOIN,MINE))),line(x.controller_packet(x.FILLER)),line(x.controller_packet(x.GOODBYE,MINE)),line(x.controller_packet(x.PAIR_REQUEST,MINE))])

said=[];runs=[]
class Port:
    def write(self,b):said.append(b.decode().strip())
class Host:
    def __init__(self,port):self.s=Port()
    def __enter__(self):return self
    def __exit__(self,*_):pass
    def ready(self,*_):said.append('ready')
    def ask(self,text):
        said.append(text);return runs.pop(0) if text.startswith('HOST') and runs else []
link.Host=Host
runs[:]=[[],[line(x.controller_packet(x.FILLER))],['WORD 1',join(MINE)]];link.add('COM7')
assert said==['ready','AUTO','HOST 3000 0','TRIM -18','HOST 3000 0','TRIM 18','HOST 3000 0','AUTO','MINE '+MINE.hex()],said # It ends tuned by itself, and is remembered.
def fails(text,**kw):
    said.clear()
    try:link.add('COM7',**kw)
    except RuntimeError as e:assert text in str(e),e
    else:raise AssertionError(text)
    assert said[-1]=='RESET' and not any(s.startswith('MINE') for s in said) # Radio off, nobody remembered.
runs[:]=[[join(MINE),join(OTHER)]];fails('More than one')
fails('No controller',seconds=.05);fails('Stopped',stop=lambda:True)

print('Link passed')
