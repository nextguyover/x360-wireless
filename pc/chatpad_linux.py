# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 nextguyover
"""The chatpad as a keyboard on Linux, through uinput. No other packages.

It presses the keys of a US keyboard, so the system's keyboard layout has to be a US one for the characters to be right.
"""
import fcntl,os,struct
import virtual_pad_linux as v
from virtual_pad import NoDriver

SHIFT,GREEN,ORANGE,PEOPLE=1,2,4,8
ESC,BACKSPACE,ENTER,LEFTSHIFT,SPACE,CAPSLOCK,LEFT,RIGHT=1,14,28,42,57,58,105,106 # Codes of linux/input-event-codes.h.
OTHERS={0x54:SPACE,0x71:BACKSPACE,0x63:ENTER,0x55:LEFT,0x51:RIGHT}
# What a key of the US chatpad types alone, with green and with orange. A space: nothing, or a character that a US keyboard does not have.
TYPES={0x17:'1  ',0x16:'2  ',0x15:'3  ',0x14:'4  ',0x13:'5  ',0x12:'6  ',0x11:'7  ',0x67:'8  ',0x66:'9  ',0x65:'0  ',
       0x27:'q! ',0x26:'w@ ',0x25:'e  ',0x24:'r#$',0x23:'t% ',0x22:'y^ ',0x21:'u& ',0x76:'i* ',0x75:'o( ',0x64:'p)=',
       0x37:'a~ ',0x36:'s  ',0x35:'d{ ',0x34:'f} ',0x33:'g  ',0x32:'h/\\',0x31:'j\'"',0x77:'k[ ',0x72:'l] ',0x62:',:;',
       0x46:'z` ',0x45:'x  ',0x44:'c  ',0x43:'v-_',0x42:'b|+',0x41:'n< ',0x52:'m> ',0x53:'.? '}
US={} # Character: (code, whether with Shift).
for first,plain,upper in((2,'1234567890-=','!@#$%^&*()_+'),(16,'qwertyuiop[]','QWERTYUIOP{}'),(30,"asdfghjkl;'`",'ASDFGHJKL:"~'),(43,'\\zxcvbnm,./','|ZXCVBNM<>?')):
    for shift,row in enumerate((plain,upper)):US.update({c:(first+k,bool(shift)) for k,c in enumerate(row)})

class Keys:
    """What is held on the chatpad as keys of a keyboard."""
    def __init__(self):self.held={}
    def down(self,mod,keys):
        """The codes that are down now. What a key means is settled when it goes down: letting go of green first types nothing else."""
        layer=1 if mod&GREEN else 2 if mod&ORANGE else 0
        self.held={k:self.held[k] if k in self.held else (OTHERS[k],False) if k in OTHERS else US.get(TYPES.get(k,'   ')[layer]) for k in keys if k}
        out={key[0] for key in self.held.values() if key}
        if mod&SHIFT and mod&ORANGE:out.add(CAPSLOCK) # As printed on the Shift key.
        elif mod&SHIFT or any(key and key[1] for key in self.held.values()):out.add(LEFTSHIFT)
        if mod&PEOPLE:out.add(ESC) # The chatpad has no Escape.
        return out

class Keyboard:
    """Plugged in from creation to close()."""
    def __init__(self,number=0):
        self.keys=Keys();self.last=set()
        try:self.f=os.open('/dev/uinput',os.O_WRONLY|os.O_NONBLOCK|os.O_CLOEXEC)
        except OSError as exc:raise NoDriver(f'/dev/uinput cannot be used ({exc.strerror}). See pc/README.md, "Linux"') from None
        try:
            for kind in(v.KEY,0x14):fcntl.ioctl(self.f,v.USE,kind) # 0x14: the kernel repeats a key that is held.
            for c in {c for c,_ in US.values()}|{*OTHERS.values(),ESC,LEFTSHIFT,CAPSLOCK}:fcntl.ioctl(self.f,v.USE_KEY,c)
            fcntl.ioctl(self.f,v.PHYS,b'x360-wireless/chatpad%d\0'%number)
            fcntl.ioctl(self.f,v.SETUP,struct.pack('<4H80sI',3,0x45e,0x719,0x100,b'Xbox 360 Chatpad',0))
            fcntl.ioctl(self.f,v.CREATE)
        except BaseException:os.close(self.f);raise
    def update(self,body):
        """body: the chatpad's five bytes. See README.md, "The chatpad"."""
        if body[0]==0:self._write(self.keys.down(body[1],body[2:4]))
    def _write(self,new):
        """Releases first, then Shift, then the rest. Each is a step of its own, so that Shift surely counts."""
        steps=[(c,0) for c in self.last-new]+[(c,1) for c in sorted(new-self.last,key=lambda c:c!=LEFTSHIFT)]
        if steps:os.write(self.f,b''.join(v.EVENT.pack(0,0,v.KEY,*s)+v.EVENT.pack(0,0,v.SYN,0,0) for s in steps))
        self.last=new
    def close(self):
        """Releases everything and unplugs."""
        try:self._write(set());fcntl.ioctl(self.f,v.DESTROY)
        except OSError:pass
        os.close(self.f)
