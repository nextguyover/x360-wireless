# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 nextguyover
"""The firmware's portable parts, compiled for the PC and compared with reference/x360_protocol.py. Simulation only: no board, no radio.

test_firmware.py [bits|signal|controller|repair|link|live|four|chatpad|tuner|led]   one part, or all in parallel. Needs gcc and numpy.
"""
from pathlib import Path
import ctypes as ct,functools,random,subprocess,sys,tempfile
import numpy as np
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'reference'))
import x360_protocol as x
from x360_protocol import step
MAIN=root/'firmware/main'
U8=ct.POINTER(ct.c_uint8)
class Config(ct.Structure):_fields_=[('amplitude',ct.c_int),('dc_i',ct.c_int),('dc_q',ct.c_int),('mirror',ct.c_bool)]
class Rx(ct.Structure):_fields_=[(k,ct.c_int) for k in('found','start','sync_errors','offset_hz','level')]
class Console(ct.Structure):
    _fields_=[('word',ct.c_uint32),('slot',ct.c_uint32),('pairing',ct.c_bool),('free',ct.c_uint8),('sections',ct.c_uint8*10*4)]
    section=property(lambda s:s.sections[0]);linked=property(lambda s:s.free==1) # With one controller.
class Frame(ct.Structure):_fields_=[('raw',ct.c_uint8*41),('kind',ct.c_uint8),('opening',ct.c_uint8),('type',ct.c_uint8),('body',ct.c_uint8*23),('wrong',ct.c_uint8),('fixed',ct.c_uint8),('intact',ct.c_bool)]
class Link(ct.Structure):_fields_=[('state',ct.c_int),('place',ct.c_uint8),('end',ct.c_int),('left',ct.c_int),*[(k,ct.c_bool) for k in('connect','stay','learn','confirmed','off')],('mine',ct.c_uint8*8),('motors',ct.c_uint8*2),('quiet',ct.c_uint8),('chat',ct.c_uint8),('mods',ct.c_uint8),('awake',ct.c_bool),('step',ct.c_uint),('missed',ct.c_uint),('joins',ct.c_uint),('pairs',ct.c_uint8),('paired',ct.c_uint8*8*8)]
class Links(ct.Structure):_fields_=[('places',ct.c_uint),('at',Link*4)]
class Tuner(ct.Structure):_fields_=[('trim',ct.c_int),('home',ct.c_int),('learned',ct.c_bool),('fixed',ct.c_bool),('before',ct.c_int),('moved',ct.c_int),('waited',ct.c_uint)]
CLOSED,OPEN,ANSWER,ACCEPTED,JOINING,CONNECTED=range(6)

def build(connect=0):
    d=Path(tempfile.mkdtemp())
    (d/'x.c').write_text('#include "modem.h"\n#include "controller.h"\n#include "link.h"\n#include "tuner.h"\n#include "led.h"\n'
        'typedef struct{int found,start,sync,offset,level;}flat;\n'
        'void rx(const uint32_t*w,int n,int beside,int skip,int extra,uint8_t*b,flat*o){modem_rx_t r=modem_rx(w,n,beside,CONTROLLER_SYNC,CONTROLLER_BITS,skip,skip+extra,b);\n'
        '*o=(flat){r.found,r.start,r.sync_errors,r.offset_hz,r.level};}\n'
        'int sizes(void){return sizeof(frame_t)*1000000+sizeof(link_t)*1000+sizeof(console_t);}\nint tuner_size(void){return sizeof(tuner_t);}\n')
    src=[str(MAIN/f) for f in('modem.c','console.c','controller.c','link.c','tuner.c','led.c')]
    subprocess.run(['gcc','-O2','-std=gnu11','-Wall','-Wextra','-Werror',f'-DHOST_CONNECT={connect}','-shared','-fPIC','-static-libgcc','-I'+str(MAIN),*src,str(d/'x.c'),'-o',str(d/'h.dll'),'-lm'],check=True)
    lib=ct.CDLL(str(d/'h.dll'))
    lib.console_step.restype=ct.c_uint32
    lib.modem_tx.restype=ct.c_size_t
    lib.modem_tx.argtypes=[ct.c_void_p,ct.c_size_t,ct.c_void_p]
    lib.rx.argtypes=[ct.c_void_p]+[ct.c_int]*4+[ct.c_void_p,ct.c_void_p]
    lib.link_slot.argtypes=[ct.c_void_p]*3
    lib.link_start.argtypes=[ct.c_void_p,ct.c_void_p,ct.c_bool,ct.c_void_p]
    lib.link_live.argtypes=[ct.c_void_p]*3+[ct.c_uint];lib.link_remember.argtypes=[ct.c_void_p,ct.c_uint,ct.c_void_p]
    lib.tuner_start.argtypes=[ct.c_void_p,ct.c_int,ct.c_bool];lib.tuner_search.argtypes=lib.tuner_connected.argtypes=[ct.c_void_p];lib.tuner_measure.argtypes=[ct.c_void_p,ct.c_int];lib.tuner_measure.restype=ct.c_bool
    assert lib.tuner_size()==ct.sizeof(Tuner)
    lib.links_live.argtypes=[ct.c_void_p]*3+[ct.c_uint];lib.links_slot.argtypes=[ct.c_void_p]*3;lib.links_pair.argtypes=[ct.c_void_p]*2;lib.links_listen.argtypes=[ct.c_void_p]
    lib.link_pair.argtypes=[ct.c_void_p]*2;lib.link_off.argtypes=[ct.c_void_p]
    lib.link_motors.argtypes=[ct.c_void_p,ct.c_uint8,ct.c_uint8]
    lib.controller_read.argtypes=[ct.c_void_p,ct.c_int,ct.c_void_p]
    assert lib.sizes()==ct.sizeof(Frame)*1000000+ct.sizeof(Link)*1000+ct.sizeof(Console)
    lib.modem_tx_init(ct.byref(Config(100,0,0,False)))
    return lib
