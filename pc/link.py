# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 nextguyover
"""Talks to the ESP32 over USB serial. THE ESP32 TRANSMITS during monitor() and add().

link.py COMMAND [COMMAND ...] [--port COM7]      sends firmware commands by hand, for example "ID"
"""
import argparse,json,os,struct,time,traceback
from pathlib import Path
import serial
from serial.tools.list_ports import comports

CHIPS=(0x1a86,0x10c4,0x0403) # USB serial chips on ESP32 boards: WCH, Silicon Labs, FTDI.
HOME=Path(os.environ.get('LOCALAPPDATA') or Path.home()/'.config')/'x360-wireless' # Settings, only on this PC.
STICKS=('LX','LY','RX','RY')
BUTTON_BITS=((0,0x80,'RS'),(0,0x40,'LS'),(0,0x20,'Back'),(0,0x10,'Start'),(0,0x08,'DR'),(0,0x04,'DL'),(0,0x02,'DD'),(0,0x01,'DU'),
             (1,0x80,'Y'),(1,0x40,'X'),(1,0x20,'B'),(1,0x10,'A'),(1,0x04,'Guide'),(1,0x02,'RB'),(1,0x01,'LB'))
# The pattern that lies over the controller's bytes 12 to 31. See README.md, "The fixed pattern".
MASK=bytes.fromhex('CD215D8865BD44EF3485762196F513BCD215D886')

class Port(serial.Serial):
    """Reads lines in whole pieces. The readline() of pyserial asks the system for every single byte."""
    kept=b''
    def readline(self):
        """A line, or what there is of it after the timeout."""
        while b'\n' not in self.kept:
            more=self.read(max(1,self.in_waiting))
            if not more:break
            self.kept+=more
        line,end,self.kept=self.kept.partition(b'\n')
        return line+end
    def reset_input_buffer(self):
        super().reset_input_buffer();self.kept=b''

class Host:
    """The serial port with the firmware behind it."""
    def __init__(self,port):
        self.s=Port(baudrate=921600,timeout=.1);self.s.port=port
        self.s.dtr=self.s.rts=False # Both released, so that the board keeps running.
        self.s.open()
        if hasattr(self.s,'set_buffer_size'):self.s.set_buffer_size(rx_size=1<<18)
        time.sleep(.5);self.s.write(b'\n');time.sleep(.2);self.s.reset_input_buffer()
    def __enter__(self):return self
    def __exit__(self,*_):
        try:self.s.write(b'\n') # Ends a run that is still going.
        finally:self.s.close()
    def send(self,line):
        self.s.reset_input_buffer();self.s.write(line.encode()+b'\n')
    def answer(self,timeout=25):
        out,part,end=[],b'',time.monotonic()+timeout
        while time.monotonic()<end:
            part+=self.s.readline()
            if not part.endswith(b'\n'):continue
            line=part.decode('ascii','replace').strip();part=b''
            if line=='OK':return out
            if line=='ERR':raise RuntimeError(f'refused {out}')
            if line:out.append(line)
        raise RuntimeError(f'no answer {out}')
    def ask(self,line,timeout=25):
        self.send(line);return self.answer(timeout)
    def ready(self,amplitude=100):
        """Sets the power, lets the board tune itself, and starts the radio if it is off, which sends short calibration tones."""
        said=self.ask('ID')
        if 'connect 1' not in said[0]:raise RuntimeError('This firmware was built without answering controllers (HOST_CONNECT=0)')
        self.ask(f'AMP {amplitude}');self.ask('AUTO');self.ask('LEAD 160')
        if 'radio off' in said[0]:self.ask('START')
        return self.ask('ID')

def ports():
    return [p.device for p in comports() if p.vid in CHIPS]

def is_host(port):
    """Asks for the version. This does not start the radio."""
    try:
        with Host(port) as h:
            h.send('ID');return any('connect 1' in line for line in h.answer(1.5))
    except Exception:return False

def find(saved=None):
    here=ports()
    for port in sorted(here,key=lambda p:p!=saved):
        if is_host(port):return port
    raise RuntimeError('No ESP32 with this firmware found. '+('Is another program using '+' or '.join(here)+'?' if here else 'Is it plugged in?'))

