#!/usr/bin/python3

# A gnuplot-based plotting widget for FLTK. See Fl_gnuplotlib_demo.py

import sys
import subprocess
import ctypes
from fltk import *
import gnuplotlib as gp
import Xlib
import Xlib.display
import Xlib.protocol.event
import Xlib.X
import Xlib.ext.shape
import Xlib.ext.xinput


import os

# The focus marker is a 1px dotted black rectangle, like FLTK's own, inset by
# this many pixels from the widget's edge so it isn't lost against the border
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
        self._watching_clicks      = False

        self.init_plot(**plot_options)

    # ---- focus marker: four 1px strips inside gnuplot's window ----
    # gnuplot owns a child X window covering the whole widget, so FLTK can't
    # draw over it. The overlay is four 1px strips, children of gnuplot's
    # window: a child always paints above its parent's contents, so gnuplot
    # clearing, redrawing or raising its window can't bury it (a sibling would
    # flicker, or vanish, on every replot with a gnuplot that raises its
    # window). The strips have an empty input shape so clicks fall through to
    # gnuplot. If gnuplot recreates its window, the strips go with it, and we
    # make new ones (see _x_events()).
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

    def _make_overlay(self):
        parent = self._get_gnuplot_window()
        if parent is None:
            return False
        screen = self._xdpy.screen()

        # 1px dotted line tiles: black/white alternating along the strip
        def tile(horizontal):
            (w,h) = (2,1) if horizontal else (1,2)
            pm = parent.create_pixmap(w,h,screen.root_depth)
            gc = pm.create_gc(foreground=screen.white_pixel)
            pm.fill_rectangle(gc,0,0,w,h)
            gc.change(foreground=screen.black_pixel)
            pm.fill_rectangle(gc,0,0,1,1)
            gc.free()
            return pm
        tiles = (tile(True), tile(False))

        # top, bottom, left, right. They're plain rectangles, so the clip
        # region gnuplot's XOR drawing sees is small and cheap
        self._overlay = [parent.create_window(0,0,1,1,0,screen.root_depth,
                                              background_pixmap = tiles[0 if horizontal else 1])
                         for horizontal in (True,True,False,False)]
        for pm in tiles: pm.free()
        for strip in self._overlay:
            # empty input shape: clicks fall through to gnuplot
            strip.shape_rectangles(Xlib.ext.shape.SO.Set, Xlib.ext.shape.SK.Input,
                                   0,0,0,[])
        self._layout_overlay()
        return True

    def _layout_overlay(self):
        if self._overlay is None:
            return
        w,h,m = self.w(), self.h(), _FOCUS_INSET
        lw,lh = max(w-2*m,1), max(h-2*m,1)
        geoms = ((m,m,lw,1), (m,h-1-m,lw,1), (m,m,1,lh), (w-1-m,m,1,lh))
        for strip,(x,y,sw,sh) in zip(self._overlay,geoms):
            strip.configure(x=x,y=y,width=sw,height=sh)
        self._xdpy.flush()

    def _update_focus_marker(self):
        if self._overlay is None:
            if not self._has_focus or not self._make_overlay():
                return
        for strip in self._overlay:
            if self._has_focus: strip.map()
            else:               strip.unmap()
        if self._has_focus:
            self._layout_overlay()
        self._xdpy.flush()

    def _destroy_overlay(self):
        if self._overlay is not None:
            for strip in self._overlay:
                strip.destroy()
            self._xdpy.flush()
        self._overlay = None

    def resize(self, x,y,w,h):
        super().resize(x,y,w,h)
        self._layout_overlay()

    # ---- mouse clicks ----
    # gnuplot owns the plot's X window and takes the clicks, so FLTK never sees
    # them. We watch the raw pointer buttons with XInput2 and check whether the
    # click landed inside the widget. We also watch gnuplot's window being
    # created, destroyed, resized or mapped, to keep the marker in sync with it.
    def _watch_x(self):
        if self._watching_clicks:
            return
        xid = fl_xid(self)
        if not xid:
            return
        win = self._xdpy.create_resource_object('window', xid)
        win.change_attributes(event_mask = Xlib.X.SubstructureNotifyMask)
        self._xdpy.screen().root.xinput_select_events(
            [(Xlib.ext.xinput.AllMasterDevices,
              Xlib.ext.xinput.RawButtonPressMask)])
        self._xdpy.flush()
        Fl.add_fd(self._xdpy.fileno(), self._x_events)
        self._watching_clicks = True

    def _pointer_in_widget(self):
        '''True if the pointer is over this widget, and nothing else is on top

We get raw pointer events for the whole screen, so a click on a window that
overlaps ours (a popup, another application) must not count. The deepest window
under the pointer has to be one of ours: our own X window, or something inside
it (gnuplot's window, the focus strips).'''
        xid = fl_xid(self)
        if not xid or not self.visible_r():
            return False

        # A modal FLTK window blocks input to everything else
        modal = Fl.modal()
        if modal is not None and modal != self.window():
            return False

        # Walk down from the root to the deepest window under the pointer
        w = self._xdpy.screen().root
        while True:
            child = w.query_pointer().child
            if not child:
                break
            w = child if hasattr(child,'query_pointer') else \
                self._xdpy.create_resource_object('window', child)

        # Is it us, or inside us?
        while w is not None and w.id != 0:
            if w.id == xid:
                break
            parent = w.query_tree().parent
            if not parent:
                return False
            w = parent if hasattr(parent,'query_tree') else \
                self._xdpy.create_resource_object('window', parent)
        else:
            return False

        p = self._xdpy.create_resource_object('window', xid).query_pointer()
        return 0 <= p.win_x < self.w() and 0 <= p.win_y < self.h()

    def _x_events(self, *args):
        clicked = False
        relayout = False
        while self._xdpy.pending_events():
            e = self._xdpy.next_event()
            if e.type == Xlib.X.CreateNotify or e.type == Xlib.X.DestroyNotify:
                # gnuplot (re)created or destroyed its window. Destroy the
                # strips ourselves: if we merely forgot them, they'd stay mapped
                # on screen with nothing tracking them. (This event can also be
                # stale, about a window that still holds our strips)
                self._gnuplot_x11_window = None
                self._destroy_overlay()
                relayout = True
            elif e.type in (Xlib.X.ConfigureNotify, Xlib.X.MapNotify):
                relayout = True
            elif e.type == 35: # GenericEvent
                # The button number is the 32-bit detail field after the
                # 2-byte device id and the 4-byte timestamp. Buttons 4-7
                # are the scroll wheel: it must not take focus, like in FLTK
                if getattr(e,'evtype',None) == Xlib.ext.xinput.RawButtonPress and \
                   int.from_bytes(bytes(e.data[6:10]),'little') <= 3 and \
                   self._pointer_in_widget():
                    clicked = True
        if clicked:
            self.take_focus()
        if relayout and self._has_focus:
            self._update_focus_marker()

    def close(self):
        '''Release X resources and stop watching the X connection

Called automatically on destruction. Safe to call more than once; the widget
cannot be used after this.'''
        if self._xdpy is None:
            return
        if self._watching_clicks:
            Fl.remove_fd(self._xdpy.fileno())
            self._watching_clicks = False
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

        # The old marker overlay belongs to the old plot setup; drop it. It
        # gets recreated on demand if we have focus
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
        if self._has_focus:
            self._update_focus_marker()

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

        # gnuplot's window exists now; make sure the marker is on top of it
        if self._overlay is None or self._has_focus:
            self._update_focus_marker()