def console(lib,c,second=False):
    b=(ct.c_uint8*544)()
    n=lib.console_packet(ct.byref(c),second,b)
    return ''.join(map(str,b[:n]))
def burst(lib,c,second=False):
    b=(ct.c_uint8*544)()
    n=lib.console_burst(ct.byref(c),second,b)
    return ''.join(map(str,b[:n]))

FINE=20 # 160 MHz grid
LEAD=23*.75 # us of carrier before a console packet
def signed(v):return((v.astype(int)&1023)^512)-512
def air(lib,bits):
    """Converter output for a packet, held between writes, unit amplitude. The packet begins 6 samples in."""
    b=np.array(list(bits),'u1');w=np.zeros(len(b)*6+12,'u4')
    assert lib.modem_tx(b.ctypes.data,len(b),w.ctypes.data)==len(w)
    return np.repeat((signed(w)+1j*signed(w>>10))/100,FINE)
def capture(z,rate,mhz,start_us,snr,rng,n=16384):
    """Capture words, Q in the low ten bits and I above, of z shifted by mhz. Noise is per sample of 16 MS/s."""
    d=160//rate
    y=np.zeros(n*d,complex);k=round((start_us-.75)*160);z=z[:len(y)-k];y[k:k+len(z)]=z
    y=y*np.exp(2j*np.pi*mhz*np.arange(len(y))/160)
    y=y.reshape(n,d).mean(1)
    y=100*(y+(rng.normal(size=n)+1j*rng.normal(size=n))*10**(-snr/20)/2**.5)
    i=np.clip(np.round(y.real),-511,511).astype(int);q=np.clip(np.round(y.imag),-511,511).astype(int)
    return ((q&1023)|(i&1023)<<10).astype('u4')

def sections(given):return (ct.c_uint8*10*4)(*[(ct.c_uint8*10)(*v) for v in given])

def test_bits():
    lib=build();random.seed(1);word=0x2a5b7
    for slot in range(3000):
        assert lib.console_step(word)==step(word);word=step(word)
        pairing,free=random.random()<.5,random.randrange(5)
        s=random.randbytes(10)
        c=Console(word,slot,pairing,free,sections([s]))
        for second in(False,True):
            p=x.console_packet(word,slot,second,pairing,free,[s])
            assert x.read_console(p)['sections'][0]==s and x.read_console(p)['word']==word
            assert console(lib,c,second)==p and burst(lib,c,second)=='2'*23+p+'2'*7,slot
        if slot%10==0: # All four sections.
            four=[random.randbytes(10) for _ in range(4)]
            c=Console(word,slot,pairing,free,sections(four))
            for second in(False,True):assert console(lib,c,second)==x.console_packet(word,slot,second,pairing,free,four),slot
    print('Console packets equal the reference in 3000 slots')
    assert x.taps(bytes.fromhex('0DD343'))==x.TAPS
    for free in range(5):                                            # Another console, made up, and the number of the free place.
        other=f'{random.getrandbits(27):027b}';feedback=x.taps(bytes.fromhex('09660D'));p=x.console_packet(word,free,free=free,console=other);r=x.read_console(p)
        assert r['console']==other and r['free']==free and r['word']==word and step(word,feedback)!=0
        assert x.controller_packet(x.FILLER,console=other)[48:60]==other[-12:] and x.read_controller(x.controller_packet(x.FILLER,console=other))
    seen=set();w=1
    while w not in seen:                                             # The whole period, one symbol at a time.
        seen.add(w);w=(sum(w>>(19-t)&1 for t in feedback)&1)<<18|w>>1
    assert len(seen)==2**19-1
    print('Packets of other consoles are read, and their feedback has the full period')

