# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 nextguyover
"""A virtual wired Xbox 360 controller, through the ViGEmBus driver. Windows only, no other packages.

Speaks to the driver directly. Requests and structures follow the public header of ViGEmClient (MIT licence).
Windows removes the controller by itself if this program dies, because the driver ties it to the open handle.
"""
import ctypes as C,struct,threading,time
from ctypes import wintypes as W

# XInput's button bits.
BUTTONS=dict(DU=1,DD=2,DL=4,DR=8,Start=0x10,Back=0x20,LS=0x40,RS=0x80,LB=0x100,RB=0x200,Guide=0x400,A=0x1000,B=0x2000,X=0x4000,Y=0x8000)
NEUTRAL=bytes(12)
NUDGE=bytes(4)+b'\1'+bytes(7)

def encode(report):
    """The 12 bytes of XUSB_REPORT from a report of link.unpack(). Sticks: right and up are positive, as in XInput."""
    keys=0
    for name in report['pressed'].split():keys|=BUTTONS[name]
    return struct.pack('<HBB4h',keys,report['LT'],report['RT'],*(report[k] for k in('LX','LY','RX','RY')))

class NoDriver(RuntimeError):pass

class Guid(C.Structure):_fields_=[('a',W.DWORD),('b',W.WORD),('c',W.WORD),('d',C.c_ubyte*8)]
class Interface(C.Structure):_fields_=[('size',W.DWORD),('guid',Guid),('flags',W.DWORD),('reserved',C.c_void_p)]
class Overlapped(C.Structure):_fields_=[('internal',C.c_void_p),('high',C.c_void_p),('offset',C.c_void_p),('event',W.HANDLE)]

BUS=Guid(0x96E42B22,0xF5E9,0x42F8,(C.c_ubyte*8)(0xB0,0x43,0xED,0x0F,0x93,0x2F,0x01,0x4F))
def code(n,access):return 0x2A<<16|access<<14|(0x801+n)<<2
PLUG,UNPLUG,VERSION,READY,SUBMIT=(code(n,2) for n in(0,1,2,3,0x201))
NOTIFY=code(0x200,3)
RENEW=100
INVALID=C.c_void_p(-1).value

def libraries():
    k=C.WinDLL('kernel32',use_last_error=True);s=C.WinDLL('setupapi',use_last_error=True)
    k.CreateFileW.restype=k.CreateEventW.restype=W.HANDLE
    k.CreateFileW.argtypes=[W.LPCWSTR,W.DWORD,W.DWORD,C.c_void_p,W.DWORD,W.DWORD,W.HANDLE]
    k.CreateEventW.argtypes=[C.c_void_p,W.BOOL,W.BOOL,W.LPCWSTR]
    k.CloseHandle.argtypes=[W.HANDLE]
    k.CancelIoEx.argtypes=[W.HANDLE,C.c_void_p]
    k.WaitForSingleObject.argtypes=[W.HANDLE,W.DWORD]
    k.DeviceIoControl.argtypes=[W.HANDLE,W.DWORD,C.c_void_p,W.DWORD,C.c_void_p,W.DWORD,C.c_void_p,C.POINTER(Overlapped)]
    k.GetOverlappedResult.argtypes=[W.HANDLE,C.POINTER(Overlapped),C.POINTER(W.DWORD),W.BOOL]
    s.SetupDiGetClassDevsW.restype=C.c_void_p
    s.SetupDiGetClassDevsW.argtypes=[C.POINTER(Guid),W.LPCWSTR,W.HWND,W.DWORD]
    s.SetupDiEnumDeviceInterfaces.argtypes=[C.c_void_p,C.c_void_p,C.POINTER(Guid),W.DWORD,C.POINTER(Interface)]
    s.SetupDiGetDeviceInterfaceDetailW.argtypes=[C.c_void_p,C.POINTER(Interface),C.c_void_p,W.DWORD,C.POINTER(W.DWORD),C.c_void_p]
    s.SetupDiDestroyDeviceInfoList.argtypes=[C.c_void_p]
    return k,s

