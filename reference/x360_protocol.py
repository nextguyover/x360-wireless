# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 nextguyover
"""The Xbox 360 wireless protocol in plain Python, written to be read next to README.md. Nothing here transmits.

Packets are strings of '0' and '1', one character per symbol, the first symbol first. No packages are needed.
Written apart from the firmware, so that tests/test_firmware.py can compare the two.

x360_protocol.py      prints the test vectors of README.md
"""
import struct

# ---------- radio ----------

SYMBOL_RATE=4e6/3
SLOT_US,B_US,C_US=8000,2736,3561 # Start of B and of the controller's packet, from the start of A.
CONTROLLERS=((3561,1),(4483,1),(5405,2),(6328,2)) # For controllers 1 to 4: start of their packet, and how many slots later A is on its channel.

def mhz(channel):return 2402+2*channel

# ---------- channel hopping ----------

TAPS=(1,3,4,5,7,10,11,13,18,19) # Of the first test console. A second one had others, see taps().

def taps(offer):
    """The feedback from the three bytes of a pairing offer, 0D D3 43 for example. The highest bit that is set is the polynomial's x^19."""
    mask=int.from_bytes(offer,'big')&0x7FFFF
    return tuple(t for t in range(1,20) if mask>>(19-t)&1)

def channels(word):
    """Channels of packets A and B for the 19-bit hop register."""
    a=(word&127)%41
    return a,(a+20)%41

def step(word,taps=TAPS):
    """The register one slot later. The oldest bit is the lowest."""
    before=channels(word)[0]
    while True:
        new=sum(word>>(19-t)&1 for t in taps)&1
        word=new<<18|word>>1
        if word&127<123 and channels(word)[0]!=before:return word

# ---------- error correction: Reed-Solomon over GF(256) ----------

EXP=[1]
for _ in range(254):EXP.append(EXP[-1]<<1^(0x171 if EXP[-1]&128 else 0))
LOG={v:k for k,v in enumerate(EXP)}
def mul(a,b):return EXP[(LOG[a]+LOG[b])%255] if a and b else 0

CONSOLE=(7,59,bytes.fromhex('E973EB5F58CC')) # First symbol, bytes with the parity, and the residue of every good packet.
CONTROLLER=(32,37,bytes.fromhex('19D6933199C4'))

def coded(bits,code):
    """The code's bytes. Here, and only here, the first symbol of a byte is its lowest bit."""
    first,size,_=code
    return [int(bits[k:k+8][::-1],2) for k in range(first,first+8*size,8)]

def residue(data):
    """The polynomial with these coefficients, lowest power first, at t^0 to t^5."""
    out=[]
    for k in range(6):
        v=0
        for j,b in enumerate(data):v^=mul(b,EXP[j*k%255])
        out.append(v)
    return bytes(out)

def intact(bits,code):return residue(coded(bits,code))==code[2]

def parity(bits,code):
    """The 48 symbols that belong after bits."""
    first,size,want=code
    data=coded(bits+'0'*48,code)
    # Six equations for six bytes, solved by elimination.
    m=[[EXP[(size-6+c)*k%255] for c in range(6)]+[a^b] for k,(a,b) in enumerate(zip(residue(data),want))]
    for c in range(6):
        p=next(r for r in range(c,6) if m[r][c]);m[c],m[p]=m[p],m[c]
        inverse=EXP[-LOG[m[c][c]]%255];m[c]=[mul(inverse,v) for v in m[c]]
        for r in range(6):
            if r!=c and m[r][c]:f=m[r][c];m[r]=[a^mul(f,b) for a,b in zip(m[r],m[c])]
    return ''.join(f'{row[6]:08b}'[::-1] for row in m)

# ---------- the fixed pattern ----------

HALF='1100110100100001010111011000100'
PATTERN=HALF+''.join('10'[int(c)] for c in HALF) # 31 symbols, then the same inverted.

def cover(bits,index):
    """Puts the pattern on or takes it off. index: place in the pattern of the first symbol."""
    return ''.join('01'[c!=PATTERN[(index+k)%62]] for k,c in enumerate(bits))

def spell(data):return ''.join(f'{v:08b}' for v in data)
def octets(bits):return bytes(int(bits[k:k+8],2) for k in range(0,len(bits),8))

# ---------- console packets ----------

CONSOLE_SYNC='1101001100010100' # Symbols 32 to 47, the same from both consoles.
CONSOLE_ID='110110111110001100111000011' # Symbols 48 to 74, of the first test console. A second one had another.
CONSOLE_OPENING='01'*16+CONSOLE_SYNC+CONSOLE_ID
EMPTY=bytes.fromhex('7FC0')
WELCOME,PAIRING_ANSWER=0x6F,0x2F

def message(*parts):
    """A section of ten bytes, filled up with zeros."""
    return b''.join(bytes([p]) if isinstance(p,int) else p for p in parts).ljust(10,b'\0')

