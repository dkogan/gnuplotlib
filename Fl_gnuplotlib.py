#!/usr/bin/python3

# A gnuplot-based plotting widget for FLTK. See Fl_gnuplotlib_demo.py

import sys
import subprocess
import ctypes
from fltk import *
import gnuplotlib as gp
import Xlib


import os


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

        self.init_plot(**plot_options)

    def init_plot(self, **plot_options):
        if 'terminal' in plot_options:
            raise Exception("Fl_Gnuplotlib_Window needs control of the terminal, but the user asked for a specific 'terminal'")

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
        if not _have_nokeys() or self._plot is None:
            return super().handle(event)
        if event == FL_FOCUS or event == FL_UNFOCUS:
            return 1
        if event == FL_ENTER:
            self.take_focus()
            return 1
        if event == FL_KEYBOARD:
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