def forget(port):
    """Makes the ESP32 forget every paired controller, and checks it. For when no run is going. This does not start the radio."""
    for left in(2,1,0): # The board may still be starting after the last run.
        try:
            with Host(port) as h:
                h.ask('FORGET',3)
                if any(line.startswith('PAIRED 0 ') for line in h.ask('ID',3)):return
            raise RuntimeError('the ESP32 still remembers a controller')
        except Exception as exc:
            if not left:raise RuntimeError(f'Could not clear the paired controllers: {exc}')
            time.sleep(.5)

# ---------- adding a controller that already belongs to an Xbox ----------

POWERS=[1]
for _ in range(254):POWERS.append(POWERS[-1]<<1^(0x171 if POWERS[-1]&128 else 0))
def intact(raw):
    """Whether the packet's own parity fits. raw: 41 bytes, symbols 0 to 327. See README.md, "Error correction"."""
    out=[0]*6
    for j,b in enumerate(raw[4:]):
        v=int(f'{b:08b}'[::-1],2) # The first symbol of a byte is the lowest bit.
        if v:
            place=POWERS.index(v)
            for k in range(6):out[k]^=POWERS[(place+j*k)%255]
    return bytes(out)==bytes.fromhex('19D6933199C4')

def asking(lines):
    """Identifiers of the controllers that asked to connect, from the F lines after a run."""
    found=set()
    for line in lines:
        p=line.split()
        if p[0]!='F' or p[p.index('opening')+1]!='f' or p[p.index('type')+1]!='91':continue
        raw=bytes.fromhex(p[-1])
        if intact(raw):found.add(bytes(a^b for a,b in zip(raw[12:20],MASK)))
    return found

def add(port,seconds=60,stop=lambda:False):
    """Waits for a controller to be switched on and makes the ESP32 remember it. THIS TRANSMITS.

    A controller that belongs to an Xbox asks any console it can hear to let it in. So the ESP32 sends as a console, closed to
    pairing, and only notes who asks. The next connection is then answered.
    """
    with Host(port) as h:
        h.ready();found=set();end=time.monotonic()+seconds;n=0
        while not found and time.monotonic()<end and not stop():
            h.ask(('AUTO','TRIM -18','TRIM 18','TRIM -36','TRIM 36')[n%5]);n+=1 # The two crystals may differ.
            found=asking(h.ask('HOST 3000 0'))
        h.ask('AUTO')
        try:
            if stop():raise RuntimeError('Stopped')
            if not found:raise RuntimeError('No controller asked to connect. Is it charged, and is the Xbox unplugged?')
            if len(found)>1:raise RuntimeError('More than one controller asked. Switch the others off')
            h.ask('MINE '+found.pop().hex())
        except BaseException:h.s.write(b'RESET\n');raise # Radio off.

# ---------- a live run ----------

def battery_percent(value):
    """From an item 1. The controller knows only four levels. Only 3 is confirmed, as full; the others are estimates."""
    return 25*((value>>6&3)+1)

def unpack(body):
    """The first 12 bytes of an input report, by name."""
    r=dict(pressed=' '.join(n for byte,mask,n in BUTTON_BITS if body[byte]&mask),LT=body[2],RT=body[3])
    r.update(zip(STICKS,struct.unpack('<4h',body[4:12])))
    return r

PLACES=4 # Controllers at once.
def number(word):
    """The controller's number, from 0. Lines of the first one have none: V, V2, V3, V4."""
    return int(word[1:] or 1)-1

LOG_LIMIT=50_000_000 # Bytes. After that the reports are left out, about an hour of play.

