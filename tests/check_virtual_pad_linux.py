# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 nextguyover
"""Plugs virtual controllers into this Linux PC for a few seconds and reads them back as a game does. Needs access to
/dev/uinput and /dev/input, no hardware. Measures the delay, and checks vibration and the chatpad's keyboard.
"""
import fcntl,os,select,subprocess,sys,time
from pathlib import Path
PC=Path(__file__).resolve().parents[1]/'pc'
sys.path.insert(0,str(PC))
import chatpad_linux as c,virtual_pad_linux as v
from virtual_pad import NEUTRAL,encode
ADD=1<<30|v.C.sizeof(v.Effect)<<16|ord('E')<<8|0x80
def nodes():
    out={}
    for d in Path('/sys/class/input').glob('event*'):
        try:at=(d/'device/phys').read_text().strip()
        except OSError:continue
        if at.startswith('x360-wireless/'):out[at]=(Path('/dev/input')/d.name,(d/'device/name').read_text().strip(),(d/'device/id/product').read_text().strip())
    return out
def wait(check,what='',seconds=3):
    end=time.perf_counter()+seconds
    while time.perf_counter()<end:
        if check():return
    raise AssertionError(what)
def report(pressed='',LT=0,RT=0,LX=0,LY=0,RX=0,RY=0):return encode(dict(pressed=pressed,LT=LT,RT=RT,LX=LX,LY=LY,RX=RX,RY=RY))
def read(f,seconds=.5):
    """What comes until the next end of a report."""
    got={}
    while select.select([f],[],[],seconds)[0]:
        b=os.read(f,v.EVENT.size*64)
        for _,_,kind,code,value in v.EVENT.iter_unpack(b):
            if kind==v.SYN:return got
            got[kind,code]=value
    return got
v.Pad.check();assert not nodes()
heard=[];pad=v.Pad(lambda *m:heard.append((time.perf_counter(),m)));second=v.Pad()
try:
    wait(lambda:len(nodes())==2 and all(n[0].exists() for n in nodes().values()),'no controllers')
    path,name,product=nodes()['x360-wireless/input0'];assert (name,product)==('Microsoft X-Box 360 pad','028e')
    f=os.open(path,os.O_RDWR);rest=v.state(NEUTRAL)
    for r in [report(n) for n in(*v.KEYS,'DL','DR','DU','DD')]+[report('A DU LB',200,3,-32768,32767,5000,-32768)]:
        want={k:x for k,x in v.state(r).items() if x!=rest[k]}
        pad.update(r);assert read(f)==want,(want,);pad.update(NEUTRAL);assert read(f)=={k:rest[k] for k in want}
    pad.update(NEUTRAL);assert read(f,.05)=={} # Nothing new, nothing sent.
    delay=[]
    for k in range(300):
        t=time.perf_counter();pad.update(report(LT=k%9+1));assert read(f);delay.append((time.perf_counter()-t)*1000)
    delay.sort();print(f'Update to game {delay[150]:.3f} ms median, {delay[297]:.3f} ms at 99%')
    pad.update(NEUTRAL)
    e=v.Effect(type=v.RUMBLE,id=-1,strong=0xc800,weak=0x4000,length=300);fcntl.ioctl(f,ADD,e)
    def play(n):os.write(f,v.EVENT.pack(0,0,v.FF,e.id,n))
    t=time.perf_counter();play(1);wait(lambda:len(heard)==2);assert [m for _,m in heard]==[(200,64),(0,0)] and .25<heard[1][0]-t<.45,(heard,t)
    play(1);wait(lambda:len(heard)==3);play(0);wait(lambda:len(heard)==4);assert heard[3][0]-heard[2][0]<.2
    play(20);wait(lambda:len(heard)==5);os.close(f);wait(lambda:len(heard)==6);assert heard[-1][1]==(0,0) # A game that closes or dies.
finally:pad.close();second.close()
wait(lambda:not nodes(),'still plugged in');assert not v.used
board=c.Keyboard(1)
try:
    wait(lambda:nodes() and all(n[0].exists() for n in nodes().values()),'no keyboard')
    path,name,product=nodes()['x360-wireless/chatpad1'];assert (name,product)==('Xbox 360 Chatpad','0719')
    f=os.open(path,os.O_RDONLY|os.O_NONBLOCK);fcntl.ioctl(f,1<<30|4<<16|ord('E')<<8|0x90,1) # Only for us. Otherwise it would type into the window in front.
    def typed(mod,*keys):
        board.update(bytes([0,mod,*keys,0,0][:5]));got=[]
        while select.select([f],[],[],.03)[0]:got+=[(code,value) for _,_,kind,code,value in v.EVENT.iter_unpack(os.read(f,v.EVENT.size*64)) if kind==v.KEY and value<2]
        return got
    assert typed(0,0x37)==[(30,1)] and typed(0)==[(30,0)]
    assert typed(c.GREEN,0x27)==[(42,1),(2,1)] and sorted(typed(0))==[(2,0),(42,0)]
    for key,code in c.OTHERS.items():assert typed(0,key)==[(code,1)] and typed(0)==[(code,0)]
    assert typed(c.SHIFT|c.ORANGE)==[(c.CAPSLOCK,1)] and typed(0)==[(c.CAPSLOCK,0)]
    board.update(bytes.fromhex('f004000101'));assert typed(c.PEOPLE)==[(c.ESC,1)];os.close(f)
finally:board.close()
wait(lambda:not nodes(),'the keyboard is still plugged in')
owner=subprocess.Popen([sys.executable,'-c',f"import sys,time;sys.path.insert(0,{str(PC)!r});from virtual_pad_linux import Pad;p=Pad();time.sleep(60)"])
wait(nodes,'the other program has none',8);owner.kill();wait(lambda:not nodes(),'stays after a kill')
print('Virtual controller and keyboard passed')