def test_signal(count=60):
    """The transmitted samples, read by a simple receiver that shares nothing with the firmware."""
    lib=build();rng=np.random.default_rng(2);word=0x155aa;symbols=0
    for slot in range(count):
        word=step(word);second=bool(slot%2);c=Console(word,slot,slot%4<2,0,sections([rng.integers(0,256,10).tolist()]))
        bits=console(lib,c,second);z=air(lib,burst(lib,c,second))
        noisy=z+(rng.normal(size=len(z))+1j*rng.normal(size=len(z)))*10**(-15/20)/2**.5*(FINE/2)**.5 # 15 dB in 16 MHz.
        smooth=np.convolve(noisy,np.ones(FINE*3)/(FINE*3),'same')
        edge=(6+23*6)*FINE+np.arange(len(bits)+1)*6*FINE # Where the symbols begin and end.
        turn=np.angle(smooth[edge[1:]]*np.conj(smooth[edge[:-1]]));symbols+=len(bits)
        assert ''.join('01'[int(v>0)] for v in turn)==bits,slot # A one raises the frequency.
    # A long run of ones reaches the full deviation, a third of the symbol rate over four.
    z=air(lib,'1'*40);k=np.arange(10,30)*6*FINE;hz=np.angle(z[k+6*FINE]*np.conj(z[k])).mean()/2/np.pi*4e6/3
    assert abs(hz-333333)<2000,hz
    # Before and after the packet: carrier at full level that does not turn.
    z=air(lib,burst(lib,c,second));w=z[(6+6)*FINE:(6+20*6)*FINE];v=z[(6+(23+len(bits)+3)*6)*FINE:(6+(23+len(bits)+6)*6)*FINE]
    assert all(abs(np.abs(u)-1).max()<.02 and np.abs(np.angle(u/u[0])).max()<.03 for u in(w,v))
    print(f'Signal: {count} packets, {symbols} symbols read without an error at 15 dB; deviation {hz/1e3:.1f} kHz')

@functools.lru_cache(None)
def coded(body,opening,type_,middle):
    s=x.CONTROLLER_OPENING+opening+middle+type_+x.cover(x.spell(body.ljust(23,b'\0')),0)
    return s+x.parity(s,x.CONTROLLER)
def frame(body=b'',opening='0001',type_='00101000',middle='0'*24):
    """Controller packet. Random symbols after its end: a run of zeros would shift the frequency estimate."""
    body=body.ljust(20,b'\0')
    assert len(body) in(20,23)
    s=coded(body,opening,type_,middle)+f'{random.getrandbits(13):013b}'
    assert len(s)==341
    return s
MINE=bytes(range(0x11,0x99,0x11))[:8];OTHER=bytes(8*[0x77])
def filler():return frame(opening='0000',type_='00111011',middle='0'*8+'1111'+'0'*12)
def report(a=False):return frame(b'\0'+bytes([16*a])+bytes(10),opening='0001')
def special(opening,type_,who=MINE):return frame(who,f'{opening:04b}',f'{type_:08b}')
def request(who=MINE):return special(6,0x90,who)
def second(who=MINE):return special(6,0xe5,who)
def join(who=MINE):return special(15,0x91,who)
def goodbye(who=MINE):return special(15,0xd5,who)

SKIP,EXTRA,WORDS=28*12,1280,5376
def listen(lib,x,beside):
    b=(ct.c_uint8*300)();r=Rx();f=Frame()
    lib.rx(x.ctypes.data,WORDS,beside,SKIP,EXTRA,b,ct.byref(r))
    if not r.found:return None,r
    lib.controller_read(b,r.sync_errors,ct.byref(f))
    return f,r
def test_controller(count=300):
    lib=build();rng=np.random.default_rng(3);random.seed(3);late=[];offs=[];wrong=0
    kinds={'filler':(filler,1),'report':(report,2),'request':(request,0),'join':(join,0)}
    for n in range(count):
        name=random.choice(list(kinds));make,kind=kinds[name];s=make()
        beside=random.choice((1,-1));start=40+rng.uniform(-30,30);off=rng.uniform(-.03,.03)
        f,r=listen(lib,capture(air(lib,s),16,beside+off,start,15,rng,8192),beside)
        assert f,(n,name,start)
        got=''.join(f'{v:08b}' for v in f.raw)
        wrong+=sum(a!=b for a,b in zip(got[28:],s[28:328]))
        assert f.intact and f.kind==kind and f.opening==int(s[60:64],2) and f.type==int(s[88:96],2),(n,name)
        offs.append(r.offset_hz-off*1e6)
        late.append((r.start-SKIP-12)/16-start)
    assert wrong==0 and np.ptp(late)<1.5 and abs(np.mean(late))<1,(wrong,late)
    assert np.abs(offs).max()<25000,offs
    # One of four real controllers was 150 kHz off.
    far=[listen(lib,capture(air(lib,report(k%4>1)),16,(k%2*2-1)+off,40,12,rng,8192),k%2*2-1)[0] for off in(-.15,.15) for k in range(50)]
    assert sum(bool(f and f.intact) for f in far)>=98,far
    # Nothing is found in noise or in the host's own packets, and damage is noticed.
    empty=0
    for n in range(1000):
        f=listen(lib,capture(np.zeros(1),16,1,40,15,rng,8192),1)[0]
        if f:empty+=1;assert f.wrong>8
    c=Console(0x155aa,0);l=Link();lib.link_start(ct.byref(l),ct.byref(c),True,None)
    assert empty<=20 and listen(lib,capture(air(lib,console(lib,c)),16,1,40,15,rng,8192),1)[0] is None,empty
    s=filler();s=s[:200]+'10'[int(s[200])]+s[201:]
    f,_=listen(lib,capture(air(lib,s),16,1,40,30,rng,8192),1);assert f and f.intact and f.fixed==1
    print(f'Host read {count} simulated controller packets without a bit error; frequency estimate {np.mean(offs)/1e3:+.1f} kHz, spread {np.std(offs)/1e3:.1f}; openings seen in noise {empty}/1000, none plausible')