def monitor(port,log,events,stop,asks):
    """Connects a controller and puts what it says into events until stop is set. THIS TRANSMITS.

    log: a new file for every line, or None. asks: queue of lines for the firmware, for example PAIR, OFF or 'V 200 0'.
    Events of one controller carry its number as 'pad', 0 to 3.
    """
    out=None
    try:
        if log:log.parent.mkdir(parents=True,exist_ok=True);out=log.open('x',buffering=1)
        def note(**kw):
            if out:print(json.dumps(dict(t=time.time(),**kw)),file=out)
        with Host(port) as h:
            def emit(kind,**kw):events.put((time.monotonic(),dict(kind=kind,**kw)))
            emit('status',message='Starting the radio on '+port)
            h.ready()
            h.s.timeout=.01 # So that a vibration command never waits long.
            h.send('LIVE');spoke=time.monotonic();part=b'';states=[0]*PLACES;intact=slots=expected=0;heard=spoke
            told=[None]*PLACES # Why a controller left, if we know.
            def link(pad,state,why=''):
                states[pad]=state;emit('link',pad=pad,state=state);n=states.count(5)
                if n and state in(0,5):emit('status',message=(why if state==0 else '')+('Connected' if n==1 else f'{n} controllers connected'));return
                emit('status',message=(why+'Waiting for a controller, press Guide','Pairing open, hold Sync on the controller','Pairing: controller asked, answering',
                                       'Pairing: accepted, waiting for it to connect','Controller asked to connect, welcoming it','Connected')[state])
            for pad in range(PLACES):link(pad,0)
            while True:
                now=time.monotonic()
                if stop.is_set():h.s.write(b'STOP\n');stop.wait(.05)
                while not asks.empty():
                    line=asks.get();h.s.write(line.encode()+b'\n');spoke=now;note(ask=line)
                    if line=='OFF' and 5 in states:told=['Switched off. ' if k==5 else None for k in states];emit('status',message='Switching the controller off')
                    if line[0]=='V':emit('rumble',pad=number(line.split()[0]),motors=tuple(map(int,line.split()[1:])))
                if now-spoke>1:h.s.write(b'\n');spoke=now
                more=h.s.readline();part+=more
                if more:heard=now
                if not part.endswith(b'\n'):
                    if now-heard>3:raise RuntimeError('The ESP32 has gone silent')
                    continue
                line=part.decode('ascii','replace').strip();part=b'';p=line.split()
                kind,pad=(line[0],number(p[0])) if p and p[0][:1] in 'LRIC' and p[0][1:] in('','2','3','4') else (p[0] if p else '',0)
                if kind=='L':note(line=' '.join(p[:3]+['-']+p[4:])) # Without the controller's identifier.
                elif kind=='C' and p[3][:2]=='00':pass # Keys, perhaps of a password.
                elif line[:1]!='F' and (line[:1]!='R' or not out or out.tell()<LOG_LIMIT):note(line=line)
                if line in('OK','ERR'):break
                if kind=='R':emit('packet',pad=pad,report=unpack(bytes.fromhex(p[3])))
                elif kind=='C':emit('chatpad',pad=pad,body=bytes.fromhex(p[3]))
                elif kind=='I':emit('item',pad=pad,number=int(p[3][0],16),value=int(p[3][1:],16))
                elif kind=='L':
                    was,state=states[pad],int(p[2]);link(pad,state,(told[pad] or {'2':'The controller left. ','3':'Controller lost. '}.get(p[4] if len(p)>4 else '','Controller gone. ')) if was==5 else 'Pairing closed. ' if was else '')
                    if state!=5:told[pad]=None
                elif kind=='T':
                    n=int(p[7]) # intact so far
                    expected+=(int(p[1])-slots)*max(1,states.count(5));slots=int(p[1]) # One packet from each controller in every slot.
                    emit('counts',slots=slots,expected=expected,found=int(p[5]),intact=n,fixed=int(p[9]))
                    if 5 in states and n>intact:emit('packet',report=None)
                    intact=n
            if line=='ERR':raise RuntimeError('The ESP32 refused to start')
            if not stop.is_set():emit('link',state=-1);emit('status',message='Not sending: the ESP32 stopped')
            h.s.write(b'RESET\n')
    except Exception as exc:
        if out:out.write(traceback.format_exc())
        events.put((time.monotonic(),dict(kind='fatal',message=str(exc))))
    finally:
        if out:out.close()

if __name__=='__main__':
    p=argparse.ArgumentParser(description='Sends commands to the firmware by hand. Some of them TRANSMIT, see firmware/README.md.')
    p.add_argument('command',nargs='+');p.add_argument('--port',help='Without it, the program looks for the ESP32')
    a=p.parse_args()
    with Host(a.port or find()) as h:
        for c in a.command:print(c,*h.ask(c),sep='\n  ')
