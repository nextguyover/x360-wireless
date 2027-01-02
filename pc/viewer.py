# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 nextguyover
"""Shows what the controller sends, without a virtual controller or a driver. THE ESP32 TRANSMITS while this runs.

viewer.py [--port COM7]
"""
from pathlib import Path
import argparse,time,queue,threading
import tkinter as tk
import link
from link import STICKS,battery_percent

BUTTONS=('Back','Start','LS','RS','LB','RB','Guide','A','B','X','Y','DU','DD','DL','DR')

BG='#0d151c'
PANEL='#1a2934'
INK='#eff7fa'
DIM='#a4bac9'
MINT='#6fedbb'
GOLD='#ffcc77'
NAMES={'DU':'Up','DD':'Down','DL':'Left','DR':'Right','LS':'LS click','RS':'RS click'}

class Filter:
    """What the controller said last."""
    def __init__(self):
        self.keys=frozenset();self.triggers={'LT':0,'RT':0};self.sticks={k:0 for k in STICKS}
    def update(self,report):
        if not report:return None
        self.keys=frozenset(report['pressed'].split())
        self.triggers={k:report[k] for k in self.triggers}
        self.sticks={k:report[k] for k in STICKS}
        return self.keys

class Viewer:
    def __init__(self,root,port,log=None):
        self.root=root
        root.title('x360-wireless viewer')
        root.configure(bg=BG)
        root.resizable(False,False)
        root.protocol('WM_DELETE_WINDOW',self.close)
        self.q=queue.Queue()
        self.stop=threading.Event()
        self.asks=queue.Queue()
        self.thread=threading.Thread(target=link.monitor,args=(port,log,self.q,self.stop,self.asks),daemon=True)
        c=self.c=tk.Canvas(root,width=720,height=720,bg=BG,highlightthickness=0)
        c.pack()
        def label(x,y,text,size=11,color=INK,weight='normal',anchor='w'):
            return c.create_text(x,y,text=text,anchor=anchor,fill=color,font=('Segoe UI',-size,weight))
        label(28,31,'x360-wireless',20,INK,'bold')
        label(172,32,'LIVE INPUTS',13,MINT,'bold')
        self.role=label(692,32,port+'   /   STARTING',12,DIM,'bold','e')
        self.port=port;self.link=-1;self.counts=[]
        self.status=label(28,65,'Connecting',14,DIM)
        self.count=label(692,65,'',13,DIM,'normal','e')
        c.create_line(28,87,692,87,fill='#314651')
        self.bars={}
        for side,x in [('LT',28),('RT',384)]:
            label(x,115,side,16,INK,'bold')
            c.create_rectangle(x+39,110,x+257,121,fill=PANEL,width=0)
            self.bars[side]=(x+39,c.create_rectangle(x+39,110,x+39,121,fill=MINT,width=0),label(x+308,115,'—',15,INK,'bold','e'))
        self.keys={}
        def key(k,x,y,w,h=46):
            color={'Y':'#ffda69','B':'#ff8785','X':'#7fbaff','A':MINT}.get(k,INK)
            a=c.create_rectangle(x-w/2,y-h/2,x+w/2,y+h/2,fill=PANEL,outline='#314651')
            b=label(x,y,NAMES.get(k,k),15,color,'bold','center')
            self.keys[k]=(a,b,color)
        key('LB',168,165,260)
        key('Guide',360,165,84)
        key('RB',552,165,260)
        for k,x,y in [('DU',138,228),('DL',65,279),('DR',211,279),('DD',138,330),
                      ('Y',582,228),('X',509,279),('B',655,279),('A',582,330)]:
            key(k,x,y,68)
        for k,x,y in [('Back',312,254),('Start',408,254),('LS',312,305),('RS',408,305)]:
            key(k,x,y,86)
        assert set(self.keys)==set(BUTTONS)
        c.create_line(28,377,692,377,fill='#314651')
        self.stick_ui={}
        for prefix,title,x in [('L','LEFT STICK',28),('R','RIGHT STICK',372)]:
            y=390; x1=x+320; y1=y+146
            c.create_rectangle(x,y,x1,y1,fill=PANEL,outline='#314651')
            label(x+14,y+25,title,11,DIM,'bold')
            xv=label(x+14,y+62,'X      +0',15,INK,'bold')
            yv=label(x+14,y+92,'Y      +0',15,INK,'bold')
            px0=x+188; py0=y+18; px1=x+304; py1=y+134
            c.create_rectangle(px0,py0,px1,py1,fill=BG,outline='#314651')
            cx=(px0+px1)/2; cy=(py0+py1)/2
            c.create_line(cx,py0+4,cx,py1-4,fill='#314651')
            c.create_line(px0+4,cy,px1-4,cy,fill='#314651')
            dot=c.create_oval(cx-6,cy-6,cx+6,cy+6,fill=DIM,outline='')
            self.stick_ui[prefix]=(dot,xv,yv,cx,cy,52)
        c.create_line(28,558,692,558,fill='#314651')
        self.rumble_ui=[]
        for k,x in enumerate((28,384)):
            label(x,582,('LEFT MOTOR','RIGHT MOTOR')[k],12,DIM,'bold')
            c.create_rectangle(x+92,577,x+257,588,fill=PANEL,width=0)
            self.rumble_ui.append((x+92,c.create_rectangle(x+92,577,x+92,588,fill=GOLD,width=0),label(x+308,582,'—',15,INK,'bold','e')))
        self.rumble=(-100,(0,0))
        self.note=label(28,632,'Waiting for an input report',17,INK,'bold')
        self.recent=label(28,663,'',14,DIM)
        for x,text,line in ((82,'Pair','PAIR'),(200,'Vibrate left','V 160 0'),(318,'Vibrate right','V 0 160'),(470,'Controller off','OFF')):
            width=130 if line=='OFF' else 104
            parts=(c.create_rectangle(x-width/2,684,x+width/2,710,fill=PANEL,outline='#314651'),label(x,697,text,12,INK,'bold','center'))
            for part in parts:c.tag_bind(part,'<Button-1>',lambda e,line=line:self.ask(line))
        self.power=100 # As the host starts. In converter steps, 100 is the firmware's limit.
        self.powertext=label(632,697,'Power 100',12,INK,'bold','center')
        for x,text,step in ((573,'−',-10),(691,'+',10)):
            parts=(c.create_rectangle(x-14,684,x+14,710,fill=PANEL,outline='#314651'),label(x,697,text,14,INK,'bold','center'))
            for part in parts:c.tag_bind(part,'<Button-1>',lambda e,step=step:self.set_power(self.power+step))
        self.last=self.signal=self.press=-100
        self.lastkeys=set()
        self.filter=Filter()
        self.values={}
        self.stickvalues={k:0 for k in STICKS}
        self.total=self.inputs=0
        self.message='Starting the radio'
        self.battery=''
        self.recenttext=''
        self.dead=False
        self.thread.start()
        root.after(25,self.tick)
        root.lift()
        root.attributes('-topmost',True)
        root.after(2500,lambda:root.attributes('-topmost',False))
        root.bind('<Escape>',lambda e:root.attributes('-topmost',False))
    def set_power(self,value):
        self.power=max(10,min(100,value))
        self.c.itemconfig(self.powertext,text=f'Power {self.power}')
        self.ask(f'AMP {self.power}')
    def ask(self,line):
        self.asks.put(line)
        if line.startswith('V '):self.root.after(600,lambda:self.asks.put('V 0 0'))
    def close(self):
        self.stop.set()
        if self.thread.is_alive():self.root.after(80,self.close)
        else:self.root.destroy()
    def show(self,t):
        keys=self.filter.keys
        self.values=self.filter.triggers
        self.stickvalues=dict(self.filter.sticks)
        if keys and keys!=self.lastkeys:
            self.press=t
            self.recenttext=' + '.join(NAMES.get(k,k) for k in BUTTONS if k in keys)
        self.lastkeys=keys
    def tick(self):
        c=self.c
        while not self.q.empty():
            t,e=self.q.get()
            if e.get('pad') and e['kind']!='status':continue # It shows the first controller.
            if e['kind'] in ('status','fatal'):
                self.message=e['message'][:50]
                self.dead=e['kind']=='fatal'
                self.signal=-100
            if e['kind']=='link':
                self.link=e['state']
                c.itemconfig(self.role,text=self.port+('   /   TRANSMITTING' if self.link>=0 else '   /   NOT TRANSMITTING'))
                if self.link!=5:self.filter=type(self.filter)();self.signal=-100;self.counts=[];self.inputs=0;self.show(t)
            if e['kind']=='counts':self.counts=(self.counts+[e])[-26:] # Five seconds.
            if e['kind']=='item' and e['number']==1:
                self.battery=f"   •   Battery {battery_percent(e['value'])}%"
            if e['kind']=='rumble':self.rumble=(t,e['motors'])
            if e['kind']!='packet':continue
            self.signal=t
            self.total+=1
            r=e['report']
            keys=self.filter.update(r)
            self.show(t)
            if keys is None:continue
            self.inputs+=1
            self.last=t
        now=time.monotonic()
        self.show(now)
        signal=now-self.signal<1
        # At rest a held button sends nothing new, so it stays current while packets arrive.
        active=self.inputs>0 and now-self.signal<.6
        status=self.message
        c.itemconfig(self.status,text=status+(self.battery if signal else ''),fill=MINT if signal else GOLD)
        rate=''
        if self.link==5 and len(self.counts)>1:
            a,b=self.counts[0],self.counts[-1]
            rate=f"{100*(b['intact']-a['intact'])/max(1,b['slots']-a['slots']):.1f}% received    /    {b['fixed']} repaired    /    {self.inputs:,} reports"
        c.itemconfig(self.count,text=rate)
        for k,(a,b,color) in self.keys.items():
            on=k in self.lastkeys
            c.itemconfig(a,fill=(MINT if active else GOLD) if on else PANEL)
            c.itemconfig(b,fill=BG if on else color)
        for k,(x,a,b) in self.bars.items():
            v=self.values[k] if active else 0
            c.coords(a,x,110,x+218*v/255,121)
            c.itemconfig(b,text=str(v) if active else '—')
        for side,(dot,xv,yv,cx,cy,r) in self.stick_ui.items():
            xkey,ykey=('LX','LY') if side=='L' else ('RX','RY')
            xv_=max(-32768,min(32767,self.stickvalues[xkey]))
            yv_=max(-32768,min(32767,self.stickvalues[ykey]))
            dx=r*xv_/32768; dy=r*yv_/32768
            c.coords(dot,cx+dx-6,cy-dy-6,cx+dx+6,cy-dy+6)
            c.itemconfig(dot,fill=MINT if active else DIM)
            color=INK if active else DIM
            c.itemconfig(xv,text=f'X {xv_:+6d}',fill=color)
            c.itemconfig(yv,text=f'Y {yv_:+6d}',fill=color)
        for (x,a,b),v in zip(self.rumble_ui,self.rumble[1]):
            c.coords(a,x,577,x+165*v/255,588)
            c.itemconfig(b,text=str(v))
        msg={5:'Connected, nothing pressed yet',4:'Connecting',1:'Pairing open',2:'Pairing',3:'Pairing',-1:'Radio off'}.get(self.link,'No controller connected')
        if active:msg=self.recenttext if self.lastkeys else 'Digital buttons released'
        elif self.lastkeys:msg='Last known press   •   Waiting for an update'
        c.itemconfig(self.note,text=msg,fill=GOLD if not active and self.lastkeys else INK)
        if self.recenttext:c.itemconfig(self.recent,text=f'Last detected   •   {self.recenttext}    /    {now-self.press:.1f} s ago')
        self.root.after(25,self.tick)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--port',help='for example COM7. Without it, the program looks for the ESP32')
    p.add_argument('--log',type=Path,metavar='FOLDER',help='keep a log of the run there')
    a=p.parse_args()
    root=tk.Tk()
    Viewer(root,a.port or link.find(),a.log and a.log/time.strftime('%Y%m%d-%H%M%S.jsonl'))
    root.mainloop()