def damaged(s,n,rng=random):
    """s with n of its coded bytes changed."""
    for j in rng.sample(range(37),n):
        at=32+8*j;old=int(s[at:at+8],2);s=s[:at]+f'{old^rng.randrange(1,256):08b}'+s[at+8:]
    return s
def test_repair(count=4000):
    lib=build();random.seed(6);false=0
    for n in range(count):
        s=random.choice((filler,lambda:report(True),request,join,goodbye))()
        good=taken(lib,s);want=bytes(good.raw);assert good.intact and not good.fixed and not good.wrong
        for k in(1,2):
            f=taken(lib,damaged(s,k));assert f.intact and f.fixed==k and bytes(f.raw)==want
        for k in(3,4,8,37):
            f=taken(lib,damaged(s,k));false+=f.intact
    assert false<=4,false
    print(f'Repair: {count} packets with one and two damaged bytes all restored; {false} of {4*count} with more were taken for good')

def names(c):return ''.join(f'{v:08b}' for v in c.section)
def read(lib,s):
    return None if s is None else ct.byref(decoded(lib,s[28:328]))
@functools.lru_cache(4096)
def decoded(lib,s):
    b=(ct.c_uint8*300)(*map(int,s));f=Frame();lib.controller_read(b,0,ct.byref(f));return f
def taken(lib,s):
    b=(ct.c_uint8*300)(*map(int,s[28:328]));f=Frame();lib.controller_read(b,0,ct.byref(f));return f
def named(first,code,who):return ''.join(f'{v:08b}' for v in bytes([first,0xc0,code])+who[4:]+bytes(3))
class Pad:
    """A controller as in the recordings: it asks, repeats until answered, then connects and reports."""
    def __init__(self,who=MINE):self.state='wait';self.n=0;self.who=who;self.taps=0
    def hear(self,s,pairing):
        """s: section 1 as sent, or None if this packet was lost. Returns what it sends in the same slot."""
        self.n+=1
        k=s and s[:4]
        if self.state=='wait':
            if s and pairing and k in('0010','1010'):self.state='asked';self.n=0;return request(self.who)
        elif self.state=='asked':
            if s==named(0x2f,0xbc,self.who):self.state='told';self.n=0;return second(self.who)
            if self.n==18:self.n=0;return request(self.who)
        elif self.state=='told':
            if self.n<5:return second(self.who)
            if self.n==32:self.state='join';self.n=0;return join(self.who)
        elif self.state=='join':
            if s==named(0x6f,0xbb,self.who):self.state='on';self.n=0;return special(15,0xf7,self.who)
            if self.n==9:self.n=0;return join(self.who)
        elif self.state=='on':return report(True) if self.n==50 else filler()
log_full=[]
def converse(lib,mine,pad,loss=0.,slots=700,rng=random,is_open=True):
    l=Link();c=Console();lib.link_start(ct.byref(l),ct.byref(c),is_open,mine)
    log=[];log_full.clear()
    for slot in range(slots):
        heard=None if rng.random()<loss else names(c)
        s=pad.hear(heard,c.pairing);log_full.append(bytes(c.section))
        if s and rng.random()<loss:s=None
        log.append((l.state,names(c)[:10],bool(c.pairing),bool(c.linked),s is not None))
        lib.link_slot(ct.byref(l),ct.byref(c),read(lib,s))
        if l.end:break
    return l,log