def console_packet(word,slot,second=False,pairing=False,free=0,sections=(),ordinary=127,console=CONSOLE_ID):
    """Packet A (511 symbols) or B (479). free: the first free place for a controller, 0 to 3, or 4 for none.
    ordinary: a bit for each of the slots 2 to 8 ahead, 0 for a substitute channel."""
    sections=[message(s) for s in sections]+[message(EMPTY)]*(4-len(sections))
    p='01'*16+CONSOLE_SYNC+console+('10','01','00')[slot%3]+str(int(second))+str(int(pairing))+f'011{int(free):03b}'
    p+=f'{ordinary:07b}{word:019b}'+cover(spell(b''.join(sections)),54)
    return p+parity(p,CONSOLE)+('' if second else spell(b'\xC3'*4))

def read_console(bits):
    """The parts of a console packet, or None if its parity does not fit."""
    if not intact(bits,CONSOLE):return None
    body=octets(cover(bits[111:431],54))
    return dict(console=bits[48:75],second=bits[77]=='1',pairing=bits[78]=='1',free=int(bits[82:85],2),ordinary=int(bits[85:92],2),word=int(bits[92:111],2),
                sections=[body[k:k+10] for k in range(0,40,10)])

# ---------- controller packets ----------

CONTROLLER_SYNC='0001011001110101' # Symbols 32 to 47. Symbols 48 to 59 repeat the last twelve of the console's identifier.
CONTROLLER_OPENING='01'*16+CONTROLLER_SYNC+CONSOLE_ID[-12:]
REPORT,FILLER,CHATPAD=(1,0x28),(0,0x3B),(2,0x3B) # Symbols 60-63 and 88-95.
PAIR_REQUEST,PAIR_SECOND,JOIN,JOIN_SECOND,GOODBYE=(6,0x90),(6,0xE5),(15,0x91),(15,0xF7),(15,0xD5)
BUTTONS=('RS','LS','Back','Start','Right','Left','Down','Up','Y','X','B','A',None,'Guide','RB','LB') # Symbols 96 to 111.

def controller_packet(kind,body=b'',item=(15,0),console=CONSOLE_ID):
    """The 328 symbols that carry something. body: the report or the identifier, up to 20 bytes, or 23 with a chatpad's five at the end."""
    opening,type_=kind
    p='01'*16+CONTROLLER_SYNC+console[-12:]+f'{opening:04b}'+'0'*8+f'{item[0]:04b}{item[1]:012b}'+f'{type_:08b}'
    p+=cover(spell(body.ljust(23,b'\0')),0) # The three bytes after the body are zero as well.
    return p+parity(p,CONTROLLER)

def read_controller(bits):
    if not intact(bits,CONTROLLER):return None
    return dict(kind=(int(bits[60:64],2),int(bits[88:96],2)),item=(int(bits[72:76],2),int(bits[76:88],2)),body=octets(cover(bits[96:256],0)))

def report(pressed=(),lt=0,rt=0,lx=0,ly=0,rx=0,ry=0):
    keys=sum(1<<(15-k) for k,name in enumerate(BUTTONS) if name in pressed)
    return struct.pack('>HBB',keys,lt,rt)+struct.pack('<4h',lx,ly,rx,ry)

def read_report(body):
    keys,lt,rt=struct.unpack('>HBB',body[:4])
    return dict(pressed=[n for k,n in enumerate(BUTTONS) if n and keys>>(15-k)&1],lt=lt,rt=rt,**dict(zip(('lx','ly','rx','ry'),struct.unpack('<4h',body[4:12]))))

# ---------- test vectors ----------

IDENTIFIER=bytes.fromhex('1122334455667788') # Made up.
VECTORS={
    'Console A, closed, nobody connected, slot 0':lambda:console_packet(0x2A5B7,0),
    'Console B of the same slot':lambda:console_packet(0x2A5B7,0,second=True),
    'Console A, welcome for the identifier, slot 1':lambda:console_packet(step(0x2A5B7),1,sections=[message(WELCOME,0xC0,0xBB,IDENTIFIER[4:])]),
    'Controller, first connection packet':lambda:controller_packet(JOIN,IDENTIFIER,(0,0)),
    'Controller, filler':lambda:controller_packet(FILLER),
    'Controller, report: A and LB, LT 200, left stick fully left':lambda:controller_packet(REPORT,report(('A','LB'),lt=200,lx=-32768)),
}
if __name__=='__main__':
    for name,make in VECTORS.items():
        bits=make();print(f'{name}: {len(bits)} symbols\n  '+octets(bits.ljust(-(-len(bits)//8)*8,'0')).hex())
    word=0x2A5B7;out=[]
    for _ in range(12):out.append(channels(word)[0]);word=step(word)
    print('Channels of A from register 2A5B7:',*out)