class Pad:
    """Plugged in from creation to close(). on_rumble(large,small) is called from another thread, 0 to 255 each."""
    @classmethod
    def check(cls):
        """Raises NoDriver if there is no driver. Plugs nothing in."""
        cls(plug=False).close()
    def __init__(self,on_rumble=None,plug=True):
        self.k,self.s=libraries();self.serial=None;self.closed=False;self.on_rumble=on_rumble;self.handle=self.listener=None;self.retries=0
        self.lock=threading.Lock()
        self._open()
        if not plug:return
        try:
            for n in range(1,17): # The driver wants a number that nobody uses.
                if self._ask(PLUG,struct.pack('<IIIHH',16,n,0,0,0))[0]:self.serial=n;break
            else:raise RuntimeError('ViGEmBus has no free place for a virtual controller')
            ok,_,error=self._ask(READY,struct.pack('<II',8,self.serial))
            if not ok and error!=87:raise RuntimeError(f'The virtual controller did not start (error {error})') # 87: older driver, nothing to wait for.
            # The driver starts with sticks off centre, and drops a neutral report as unchanged. So move first.
            self.update(NUDGE);self.update(NEUTRAL)
        except BaseException:self.close();raise
        self.listener=threading.Thread(target=self._listen,daemon=True);self.listener.start()
    def _open(self):
        found=self.s.SetupDiGetClassDevsW(C.byref(BUS),None,None,0x12) # Present, by interface.
        try:
            n=0
            while found!=INVALID:
                item=Interface(size=C.sizeof(Interface))
                if not self.s.SetupDiEnumDeviceInterfaces(found,None,C.byref(BUS),n,C.byref(item)):break
                n+=1;need=W.DWORD()
                self.s.SetupDiGetDeviceInterfaceDetailW(found,C.byref(item),None,0,C.byref(need),None)
                if need.value<6:continue
                detail=C.create_string_buffer(need.value);C.memmove(detail,struct.pack('<I',8 if C.sizeof(C.c_void_p)==8 else 6),4)
                if not self.s.SetupDiGetDeviceInterfaceDetailW(found,C.byref(item),detail,need,None,None):continue
                self.handle=self.k.CreateFileW(C.wstring_at(C.addressof(detail)+4),0xC0000000,3,None,3,0x40000080,None) # Overlapped.
                if self.handle in(None,INVALID):self.handle=None;continue
                if self._ask(VERSION,struct.pack('<II',8,1))[0]:return
                self.k.CloseHandle(self.handle);self.handle=None
        finally:
            if found!=INVALID:self.s.SetupDiDestroyDeviceInfoList(found)
        raise NoDriver('The ViGEmBus driver is not installed')
    def _ask(self,what,data,answer=False,limit=0xFFFFFFFF):
        """(worked, answer, Windows error). Waits until the driver is done, or takes the question back after limit ms."""
        event=self.k.CreateEventW(None,True,False,None)
        try:
            o=Overlapped(event=event);n=W.DWORD();b=C.create_string_buffer(data,len(data))
            if not self.k.DeviceIoControl(self.handle,what,b,len(data),b if answer else None,len(data) if answer else 0,None,C.byref(o)):
                error=C.get_last_error()
                if error!=997:return False,b.raw,error
            if self.k.WaitForSingleObject(event,limit):self.k.CancelIoEx(self.handle,C.byref(o))
            ok=self.k.GetOverlappedResult(self.handle,C.byref(o),C.byref(n),True)
            return bool(ok),b.raw,0 if ok else C.get_last_error()
        finally:self.k.CloseHandle(event)
    def update(self,report):
        """report: 12 bytes from encode()."""
        with self.lock:
            if self.closed:return
            error=self._submit(report)
        if error:raise RuntimeError(f'The virtual controller stopped working (error {error})')
    def _submit(self,report):
        """The driver refuses a report while Windows is not reading. Try again, or a release could be lost."""
        end=time.monotonic()+.5
        while True:
            ok,_,error=self._ask(SUBMIT,struct.pack('<II',20,self.serial)+report)
            if ok:return 0
            if time.monotonic()>end:return error or 1
            self.retries+=1;time.sleep(.0005)
    def _listen(self):
        """The driver sometimes keeps the last levels back until it is asked again. So ask again every RENEW ms."""
        while not self.closed:
            ok,b,error=self._ask(NOTIFY,struct.pack('<IIBBBx',12,self.serial,0,0,0),True,RENEW)
            if ok:
                if self.on_rumble and not self.closed:self.on_rumble(b[8],b[9])
            elif error==5:return # Unplugged.
            elif error!=995:time.sleep(.005) # 995: taken back.
    def close(self):
        """Releases everything and unplugs."""
        with self.lock:
            if self.closed or self.handle is None:return
            self.closed=True
            if self.serial:
                self._submit(NEUTRAL)
                self._ask(UNPLUG,struct.pack('<II',8,self.serial))
            self.k.CancelIoEx(self.handle,None)
            if self.listener:self.listener.join(1) # It uses the handle.
            self.k.CloseHandle(self.handle)