def test_link():
    locked,free=build(0),build(1);random.seed(5)
    # The build without answers stops at the first request, and never says anything but its broadcast.
    for mine in(None,MINE):
        l,log=converse(locked,mine,Pad())
        assert l.end==1 and l.state==OPEN and len(log)==1 and {x[1] for x in log}=={'0010111111'}
    l,log=converse(locked,None,Pad(),is_open=False);assert l.end==0 and {x[1] for x in log}=={'0111111111'} and not any(x[2] for x in log)
    # Same order of messages as in the recordings.
    l,log=converse(free,MINE,Pad());assert l.state==CONNECTED and l.end==0
    said=[x[1] for x in log]
    assert said[:4]==['0010111111','0010111111','0111111111','1111111111'],said[:5]
    j=said.index('0110111111');assert set(said[3:j])=={'1111111111'} and said[j+1:j+3]==['0000111111','1000111111']
    rest=[x.hex()[:4] for x in log_full[j+2:]];lights=[k for k,x in enumerate(rest) if x!='8fc0']
    assert rest[63]=='8842' and [rest[k] for k in lights[1:4]]==['8c1e','8c1f','8c1e'] and np.diff(lights[1:]).tolist()==[125]*(len(lights)-2),(lights,rest[:70])
    assert all(x[3] for x in log[j+1:]) and not any(x[2] for x in log[j:])
    # Somebody else's controller gets no answer, and does not end the run.
    l,log=converse(free,MINE,Pad(OTHER));assert l.state==OPEN and not l.end and {x[1] for x in log}=={'0010111111'}
    # Lost packets on both sides.
    done=[converse(free,MINE,Pad(),.05,slots=1500)[0].state==CONNECTED for _ in range(300)];assert sum(done)>=297,sum(done)
    # The ACK bit is off exactly after slots in which nothing intact came.
    l,log=converse(free,MINE,Pad(),.1,slots=1500)
    on=[k for k,x in enumerate(log) if x[0]==CONNECTED]
    if on:assert all((log[k+1][1][0]=='1')==log[k][4] for k in on[1:-1])
    l,c=Link(),Console();free.link_start(ct.byref(l),ct.byref(c),True,MINE)
    for s in(join(),filler(),filler()):free.link_slot(ct.byref(l),ct.byref(c),read(free,s))
    assert l.state==CONNECTED and l.confirmed
    bad=filler()
    for at in(120,150,180,210):bad=bad[:at]+'10'[int(bad[at])]+bad[at+1:] # Too many bytes to repair, but plainly a packet.
    free.link_slot(ct.byref(l),ct.byref(c),read(free,bad));assert names(c)[:10]=='0000111111'
    for _ in range(124):free.link_slot(ct.byref(l),ct.byref(c),None)
    assert not l.end;free.link_slot(ct.byref(l),ct.byref(c),None);assert l.end==3
    l,c=Link(),Console();free.link_start(ct.byref(l),ct.byref(c),False,MINE)
    free.link_slot(ct.byref(l),ct.byref(c),read(free,join()));assert l.state==JOINING
    free.link_slot(ct.byref(l),ct.byref(c),read(free,goodbye()));assert l.end==2
    # Reconnecting: pairing stays closed. A controller that is not welcomed asks again, and the host starts over each time.
    class Back(Pad):
        def __init__(self,who=MINE):super().__init__(who);self.state='join'
    l,log=converse(free,MINE,Back(),is_open=False);assert l.state==CONNECTED and l.confirmed and l.joins==1 and not any(x[2] for x in log)
    j=next(k for k,x in enumerate(log) if x[4]);assert log_full[j].hex()=='7fc0'+'00'*8 and log_full[j+1]==bytes([0x6f,0xc0,0xbb])+MINE[4:]+bytes(3) and log_full[j+2][:2]==b'\x0f\xc0' and log_full[j+3][:2]==b'\x8f\xc0'
    l,log=converse(free,MINE,Back(OTHER),is_open=False);assert l.state==CLOSED and not l.joins and {x[1] for x in log}=={'0111111111'}
    l,log=converse(locked,MINE,Back(),is_open=False);assert l.state==CLOSED and not l.joins and {x[1] for x in log}=={'0111111111'}
    l,c=Link(),Console();free.link_start(ct.byref(l),ct.byref(c),False,MINE);free.link_slot(ct.byref(l),ct.byref(c),read(free,join()))
    for _ in range(9):free.link_slot(ct.byref(l),ct.byref(c),None)
    assert l.state==CLOSED and not l.end and not c.linked and names(c)[:10]=='0111111111'
    free.link_slot(ct.byref(l),ct.byref(c),read(free,join()));assert l.joins==2 and names(c)==named(0x6f,0xbb,MINE)
    back=[converse(free,MINE,Back(),.1,slots=1500,is_open=False)[0] for _ in range(300)];assert sum(x.state==CONNECTED and x.confirmed for x in back)>=297
    print('Reconnecting: 300 tries with 10% loss each way, connected',sum(x.state==CONNECTED and x.confirmed for x in back))
    print('Pairing logic passed:',sum(done),'of 300 simulated pairings connected with 5% loss each way')

