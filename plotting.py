"""
Chromatogram drawing. Every draw_* function draws into a matplotlib Figure the
caller owns (the GUI preview canvas, or a throwaway Figure for export); nothing
here saves files or touches pyplot global state.

Layouts:
  Individual      one figure per run: primary curve + secondary curves on
                  their own y-axes, fraction/injection marks (the classic plot)
  Overlay         one curve (e.g. UV 1_280) from every run on one set of axes
  Stacked panels  the same curve, one panel per run, shared x-axis

Every draw_* returns a list of warnings (runs skipped, curve stand-ins used).
"""

import re
from itertools import cycle

import numpy as np
from matplotlib import colormaps

from unicorn import resolve_curve

LAYOUTS = ('Overlay', 'Stacked panels', 'Individual (one figure per run)')
INDIVIDUAL = LAYOUTS[2]

_MARKERS = ('o', 's', '^', 'D', 'v', 'P', 'X', '*')
_SIGNAL_COLORS = ['tab:blue', 'tab:red', 'tab:green', 'tab:orange', 'tab:purple']
_FRACTION_LABEL = re.compile(r'^(\d+(\.[A-Z]\.\d+)?|[A-Z]\d+)$')  # 7, 1.A.3, B4 - not Waste / Out 1

DEFAULTS = dict(
    primary=None, secondary=(), xlim=None, ylim=None, normalize=False,
    shared_scale=False, align_injection=False, peaks=False, peak_prominence=0.05,
    label_fontsize=7, title=None,
)


def figure_size(layout, n_samples):
    if layout == 'Overlay':
        return (10, 6)
    if layout == 'Stacked panels':
        return (10, max(2.5, 1.6 * n_samples))
    return (12, 7)


# ---------- data helpers ----------

def _offset(sample, opts):
    if opts['align_injection'] and sample['injection'] is not None:
        return sample['injection']
    return 0.0


def _xy(curve, offset):
    a = np.asarray(curve['data'], dtype=float)
    if a.size == 0:
        return np.empty(0), np.empty(0)
    return a[:, 0] - offset, a[:, 1]


def _window(x, xlim):
    """Boolean mask of the points inside xlim = (lo|None, hi|None)."""
    m = np.ones(x.shape, bool)
    if xlim:
        if xlim[0] is not None:
            m &= x >= xlim[0]
        if xlim[1] is not None:
            m &= x <= xlim[1]
    return m


def _norm(y, mask):
    """Min-max scale to 0-100 % using only the visible window."""
    vis = y[mask] if mask.any() else y
    lo, hi = float(vis.min()), float(vis.max())
    return (y - lo) / (hi - lo) * 100 if hi > lo else np.zeros_like(y)


def detect_peaks(x, y, mask, prominence_frac):
    """Peak positions (x) inside the visible window, at least prominence_frac of
    the window's signal range tall."""
    from scipy.signal import find_peaks
    xv, yv = x[mask], y[mask]
    if xv.size < 3:
        return []
    span = float(yv.max() - yv.min())
    if span <= 0:
        return []
    idx, _ = find_peaks(yv, prominence=span * prominence_frac)
    return [(float(xv[i]), float(yv[i])) for i in idx]


def _stagger(peaks, x_range, min_gap_frac=0.045):
    """Give each peak a vertical level so close peaks' labels don't overlap."""
    min_gap = x_range * min_gap_frac
    last = {}
    out = []
    for px, py in sorted(peaks):
        level = 0
        while level in last and px - last[level] < min_gap:
            level += 1
        last[level] = px
        out.append((px, py, level))
    return out


def _label_peaks(ax, leveled, step, fontsize, color='black'):
    for px, py, level in leveled:
        ax.text(px, py + level * step, f"{px:.2f}", color=color, fontsize=fontsize,
                ha='center', va='bottom')


def _x_label(samples, opts):
    units = {c.get('xunit', 'ml').lower() for s in samples for c in s['curves'].values()}
    unit = units.pop() if len(units) == 1 else 'ml'
    base = {'ml': 'Volume (mL)', 'min': 'Time (min)', 'cv': 'Column volumes (CV)'}.get(unit, f"x ({unit})")
    if opts['align_injection']:
        base = base.replace(' (', ' from injection (', 1)
    return base


def _x_extent(arrays, xlim):
    xs = [x for x in arrays if x.size]
    d_lo = min(float(x.min()) for x in xs) if xs else 0.0
    d_hi = max(float(x.max()) for x in xs) if xs else 1.0
    lo = xlim[0] if xlim and xlim[0] is not None else d_lo
    hi = xlim[1] if xlim and xlim[1] is not None else d_hi
    return lo, hi


def _apply_ylim(ax, ylim):
    if ylim:
        ax.set_ylim(bottom=ylim[0], top=ylim[1])


