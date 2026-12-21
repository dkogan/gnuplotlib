#!/usr/bin/python3

# A gnuplot-based plotting widget for FLTK. See Fl_gnuplotlib_demo.py

import sys
import subprocess
import ctypes
from fltk import *
import gnuplotlib as gp
import Xlib
import Xlib.X
import Xlib.ext.xinput


import os

# The focus marker is a 1px dotted rectangle, like FLTK's own, inset by this
# many pixels so it isn't lost against the widget's border
_FOCUS_INSET = 3

def _have_nokeys():
    '''Check if gnuplot supports "nokeys" for external keyboard routing

and clientmessage
'''
    if not hasattr(_have_nokeys, '_result'):
        try:
            _have_nokeys._result = \
                0 == subprocess.call( (gp.gnuplot_executable, '-e', 'set terminal x11 nokeys'),
                                      stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL )
        except:
            _have_nokeys._result = False
    return _have_nokeys._result

class Fl_Gnuplotlib_Window(Fl_Window):
    def __init__(self, x,y,w,h, **plot_options):
        super().__init__(x,y,w,h)
        self.end()

        self._plot                 = None
        self._delayed_plot_options = None
        self._gnuplot_x11_window   = None
        self._xdpy                 = Xlib.display.Display()
        self._GNUPLOT_KEYPRESS     = self._xdpy.intern_atom('GNUPLOT_KEYPRESS')
        self._overlay              = None
        self._has_focus            = False
        self._watching_x           = False

        self.init_plot(**plot_options)

    # ---- focus marker ----
    # gnuplot's X window covers the whole widget, so FLTK can't draw over it.
    # The marker is 4 one-pixel strips that are children of gnuplot's window: a
    # child paints above its parent, so gnuplot redrawing or raising its window
    # can't bury it. Plain strips (not one big shaped window) keep the clip
    # region for gnuplot's XOR drawing (zoom box, coords) small and cheap.
    def _update_focus_marker(self):
        if self._overlay is None:
            parent = self._get_gnuplot_window() if self._has_focus else None
            if parent is None:
                return
            scr  = self._xdpy.screen()
            # 2x2 checkerboard: a 1px strip of it is dotted
            tile = parent.create_pixmap(2,2,scr.root_depth)
            gc   = tile.create_gc(foreground=scr.white_pixel)
            tile.fill_rectangle(gc,0,0,2,2)
            gc.change(foreground=scr.black_pixel)
            tile.fill_rectangle(gc,0,0,1,1)
            tile.fill_rectangle(gc,1,1,1,1)
            gc.free()
            self._overlay = [parent.create_window(0,0,1,1,0,scr.root_depth,
                                                  background_pixmap = tile)
                             for _ in range(4)]
            tile.free()

        if self._has_focus:
            w,h,m = self.w(), self.h(), _FOCUS_INSET
            lw,lh = max(w-2*m,1), max(h-2*m,1)    # top, bottom, left, right
            for strip,(x,y,sw,sh) in zip(self._overlay,
                                         ((m,m,lw,1), (m,h-1-m,lw,1),
                                          (m,m,1,lh), (w-1-m,m,1,lh))):
                strip.configure(x=x,y=y,width=sw,height=sh)
        for strip in self._overlay:
            if self._has_focus: strip.map()
            else:               strip.unmap()
        self._xdpy.flush()

    def _destroy_overlay(self):
        for strip in self._overlay or ():
            strip.destroy()
        if self._overlay:
            self._xdpy.flush()
        self._overlay = None

    def resize(self, x,y,w,h):
        super().resize(x,y,w,h)
        if self._has_focus:
            self._update_focus_marker()

    # ---- mouse clicks ----
    # gnuplot's window takes the clicks, so FLTK never sees them. Watch the raw
    # pointer buttons of the whole screen with XInput2 instead. We also watch
    # for gnuplot creating/destroying its window, to keep the marker with it.
    def _watch_x(self):
        if self._watching_x:
            return
        xid = fl_xid(self)
        if not xid:
            return
        self._xdpy.create_resource_object('window', xid).change_attributes(
            event_mask = Xlib.X.SubstructureNotifyMask)
        self._xdpy.screen().root.xinput_select_events(
            [(Xlib.ext.xinput.AllMasterDevices,
              Xlib.ext.xinput.RawButtonPressMask)])
        self._xdpy.flush()
        Fl.add_fd(self._xdpy.fileno(), self._x_events)
        self._watching_x = True

    def _pointer_in_widget(self):
        '''Is the widget (or something in it) the topmost thing under the pointer?

Raw events cover the whole screen: a click on a window stacked over us doesn't
count'''
        xid = fl_xid(self)
        if not xid or not self.visible_r():
            return False
        w = self._xdpy.screen().root
        while w:
            w = w.query_pointer().child      # next window down, or 0
            if w and w.id == xid:
                return True
        return False

    def _x_events(self, *args):
        clicked = update_marker = False
        while self._xdpy.pending_events():
            e = self._xdpy.next_event()
            if e.type in (Xlib.X.CreateNotify, Xlib.X.DestroyNotify, Xlib.X.MapNotify):
                # gnuplot (re)made or lost its window; the marker was in it
                if e.type != Xlib.X.MapNotify:
                    self._gnuplot_x11_window = None
                    self._destroy_overlay()
                update_marker = True
            elif e.type == 35 and e.evtype == Xlib.ext.xinput.RawButtonPress:
                # Buttons 4-7 are the scroll wheel, which doesn't focus in FLTK
                if int.from_bytes(e.data[6:10], 'little') <= 3 and \
                   self._pointer_in_widget():
                    clicked = True
        if clicked:
            self.take_focus()
        if update_marker and self._has_focus:
            self._update_focus_marker()

    def close(self):
        '''Release X resources and stop watching the X connection

Called automatically on destruction. Safe to call more than once; the widget
cannot be used after this.'''
        if self._xdpy is None:
            return
        if self._watching_x:
            Fl.remove_fd(self._xdpy.fileno())
            self._watching_x = False
        try:
            self._destroy_overlay()
        except Exception:
            pass # the window may already be gone
        self._plot = None
        self._xdpy.close()
        self._xdpy = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def init_plot(self, **plot_options):
        if 'terminal' in plot_options:
            raise Exception("Fl_Gnuplotlib_Window needs control of the terminal, but the user asked for a specific 'terminal'")

        self._destroy_overlay()

        if self._plot is not None:
            self._plot = None

        self._delayed_plot_options = None
        self._gnuplot_x11_window   = None

        # Might fail if a buggy pyfltk is used:
        #   https://sourceforge.net/p/pyfltk/mailman/pyfltk-user/thread/87wmpllwt3.fsf%40secretsauce.net/#msg58754412
        xid = fl_xid(self)
        if xid == 0:
            # I don't have an xid (yet?), so I delay the init
            self._delayed_plot_options = plot_options
            return

        # Flush the X connection to ensure the window is created on the
        # X server before passing the XID to gnuplot's outboard driver
        # (which connects to the X server independently)
        Fl.flush()

        gp.add_plot_option(plot_options,
                           terminal = f'x11 window "0x{xid:x}" {" nokeys" if _have_nokeys() else ""}')

        self._plot = gp.gnuplotlib(**plot_options)
        self._watch_x()

    def _get_gnuplot_window(self):
        if self._gnuplot_x11_window is None:
            xid = fl_xid(self)
            if not xid:
                return None
            children = self._xdpy.create_resource_object('window', xid).query_tree().children
            if not children:
                return None
            self._gnuplot_x11_window = children[0]
        return self._gnuplot_x11_window

    def _send_keypress(self, keysym, pixel_x, pixel_y):
        """Forward a key event to gnuplot_x11 via X11 ClientMessage."""

        if self._get_gnuplot_window() is None:
            return

        event = Xlib.protocol.event.ClientMessage(
            window      = self._gnuplot_x11_window,
            client_type = self._GNUPLOT_KEYPRESS,
            data        = (32, [keysym,
                                ctypes.c_uint32(pixel_x).value,
                                ctypes.c_uint32(pixel_y).value,
                                0, 0]))
        self._gnuplot_x11_window.send_event(event)
        self._xdpy.flush()

    def handle(self, event):
        if event == FL_FOCUS or event == FL_UNFOCUS:
            self._has_focus = (event == FL_FOCUS)
            self._update_focus_marker()
            return 1
        if event == FL_KEYBOARD and _have_nokeys() and self._plot is not None:
            # FLTK delivers keys only to the focused widget, so this is
            # focused-only routing
            key = Fl.event_key()
            # Take all ASCII things and the arrow keys
            if (0x20 <= key <= 0x7e and key != ord('q')) or \
               key in (0xff51, 0xff52, 0xff53, 0xff54):  # Left, Up, Right, Down
                self._send_keypress(key, Fl.event_x(), Fl.event_y())
                return 1
        return super().handle(event)

    def plot(self, *args, **kwargs):

        if self._plot is None:
            if self._delayed_plot_options is None:
                raise Exception("plot has not been initialized")

            self.init_plot(**self._delayed_plot_options)
            if self._plot is None:
                raise Exception("plot has not been initialized. Delayed initialization failed")

        self._plot.plot(*args, **kwargs)

        # gnuplot's window may have just appeared: the marker goes in it
        if self._has_focus:
            self._update_focus_marker()