def test_live():
    """A run that stays: pairing with an unknown controller, loss and return, resending, vibration, switching off."""
    locked,lib=build(0),build(1);random.seed(7)
    def start(*who,lib=lib):
        l,c=Link(),Console();lib.link_live(ct.byref(l),ct.byref(c),b''.join(who)+bytes(64),len(who));return l,c
    def slot(l,c,s):lib.link_slot(ct.byref(l),ct.byref(c),read(lib,s));return bytes(c.section)
    # Nobody known: joining is ignored, and so is a request while pairing is closed.
    l,c=start();assert slot(l,c,join())[:2]==slot(l,c,request())[:2]==b'\x7f\xc0' and l.state==CLOSED
    # Pairing opens on request only, takes whoever asks, and closes after 20 s.
    lib.link_pair(ct.byref(l),ct.byref(c));assert c.pairing and bytes(c.section[:2])==b'\x2f\xc0' and l.state==OPEN
    for _ in range(2499):slot(l,c,None)
    assert c.pairing;slot(l,c,None);assert not c.pairing and l.state==CLOSED
    done=0
    for _ in range(300):
        l,c=start();pad=Pad(OTHER)
        for k in range(1500):
            if k%20==0:lib.link_pair(ct.byref(l),ct.byref(c)) # An impatient user.
            s=pad.hear(None if random.random()<.05 else names(c),c.pairing);slot(l,c,None if random.random()<.05 else s)
        done+=l.state==CONNECTED and bytes(l.mine)==OTHER and l.confirmed
    assert done>=297,done
    # The locked build can do none of this.
    k,c2=Link(),Console();locked.link_live(ct.byref(k),ct.byref(c2),MINE,1);locked.link_pair(ct.byref(k),ct.byref(c2));assert not c2.pairing and k.state==CLOSED
    # Eight are remembered, the oldest goes first, nobody is listed twice.
    who=[bytes([n])*8 for n in range(1,11)];table=(ct.c_uint8*64)();n=0
    for w in who+[who[-1],who[4]]:n=lib.link_remember(table,n,w)
    assert n==8 and bytes(table)==b''.join(who[2:])
    # Any remembered controller may connect, one at a time. A second one gets in when the first has gone.
    l,c=start(MINE,OTHER);assert slot(l,c,join(OTHER))[3:7]==OTHER[4:]
    for _ in range(10):slot(l,c,filler())
    slot(l,c,join(MINE));assert l.state==CONNECTED and bytes(l.mine)==OTHER
    slot(l,c,goodbye(OTHER));assert l.state==CLOSED;assert slot(l,c,join(MINE))[3:7]==MINE[4:]
    l,c=start(MINE);slot(l,c,join(OTHER));assert l.state==CLOSED
    # Connected, lost, back again, always in the same run.
    l,c=start(MINE)
    def connect():
        assert slot(l,c,join())[:3]==b'\x6f\xc0\xbb'
        for _ in range(70):slot(l,c,filler())
        assert l.state==CONNECTED and l.confirmed and c.linked
    connect()
    for _ in range(125):slot(l,c,None)
    assert l.left==3
    assert l.state==CLOSED and not l.end and not c.linked and bytes(c.section[:2])==b'\x7f\xc0';connect();assert l.joins==2
    # Pairing cannot be opened over a connected controller.
    lib.link_pair(ct.byref(l),ct.byref(c));assert l.state==CONNECTED and not c.pairing
    # The ACK bit asks for a repeat after a loss and after damage beyond repair, not after damage that was repaired.
    for s,bit in((filler(),1),(None,0),(damaged(report(True),4),0),(damaged(report(True),2),1),(filler(),1)):assert slot(l,c,s)[0]>>7==bit
    # Vibration: every other slot, then about a second of zeros, then nothing.
    lib.link_motors(ct.byref(l),180,90);said=[slot(l,c,filler()) for _ in range(40)]
    v=[x for x in said if x[:2]==b'\x9f\xc0'];assert len(v)>=19 and set(v)=={bytes([0x9f,0xc0,0,180,90]+[0]*5)}
    lib.link_motors(ct.byref(l),0,0);said=[slot(l,c,filler()) for _ in range(300)]
    v=[x for x in said if x[:2]==b'\x9f\xc0'];assert len(v)==60 and not any(v[0][2:]) and not any(x[:2]==b'\x9f\xc0' for x in said[130:])
    # Switching off: the command, until the controller says goodbye.
    lib.link_off(ct.byref(l));said=[slot(l,c,filler()) for _ in range(60)];assert 2<=sum(x[:2]==b'\x88\xc0' for x in said)<=3
    slot(l,c,goodbye());assert l.state==CLOSED and not l.end and not l.off and l.left==2
    connect();assert not any(slot(l,c,filler())[:2]==b'\x88\xc0' for _ in range(100))
    print('Live run passed:',done,'of 300 unknown controllers paired with 5% loss each way')

