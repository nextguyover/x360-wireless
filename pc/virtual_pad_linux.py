# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 nextguyover
"""A virtual wired Xbox 360 controller on Linux, through uinput. Takes the place of virtual_pad.py there. No other packages.

Looks to programs like a real one behind the kernel's xpad driver: same name, numbers, buttons and axes.
The kernel removes the controller by itself if this program dies, because it ties it to the open file.
"""
import ctypes as C,fcntl,os,select,struct,threading,time
from virtual_pad import BUTTONS,NEUTRAL,NoDriver,encode

# Codes of linux/input-event-codes.h and requests of linux/uinput.h.
SYN,KEY,ABS,FF,ASK=0,1,3,0x15,0x101
RUMBLE=0x50
KEYS=dict(A=0x130,B=0x131,X=0x133,Y=0x134,LB=0x136,RB=0x137,Back=0x13a,Start=0x13b,Guide=0x13c,LS=0x13d,RS=0x13e)
AX,AY,AZ,ARX,ARY,ARZ,HATX,HATY=0,1,2,3,4,5,0x10,0x11
STICK,TRIGGER,HAT=(-32768,32767,16,128),(0,255,0,0),(-1,1,0,0) # Lowest, highest, fuzz, flat.
AXES={AX:STICK,AY:STICK,ARX:STICK,ARY:STICK,AZ:TRIGGER,ARZ:TRIGGER,HATX:HAT,HATY:HAT}

class Effect(C.Structure): # Its union starts at 16 and has a pointer at its end, so that the size differs between 32 and 64 bits.
    _fields_=[('type',C.c_uint16),('id',C.c_int16),('direction',C.c_uint16),('trigger',C.c_uint16*2),('length',C.c_uint16),('delay',C.c_uint16),
              ('_',C.c_uint16),('strong',C.c_uint16),('weak',C.c_uint16),('rest',C.c_uint8*20),('pointer',C.c_void_p)]
class Upload(C.Structure):_fields_=[('request',C.c_uint32),('result',C.c_int32),('effect',Effect),('old',Effect)]
class Erase(C.Structure):_fields_=[('request',C.c_uint32),('result',C.c_int32),('id',C.c_uint32)]
def code(direction,n,size):return direction<<30|size<<16|ord('U')<<8|n
CREATE,DESTROY,SETUP,AXIS=code(0,1,0),code(0,2,0),code(1,3,92),code(1,4,28)
USE,USE_KEY,USE_AXIS,USE_FF=(code(1,n,4) for n in(100,101,103,107))
PHYS=code(1,108,C.sizeof(C.c_void_p))
UPLOAD,UPLOADED,ERASE,ERASED=code(3,200,C.sizeof(Upload)),code(1,201,C.sizeof(Upload)),code(3,202,12),code(1,203,12)
EVENT=struct.Struct('@llHHi') # The time, which the kernel fills in, then type, code and value.

def state(report):
    """The 12 bytes of encode() as {(type, code): value}. Up is negative here, as the kernel has it, so that -32768 becomes 32767."""
    keys,lt,rt,lx,ly,rx,ry=struct.unpack('<HBB4h',report);on=lambda name:int(bool(keys&BUTTONS[name]))
    out={(KEY,c):on(name) for name,c in KEYS.items()}
    out.update({(ABS,AX):lx,(ABS,AY):~ly,(ABS,ARX):rx,(ABS,ARY):~ry,(ABS,AZ):lt,(ABS,ARZ):rt,(ABS,HATX):on('DR')-on('DL'),(ABS,HATY):on('DD')-on('DU')})
    return out

class Motors:
    """What plays at the moment. uinput passes an effect's length on without keeping it, so the end is ours to time."""
    def __init__(self):self.effects={};self.until={}
    def play(self,n,count,now):
        """Starts effect n count times, or ends it with 0. One without a length goes on until it is ended."""
        self.until.pop(n,None)
        if n in self.effects and count>0:
            length=self.effects[n][0];self.until[n]=now+length*count/1000 if length else float('inf')
    def now(self,now):
        """((large, small), seconds until the next one ends or None). The strongest counts, 0 to 255."""
        self.until={n:t for n,t in self.until.items() if t>now and n in self.effects}
        on=[self.effects[n][1:] for n in self.until];end=min(self.until.values(),default=float('inf'))
        return (max((a for a,_ in on),default=0),max((b for _,b in on),default=0)),None if end==float('inf') else end-now