def _draw_events(ax, sample, names, offset, xlim, fontsize):
    for name in names:
        curve = sample['curves'].get(name)
        if not curve or curve['type'] != 'event':
            continue
        for vol, txt in curve['data']:
            vol -= offset
            if xlim and ((xlim[0] is not None and vol < xlim[0]) or (xlim[1] is not None and vol > xlim[1])):
                continue
            txt = (txt or '').strip()
            if name == 'Fractions':
                if not _FRACTION_LABEL.match(txt):
                    continue
                ax.axvline(vol, color='grey', linestyle='--', alpha=0.5, linewidth=0.8)
            elif name == 'Injection':
                ax.axvline(vol, color='tab:red', linestyle=':', alpha=0.8, linewidth=1)
                txt = 'Inj'
            else:
                ax.axvline(vol, color='tab:purple', linestyle=':', alpha=0.6, linewidth=0.8)
                txt = txt[:18] or name
            ax.text(vol, 0.02, txt, transform=ax.get_xaxis_transform(), rotation=90,
                    fontsize=fontsize, va='bottom', ha='right')


# ---------- layouts ----------

def draw_individual(fig, sample, **kw):
    """The classic per-run plot: primary curve on the left axis, each secondary
    signal on its own right-hand axis (or all on one axis as 0-100 %)."""
    opts = {**DEFAULTS, **kw}
    fig.clear()
    fig.set_layout_engine('constrained')
    ax1 = fig.subplots()
    warnings = []
    offset = _offset(sample, opts)
    xlim, norm = opts['xlim'], opts['normalize']

    pname, pcurve = resolve(sample, opts['primary'], warnings)
    plot = ([(pname, pcurve)] if pcurve else []) + [
        (n, sample['curves'][n]) for n in opts['secondary']
        if n != pname and n in sample['curves'] and sample['curves'][n]['type'] == 'signal']

    lines = []
    arrays = []
    for i, (name, curve) in enumerate(plot):
        x, y = _xy(curve, offset)
        if x.size == 0:
            continue
        arrays.append(x)
        mask = _window(x, xlim)
        color = _SIGNAL_COLORS[i % len(_SIGNAL_COLORS)]
        if norm:
            y = _norm(y, mask)
            ax, label = ax1, "Relative intensity (%)"
        else:
            ax = ax1 if i == 0 else ax1.twinx()
            if i > 1:
                ax.spines['right'].set_position(('outward', 60 * (i - 1)))
            label = f"{name} ({curve['unit']})" if curve.get('unit') else name
        line, = ax.plot(x, y, color=color, label=name, linewidth=1.2)
        lines.append(line)
        if not norm or i == 0:
            ax.set_ylabel(label, color=color if not norm else 'black')
            ax.tick_params(axis='y', labelcolor=color if not norm else 'black')
        if i == 0 and opts['peaks']:
            pk = detect_peaks(x, y, mask, opts['peak_prominence'])
            lo, hi = (float(y[mask].min()), float(y[mask].max())) if mask.any() else (0.0, 1.0)
            _label_peaks(ax, _stagger(pk, np.ptp(x[mask]) if mask.any() else 1.0),
                         (hi - lo) * 0.06, opts['label_fontsize'])
            ax.set_ylim(top=hi + (hi - lo) * 0.15)

    _draw_events(ax1, sample, opts['secondary'], offset, xlim, opts['label_fontsize'])
    lo, hi = _x_extent(arrays, xlim)
    ax1.set_xlim(lo, hi)
    ax1.set_xlabel(_x_label([sample], opts))
    ax1.set_title(sample['name'])
    ax1.grid(True, alpha=0.3)
    if not norm:
        _apply_ylim(ax1, opts['ylim'])
    if lines:
        ax1.legend(lines, [l.get_label() for l in lines], loc='upper left', fontsize=8)
    return warnings