def test_four():
    """Four controllers at once: each pairs at the first free place, keeps it, and is served apart from the others."""
    lib=build(1);random.seed(9)
    who=[bytes([0x10+k])*8 for k in range(4)]
    class Seat(Pad):
        """Takes the place that the header names when it asks."""
        def __init__(self,who,known=False):super().__init__(who);self.place=None;self.state='join' if known else 'wait'
        def turn(self,c,heard):
            at=c.free if self.place is None or self.state!='on' and not(self.state in('asked','told') and self.n) else self.place
            s=''.join(f'{v:08b}' for v in c.sections[self.place if self.place is not None else min(at,3)]) if heard else None
            was=self.state;p=self.hear(s,c.pairing)
            if p and (self.place is None or self.state in('asked','join') and was!='asked'):self.place=c.free
            return p
    def slot(l,c,pads,loss=0.):
        said=(ct.c_void_p*4)();keep=[];listened=lib.links_listen(ct.byref(l))
        for p in pads:
            s=p.turn(c,random.random()>=loss)
            if s and random.random()>=loss and p.place is not None and p.place<4:
                assert listened>>p.place&1,(p.place,bin(listened))
                f=decoded(lib,s[28:328]);keep.append(f);said[p.place]=ct.addressof(f)
        lib.links_slot(ct.byref(l),ct.byref(c),said);return [bytes(v) for v in c.sections]
    def start(*known):
        l,c=Links(),Console();lib.links_live(ct.byref(l),ct.byref(c),b''.join(known)+bytes(64),len(known));return l,c
    states=lambda l:[v.state for v in l.at]
    for loss in(0.,.05):
        done=0
        for _ in range(60):
            l,c=start();pads=[];assert c.free==0 and lib.links_listen(ct.byref(l))==1
            for k in range(4):
                pads.append(Seat(who[k]));n=0
                while pads[-1].state!='on' or l.at[k].state!=CONNECTED or not l.at[k].confirmed:
                    if n%400==0:lib.links_pair(ct.byref(l),ct.byref(c))
                    slot(l,c,pads,loss);n+=1
                    if n>4000:break
                if n>4000:break
            good=states(l)==[CONNECTED]*4 and [bytes(v.mine) for v in l.at]==who and c.free==4 and not c.pairing
            done+=good;assert good or loss,(states(l),[p.state for p in pads])
        assert done>=57,done
    # Every one gets its own light, its own vibration, and is switched off alone.
    l,c=start(*who);pads=[Seat(w,True) for w in who];on=[];lights=[set() for _ in who]
    for p in pads:
        on.append(p)
        for _ in range(90):
            for k,s in enumerate(slot(l,c,on)):
                if s[0]&127==8 and s[1]!=0xc0:lights[k].add(s[1])
    assert lights==[{0x42},{0x43},{0x44},{0x45}] and c.free==4 and lib.links_listen(ct.byref(l))==15,lights
    lib.link_motors(ct.byref(l.at[2]),9,8);said=[slot(l,c,pads) for _ in range(20)]
    assert any(s[2][:5]==bytes([0x9f,0xc0,0,9,8]) for s in said) and not any(s[k][0]&127==0x1f for s in said for k in(0,1,3))
    # The second one goes: its place is the free one, the others stay, and it comes back there.
    pads.pop(1)
    for _ in range(130):slot(l,c,pads)
    assert states(l)==[CONNECTED,CLOSED,CONNECTED,CONNECTED] and c.free==1 and bytes(c.sections[1][:2])==b'\x7f\xc0' and lib.links_listen(ct.byref(l))==15
    pads.append(Seat(who[1],True))
    for _ in range(90):slot(l,c,pads)
    assert states(l)==[CONNECTED]*4 and bytes(l.at[1].mine)==who[1]
    # One that is switched off and on again at once takes a new place, and its old one is given up.
    l,c=start(*who);pads=[Seat(who[0],True)]
    for _ in range(90):slot(l,c,pads)
    pads=[Seat(who[0],True)]
    for _ in range(40):slot(l,c,pads)
    assert states(l)==[CLOSED,CONNECTED,CLOSED,CLOSED] and c.free==0
    # The offer to pair moves along when an earlier place becomes free.
    l,c=start(*who);pads=[Seat(w,True) for w in who[:2]]
    for k in(1,2):
        for _ in range(90):slot(l,c,pads[:k])
    lib.links_pair(ct.byref(l),ct.byref(c));assert bytes(c.sections[2][:2])==b'\x2f\xc0' and c.free==2
    pads.pop(0)
    for _ in range(130):slot(l,c,pads)
    assert bytes(c.sections[0][:2])==b'\x2f\xc0' and bytes(c.sections[2][:2])==b'\x7f\xc0' and c.pairing and c.free==0 and l.at[0].step>120
    print('Four at once passed:',done,'of 60 rounds in which four controllers pair one after the other with 5% loss each way')