used=set() # Numbers of the virtual controllers of this program.
class Pad:
    """Plugged in from creation to close(). on_rumble(large,small) is called from another thread, 0 to 255 each."""
    @classmethod
    def check(cls):
        """Raises NoDriver if uinput cannot be used. Plugs nothing in."""
        cls(plug=False).close()
    def __init__(self,on_rumble=None,plug=True):
        self.on_rumble=on_rumble;self.listener=None;self.closed=False;self.lock=threading.Lock();self.plugged=False;self.number=None
        self.last=state(NEUTRAL) # The kernel starts there too. The ~ makes the centre -1, which the flat range hides.
        try:self.f=os.open('/dev/uinput',os.O_RDWR|os.O_NONBLOCK|os.O_CLOEXEC)
        except OSError as exc:raise NoDriver(f'/dev/uinput cannot be used ({exc.strerror}). See pc/README.md, "Linux"') from None
        self.wake,self.waker=os.pipe()
        if not plug:return
        try:
            self.number=next(n for n in range(99) if n not in used);used.add(self.number)
            for kind in(KEY,ABS,FF):fcntl.ioctl(self.f,USE,kind)
            fcntl.ioctl(self.f,USE_FF,RUMBLE)
            for c in KEYS.values():fcntl.ioctl(self.f,USE_KEY,c)
            for c,(low,high,fuzz,flat) in AXES.items():
                fcntl.ioctl(self.f,USE_AXIS,c);fcntl.ioctl(self.f,AXIS,struct.pack('<Hxx6i',c,0,low,high,fuzz,flat,0))
            fcntl.ioctl(self.f,PHYS,b'x360-wireless/input%d\0'%self.number) # Some programs take controllers with the same place for one.
            fcntl.ioctl(self.f,SETUP,struct.pack('<4H80sI',3,0x45e,0x28e,0x110,b'Microsoft X-Box 360 pad',16)) # USB, and 16 effects at most.
            fcntl.ioctl(self.f,CREATE);self.plugged=True
        except BaseException:self.close();raise
        self.listener=threading.Thread(target=self._listen,daemon=True);self.listener.start()
    def update(self,report):
        """report: 12 bytes from encode()."""
        with self.lock:
            if not self.closed:self._write(report)
    def _write(self,report):
        new=state(report);out=[EVENT.pack(0,0,*k,v) for k,v in new.items() if v!=self.last[k]]
        if out:os.write(self.f,b''.join(out)+EVENT.pack(0,0,SYN,0,0));self.last=new
    def _listen(self):
        """Takes the effects from the kernel, plays them and ends them in time."""
        motors=Motors();told=(0,0);wait=None
        while True:
            ready=select.select([self.f,self.wake],[],[],wait)[0]
            if self.wake in ready:return
            if ready:
                try:b=os.read(self.f,EVENT.size)
                except BlockingIOError:continue
                except OSError:return
                _,_,kind,c,value=EVENT.unpack(b)
                if (kind,c)==(ASK,1):
                    u=Upload(request=value);fcntl.ioctl(self.f,UPLOAD,u);e=u.effect
                    motors.effects[e.id]=(e.length,e.strong>>8,e.weak>>8);u.result=0;fcntl.ioctl(self.f,UPLOADED,u)
                elif (kind,c)==(ASK,2):
                    u=Erase(request=value);fcntl.ioctl(self.f,ERASE,u);motors.effects.pop(u.id,None);u.result=0;fcntl.ioctl(self.f,ERASED,u)
                elif kind==FF and c<RUMBLE:motors.play(c,value,time.monotonic())
            levels,wait=motors.now(time.monotonic())
            if levels!=told:
                told=levels
                if self.on_rumble and not self.closed:self.on_rumble(*levels)
    def close(self):
        """Releases everything and unplugs."""
        with self.lock:
            if self.closed:return
            self.closed=True
            os.write(self.waker,b'.')
        if self.listener and self.listener is not threading.current_thread():self.listener.join(1) # It uses the files.
        if self.plugged:
            try:self._write(NEUTRAL);fcntl.ioctl(self.f,DESTROY)
            except OSError:pass
        for f in(self.f,self.wake,self.waker):os.close(f)
        used.discard(self.number)
