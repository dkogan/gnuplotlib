#!/usr/bin/python3

import sys
import os
import re

import numpy as np
import numpysane as nps
from fltk import *
from Fl_gnuplotlib import *

W_WINDOW = 1200
H_WINDOW = 600

# Layout: top row has conchoids plot + controls, bottom row has cpu
W_HALF   = W_WINDOW // 2
H_HALF   = H_WINDOW // 2

H_CONTROLS        = 30
H_CONTROLS_MARGIN = 10

N_HISTORY = 60  # seconds of history

def plot_conchoids(*args):
    N = int(Nconchoids.value())

    rho = np.linspace(0, 2*np.pi, 100)
    a   = nps.dummy(np.arange(-N//2,N//2), -1)
    conchoids.plot( rho,
                    1./np.cos(rho) + a*np.cos(rho),
                    _with  = f'lines lw {int(thickness.value())}',
                    set    = 'polar',
                    square = True,
                    xrange = [-5,5],
                    yrange = [-5,5] )

cpu_usage_0 = None
def read_cpu():
    '''Read per-CPU usage from /proc/stat. Returns fractional usage [0,1] per CPU.'''
    global cpu_usage_0
    cpu_usage = []
    with open('/proc/stat') as f:
        for line in f:
            if re.match(r'cpu[0-9]',line) is None: continue

            fields = [int(x) for x in line.split()[1:]]
            # fields: user nice system idle iowait irq softirq ...
            idle    = fields[3] + fields[4]  # idle + iowait
            total   = sum(fields)
            cpu_usage.append((idle, total))

    cpu_usage = np.array(cpu_usage)

    if cpu_usage_0 is None:
        ret = None
    else:
        ret = cpu_usage - cpu_usage_0
    cpu_usage_0 = cpu_usage
    return ret

read_cpu() # Read the initial state, to base off of
cpu_history = np.zeros((N_HISTORY, len(cpu_usage_0))) * np.nan

def plot_cpu(*args):
    global cpu_usage_0

    (d_idle, d_total) = read_cpu().T

    usage = 1.0 - d_idle / d_total

    cpu_history[:-1] = cpu_history[1:]
    cpu_history[-1]  = usage

    cpu_plot.plot( cpu_history.T,
                   _with = 'lines lw 2',
                   legend = np.array([f"cpu{i}" for i in range(cpu_history.shape[-1])]),
                   yrange = (-0.1, 1.1),
                   ylabel = 'Usage',
                   title  = 'CPU Usage' )
    Fl.repeat_timeout(1.0, plot_cpu)

def plot_helix(*args):

    th = np.linspace(0, 5*2*np.pi, 1000)

    # shape (N,3)
    p = nps.cat(np.cos(th), np.sin(th), th/4).T

    # shape (2,N,3)
    p = nps.cat(p,
                p * np.array((-1,-1,1)))

    helix_plot.plot(p,
                    _with = 'lines',
                    tuplesize = -3)


window    = Fl_Window(W_WINDOW, H_WINDOW, "plot demo")

conchoids = Fl_Gnuplotlib_Window(0, 0, W_HALF, H_HALF)

y = 0
Nconchoids = Fl_Hor_Value_Slider(W_HALF, y, W_HALF, H_CONTROLS,
                                 "Number")
Nconchoids.precision(0)
Nconchoids.step(2)
Nconchoids.bounds(2,10)
Nconchoids.type(FL_HORIZONTAL)
Nconchoids.value(6)
Nconchoids.callback(plot_conchoids)
y += H_CONTROLS + H_CONTROLS_MARGIN

thickness = Fl_Hor_Value_Slider(W_HALF, y, W_HALF, H_CONTROLS,
                                "Thickness")
thickness.precision(0)
thickness.step(1)
thickness.bounds(1,4)
thickness.type(FL_HORIZONTAL)
thickness.value(1)
thickness.callback(plot_conchoids)

cpu_plot = Fl_Gnuplotlib_Window(0, H_HALF, W_HALF, H_HALF)

helix_plot = Fl_Gnuplotlib_Window(W_HALF, H_HALF, W_HALF, H_HALF,
                                  _3d    = True,
                                  square = True,
                                  _set   = ('xyplane 0',
                                            'view ,,0.5'),)

window.resizable(window)
window.end()
window.show()

plot_conchoids()
plot_cpu()
plot_helix()

Fl.run()