def draw_overlay(fig, samples, **kw):
    """One curve from every run on a single axis. shared_scale=False normalizes
    each run to 0-100 % of its own visible range (compare shape); True plots raw
    values (compare amounts)."""
    opts = {**DEFAULTS, **kw}
    fig.clear()
    fig.set_layout_engine('constrained')
    ax = fig.subplots()
    warnings = []
    n = len(samples)
    colors = cycle(colormaps['tab10' if n <= 10 else 'tab20'].colors)
    markers = cycle(_MARKERS)
    units, arrays = set(), []

    for sample in samples:
        color, marker = next(colors), next(markers)
        name, curve = resolve(sample, opts['primary'], warnings)
        if not curve:
            continue
        x, y = _xy(curve, _offset(sample, opts))
        if x.size == 0:
            continue
        arrays.append(x)
        mask = _window(x, opts['xlim'])
        if not opts['shared_scale']:
            y = _norm(y, mask)
        units.add(curve.get('unit') or '')
        ax.plot(x, y, color=color, linewidth=1.1, label=sample['name'])
        if opts['peaks']:
            for px, py in detect_peaks(x, y, mask, opts['peak_prominence']):
                ax.plot(px, py, marker=marker, color=color, markersize=5, linestyle='None')

    lo, hi = _x_extent(arrays, opts['xlim'])
    ax.set_xlim(lo, hi)
    ax.axhline(0, color='gray', linewidth=0.5, linestyle=':')
    ax.set_xlabel(_x_label(samples, opts))
    if opts['shared_scale']:
        ax.set_ylabel(f"{opts['primary']} ({'/'.join(sorted(u for u in units if u)) or 'a.u.'})")
    else:
        ax.set_ylabel(f"{opts['primary']} (% of each run's max)")
        ax.set_ylim(-3, 108)
    _apply_ylim(ax, opts['ylim'])
    if opts['title']:
        ax.set_title(opts['title'])
    ax.grid(True, alpha=0.3)
    handles, labels = ax.get_legend_handles_labels()
    if handles:
        fig.legend(handles, labels, loc='outside right center',
                   ncol=2 if n > 25 else 1, fontsize=7, frameon=False)
    return warnings


def draw_stacked(fig, samples, **kw):
    """One panel per run (shared x-axis), run name inside its panel. Event curves
    ticked in `secondary` (e.g. Fractions) are marked in every panel."""
    opts = {**DEFAULTS, **kw}
    fig.clear()
    if not samples:
        return []
    fig.set_layout_engine('constrained')
    warnings = []
    axes = fig.subplots(len(samples), 1, sharex=True, squeeze=False)[:, 0]

    prepared = []
    for sample in samples:
        name, curve = resolve(sample, opts['primary'], warnings)
        off = _offset(sample, opts)
        x, y = _xy(curve, off) if curve else (np.empty(0), np.empty(0))
        prepared.append((sample, curve, off, x, y))
    lo, hi = _x_extent([p[3] for p in prepared], opts['xlim'])
    xr = (lo, hi)

    panels = []
    for sample, curve, off, x, y in prepared:
        mask = _window(x, xr) if x.size else np.zeros(0, bool)
        if mask.any():
            ymin, ymax = float(y[mask].min()), float(y[mask].max())
        else:
            ymin, ymax = 0.0, 1.0
        peaks = detect_peaks(x, y, mask, opts['peak_prominence']) if (opts['peaks'] and mask.any()) else []
        leveled = _stagger(peaks, hi - lo)
        panels.append((ymin, ymax, leveled))

    if opts['shared_scale']:
        g_lo = min(p[0] for p in panels)
        g_hi = max(p[1] for p in panels)
        g_lv = max((lv for p in panels for *_, lv in p[2]), default=0)

    for ax, (sample, curve, off, x, y), (ymin, ymax, leveled) in zip(axes, prepared, panels):
        if opts['shared_scale']:
            ymin, ymax, max_lv = g_lo, g_hi, g_lv
        else:
            max_lv = max((lv for *_, lv in leveled), default=0)
        span = (ymax - ymin) or 1.0
        if x.size:
            ax.plot(x, y, color='black', linewidth=0.8)
        ax.axhline(0, color='gray', linewidth=0.4, linestyle=':')
        _draw_events(ax, sample, opts['secondary'], off, xr, max(opts['label_fontsize'] - 1, 4))
        step = span * 0.09
        _label_peaks(ax, leveled, step, opts['label_fontsize'])
        ax.set_ylim(ymin - span * 0.05, ymax + span * (0.3 + max_lv * 0.13))
        _apply_ylim(ax, opts['ylim'])
        ax.set_xlim(lo, hi)
        ax.text(0.01, 0.92, sample['name'], transform=ax.transAxes,
                fontsize=8, fontweight='bold', ha='left', va='top')
        ax.set_ylabel((curve.get('unit') or '') if curve else '', fontsize=7)
        ax.tick_params(axis='y', labelsize=6)

    axes[-1].set_xlabel(_x_label(samples, opts))
    title = opts['title'] or opts['primary']
    if title:
        fig.suptitle(title)
    return warnings


def resolve(sample, wanted, warnings):
    name, curve = resolve_curve(sample, wanted)
    if curve is None:
        warnings.append(f"{sample['name']}: no '{wanted}' curve - skipped")
    elif name != wanted:
        warnings.append(f"{sample['name']}: no '{wanted}', plotted '{name}' instead")
    return name, curve


def draw(fig, layout, samples, **kw):
    if layout == 'Overlay':
        return draw_overlay(fig, samples, **kw)
    if layout == 'Stacked panels':
        return draw_stacked(fig, samples, **kw)
    return draw_individual(fig, samples[0], **kw)
