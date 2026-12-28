# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 nextguyover
"""Saves a picture of a tkinter window. Windows draws the window itself, so nothing else on the screen can get into it."""
import ctypes as C
from ctypes import wintypes as W
from PIL import Image

def save(root,path):
    root.update();user,gdi=C.WinDLL('user32'),C.WinDLL('gdi32')
    for f in(user.GetDC,gdi.CreateCompatibleDC,gdi.CreateCompatibleBitmap,gdi.SelectObject):f.restype=W.HANDLE
    window=W.HWND(root.winfo_id());box=W.RECT();user.GetClientRect(window,C.byref(box));w,h=box.right,box.bottom
    screen=W.HANDLE(user.GetDC(None));dc=W.HANDLE(gdi.CreateCompatibleDC(screen));bitmap=W.HANDLE(gdi.CreateCompatibleBitmap(screen,w,h));gdi.SelectObject(dc,bitmap)
    if not user.PrintWindow(window,dc,3):raise RuntimeError('No picture') # Only the inside.
    head=(C.c_int32*10)(40,w,-h,1|32<<16);data=C.create_string_buffer(4*w*h)
    gdi.GetDIBits(dc,bitmap,0,h,data,head,0)
    gdi.DeleteDC(dc);gdi.DeleteObject(bitmap);user.ReleaseDC(None,screen)
    Image.frombuffer('RGB',(w,h),data.raw,'raw','BGRX',0,1).save(path)