def test_chatpad():
    """A chatpad is started when it asks, its lights follow its keys, and the rest of the traffic goes on."""
    lib=build(1);random.seed(11)
    chat=lambda *b:frame(bytes(18)+bytes(b),opening='0010',type_='00111011',middle='0'*8+'1111'+'0'*12)
    f=decoded(lib,chat(0,1,0x37,0x36,0)[28:328])
    assert (f.kind,f.intact,f.wrong,bytes(f.body[18:]))==(3,True,0,bytes([0,1,0x37,0x36,0]))
    l,c=Link(),Console();lib.link_live(ct.byref(l),ct.byref(c),MINE+bytes(56),1)
    def slot(s):lib.link_slot(ct.byref(l),ct.byref(c),read(lib,s));return bytes(c.section)
    def told(n,first=None):return [v[1] for v in(slot(first if first and not k else filler()) for k in range(n)) if v[0]&127==0x0c and v[1] not in(0x1e,0x1f)]
    def connect():
        slot(join())
        for _ in range(70):slot(filler())
        assert l.state==CONNECTED and l.confirmed
    connect();assert not told(300) # Nothing for a controller without one.
    t=told(64,chat(0xf0,3,0,1,1));assert t==[0x1b]*4,t # Until it answers.
    assert told(64,chat(0xf0,4,0,2,2))==[0x1d,0x18,0x10,0x03] and not told(300)
    for mods,say in((1,0x11),(0,0x10),(2,0x12),(0,0x10),(4,0x14),(0,0x10),(8,0x0b),(0,0x03)):
        assert told(20,chat(0,mods,0,0,0))==[say],mods
    assert not told(50,chat(0,0,0x37,0,0))+told(50,chat(0xf0,4,0x80,3,3))
    # Once a second the console's signal, also while a chatpad is used and the motors run.
    lib.link_motors(ct.byref(l),9,9);said=[slot(chat(0,k//40%2,0,0,0)) for k in range(1000)]
    assert sum(v[1] in(0x1e,0x1f) and v[0]&127==0x0c for v in said)==8 and sum(v[0]&127==0x1f for v in said)>450 and all(v[0]&128 for v in said)
    # One that was started before is taken over, and a new connection begins again.
    for _ in range(125):slot(None)
    assert l.state==CLOSED and not l.awake;connect();assert told(64,chat(0xf0,4,0,2,2))==[0x1d,0x18,0x10,0x03]
    print('Chatpad passed: started on request, four lights, nothing said without one')

def test_tuner():
    """Boards that are off by up to 25 millionths find the controller, sit on it and remember it."""
    lib=build(1);random.seed(8);tries=[];ends=[]
    for board in range(-50,51,2): # kHz between the controller and the untrimmed host
        t=Tuner();lib.tuner_start(ct.byref(t),0,False);seconds=0
        while abs(board-t.trim*.977)>22: # Assumed reach of a first contact.
            lib.tuner_search(ct.byref(t));seconds+=1;assert seconds<40,board
        tries.append(seconds);lib.tuner_connected(ct.byref(t));kept=0
        for _ in range(30):kept+=lib.tuner_measure(ct.byref(t),round((board-t.trim*.977)*1000+random.gauss(0,700)))
        off=board-t.trim*.977;ends.append(off);assert abs(off)<7 and t.learned and not t.fixed and 1<=kept<=2 and abs(t.home-t.trim)<=4,(board,off,kept)
        # After a reset it starts there, and does not search.
        u=Tuner();lib.tuner_start(ct.byref(u),t.home,True)
        for _ in range(60):lib.tuner_search(ct.byref(u));assert u.trim==t.home
    # A controller that follows the host is noticed, and the host does not run away.
    for off in(-20000,20000):
        t=Tuner();lib.tuner_start(ct.byref(t),-9,True)
        for _ in range(50):lib.tuner_measure(ct.byref(t),off)
        assert t.fixed and t.trim==-9
    # Never beyond the limit.
    t=Tuner();lib.tuner_start(ct.byref(t),0,False)
    for k in range(40):lib.tuner_measure(ct.byref(t),300000-977*t.trim)
    assert t.trim==120
    print(f'Tuner passed: found within {max(tries)} s, ends within {max(map(abs,ends)):.1f} kHz of the controller')

def test_led():
    """The patterns of the light."""
    lib=build(1);lib.led_level.argtypes=[ct.c_int,ct.c_uint32];lib.led_level.restype=ct.c_uint
    see=lambda state,ms:[lib.led_level(state,t) for t in range(0,ms,10)]
    flashes=lambda v:sum(a==0 and b>0 for a,b in zip(v,v[1:]))
    assert set(see(0,5000))=={0} and set(see(3,5000))=={255}
    slow=see(1,10000);assert set(slow)=={0,255} and flashes(slow)==9 and slow.count(255)==500
    fade=see(2,10000);assert max(fade)==255 and min(fade)==0 and max(abs(a-b) for a,b in zip(fade,fade[1:]))<8 and flashes(fade)==5
    saved=see(4,1000);assert set(saved)=={0,255} and flashes(saved)==3 and saved[0]==0 and saved[-1]==255
    print('Light passed: off, slow blink, fade, steady, three flashes')

PARTS=dict(bits=test_bits,signal=test_signal,controller=test_controller,repair=test_repair,link=test_link,live=test_live,four=test_four,chatpad=test_chatpad,tuner=test_tuner,led=test_led)
if __name__=='__main__':
    if len(sys.argv)>1:PARTS[sys.argv[1]]()
    else:
        jobs=[subprocess.Popen([sys.executable,'-B',__file__,k]) for k in PARTS]
        sys.exit(any([j.wait() for j in jobs]))
