"""
Loaders for ÄKTA / UNICORN data. Each run becomes one sample dict:

    {'path', 'name', 'curves': {curve_name: curve}, 'injection': float | None,
     'warnings': [str], 'use': True}

    curve = {'type': 'signal', 'data': [(x, y), ...], 'unit': str, 'xunit': str}
          | {'type': 'event',  'data': [(x, text), ...], 'xunit': str}

Two inputs are supported:
  * UNICORN 6+ result .zip files (parsed directly, no UNICORN licence needed)
  * UNICORN curve-export .csv files (UTF-16 or UTF-8, tab/comma/semicolon
    separated, 3-row header: chromatogram / curve name / unit, then x,y
    column pairs). One CSV may hold several runs (one per chromatogram name in
    the first header row); each becomes its own sample.
"""

import csv
import io
import re
import struct
import zipfile
from collections import OrderedDict
from pathlib import Path
from xml.etree import ElementTree

import xmltodict

SUPPORTED = ('.zip', '.csv')

# Event curves that are never useful on a plot (hundreds of method-log lines).
HIDDEN_EVENTS = {'Run Log', 'Logbook', 'Run log'}


# --------------------------------------------------------------------------
# UNICORN 6+ .zip result files
# --------------------------------------------------------------------------

def return_on_failure(errors=(Exception,), default_value=None):
    def decorator(f):
        def applicator(*args, **kwargs):
            try:
                return f(*args, **kwargs)
            except errors:
                return default_value
        return applicator
    return decorator


try_except_wrapper = return_on_failure(errors=(Exception,), default_value=None)


class PcUni6(OrderedDict):
    """Parses UNICORN zip files, including nested signal data."""
    _zip_magic_start = b'\x50\x4B\x03\x04\x2D\x00\x00\x00\x08'
    _zip_magic_end = b'\x50\x4B\x05\x06\x00\x00\x00\x00'

    def __init__(self, inp_file):
        super().__init__()
        self.file_name = inp_file
        self._loaded = False

    def load_all_xml(self):
        if not self._loaded:
            self.load()
        for key in [k for k in self.keys() if (".Xml" in k and "dict" not in k)]:
            self._xml_parse(key)

    def load(self):
        self._loaded = True
        with open(self.file_name, 'rb') as f:
            input_zip = zipfile.ZipFile(f)
            zip_data = {i: input_zip.read(i) for i in input_zip.NameToInfo}
            self.update(zip_data)
            for key, val in zip_data.items():
                tmp_raw = io.BytesIO(val)
                if tmp_raw.read(9) == self._zip_magic_start:
                    proper_zip = tmp_raw.getvalue()
                    f_end = proper_zip.rindex(self._zip_magic_end) + 22
                    tmp_raw = io.BytesIO(proper_zip[0:f_end])
                if zipfile.is_zipfile(tmp_raw):
                    inner = zipfile.ZipFile(tmp_raw)
                    self[key] = {i: inner.read(i) for i in inner.NameToInfo}

        for key in list(self.keys()):
            if "Xml" in key:
                self[key + "_dict"] = self._unpack_xml(self[key])
            elif isinstance(self[key], dict):
                self[key] = self._unpack_dict_data(self[key], key)

    @try_except_wrapper
    def _unpack_dict_data(self, data_entry, key):
        for sub_key, sub_value in data_entry.items():
            if "DataType" in sub_key:
                data_entry[sub_key] = sub_value.decode('utf-8').strip("\r\n")
            elif "True" in key and "Xml" not in key:
                data_entry[sub_key] = self._unpacker(sub_value)
            else:
                data_entry[sub_key] = self._unpack_xml(sub_value) if len(sub_value) > 24 else None
        return data_entry

    @staticmethod
    def _unpacker(inp):
        return [x[0] for x in struct.iter_unpack("<f", inp[47:-49])]

    @staticmethod
    @try_except_wrapper
    def _unpack_xml(inp):
        return xmltodict.parse(inp[inp.find(b"<"):].decode())

    def _xml_parse(self, chrom_name):
        chrom_key = chrom_name.replace(".Xml", "")
        self[chrom_key] = {}
        tree = ElementTree.fromstring(self[chrom_name])

        me = tree.find('EventCurves')
        if me is not None:
            for i in range(len(me)):
                e_name = me[i].find('Name').text
                if e_name == 'Fraction':
                    e_name = 'Fractions'
                e_data = [(float(e.find('EventVolume').text), e.find('EventText').text or '')
                          for e in me[i].find('Events')]
                self[chrom_key][e_name] = {'data': e_data, 'type': 'event', 'xunit': 'ml'}

        mc = tree.find('Curves')
        if mc is not None:
            for i in range(len(mc)):
                d_name, d_fname = mc[i].find('Name').text, mc[i].find('CurvePoints')[0][1].text
                d_unit = mc[i].find('AmplitudeUnit').text
                try:
                    vol, amp = self[d_fname]['CoordinateData.Volumes'], self[d_fname]['CoordinateData.Amplitudes']
                    self[chrom_key][d_name] = {'data': list(zip(vol, amp)), 'unit': d_unit or '',
                                               'type': 'signal', 'xunit': 'ml'}
                except Exception:
                    continue


def load_zip(path):
    path = Path(path)
    reader = PcUni6(str(path))
    reader.load()
    reader.load_all_xml()
    if 'Chrom.1' not in reader or not reader['Chrom.1']:
        raise ValueError("no Chrom.1 chromatogram found - is this a UNICORN 6+ result file?")
    return [_make_sample(path, path.stem, reader['Chrom.1'])]


# --------------------------------------------------------------------------
# UNICORN curve-export .csv files
# --------------------------------------------------------------------------

def _read_text(path):
    raw = Path(path).read_bytes()
    if raw[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return raw.decode('utf-16')
    if raw[:3] == b'\xef\xbb\xbf':
        return raw[3:].decode('utf-8')
    # UTF-16 without a BOM: every other byte of ASCII text is NUL.
    if raw[1:200:2].count(0) > 50:
        return raw.decode('utf-16-le')
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        return raw.decode('cp1252')


def _num(s, decimal_comma):
    s = s.strip()
    if not s:
        return None
    if decimal_comma:
        s = s.replace(',', '.')
    try:
        return float(s)
    except ValueError:
        return None


def parse_unicorn_csv(text):
    """Returns [(chrom_name, {curve_name: curve})] in file order."""
    first = text.split('\n', 1)[0]
    delim = '\t' if '\t' in first else (';' if first.count(';') > first.count(',') else ',')
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delim)]
    decimal_comma = delim != ','

    # Header = every row before the first one whose first cell is a number.
    start = next((i for i, r in enumerate(rows) if r and _num(r[0], decimal_comma) is not None), None)
    if start is None:
        raise ValueError("no numeric data rows found")
    header, data = rows[:start], rows[start:]
    ncols = max(len(r) for r in data)
    ncols += ncols % 2
    pad = lambda r: [c.strip() for c in r] + [''] * (ncols - len(r))
    units = pad(header[-1]) if len(header) >= 1 else [''] * ncols
    names = pad(header[-2]) if len(header) >= 2 else [''] * ncols
    chroms = pad(header[-3]) if len(header) >= 3 else [''] * ncols
    data = [pad(r) for r in data]

    runs = OrderedDict()
    for i in range(0, ncols, 2):
        xs = [r[i] for r in data]
        ys = [r[i + 1] for r in data]
        if not any(xs):
            continue
        chrom = chroms[i] or chroms[i + 1] or 'Chrom.1'
        name = names[i] or names[i + 1] or f"Curve {i // 2 + 1}"
        xunit, yunit = units[i], units[i + 1]
        nonempty_y = [y for y in ys if y]
        parsed = [(_num(x, decimal_comma), _num(y, decimal_comma)) for x, y in zip(xs, ys) if x and y]
        numeric = [(x, y) for x, y in parsed if x is not None and y is not None]
        is_signal = len(numeric) >= 2 and len(numeric) >= 0.9 * len(nonempty_y)
        if is_signal:
            curve = {'type': 'signal', 'data': numeric, 'unit': yunit, 'xunit': xunit}
        else:
            # Event column: x = volume, y = label text ('' for e.g. the injection mark).
            # The unit cell of an event column holds the event type (e.g. "Injection").
            ev = [(_num(x, decimal_comma), y) for x, y in zip(xs, ys) if x]
            curve = {'type': 'event', 'data': [(x, y) for x, y in ev if x is not None], 'xunit': xunit}
            if name.startswith('Fraction'):
                name = 'Fractions'
        curves = runs.setdefault(chrom, OrderedDict())
        base, k = name, 2
        while name in curves:
            name = f"{base} ({k})"
            k += 1
        curves[name] = curve
    if not runs:
        raise ValueError("no curves found")
    return list(runs.items())


def load_csv(path):
    path = Path(path)
    runs = parse_unicorn_csv(_read_text(path))
    multi = len(runs) > 1
    return [_make_sample(path, f"{path.stem} - {chrom}" if multi else path.stem, curves, run=chrom if multi else None)
            for chrom, curves in runs]


# --------------------------------------------------------------------------
# Shared helpers
# --------------------------------------------------------------------------

def _make_sample(path, name, curves, run=None):
    warnings = []
    injection = None
    inj = curves.get('Injection')
    if inj and inj['type'] == 'event' and inj['data']:
        injection = inj['data'][-1][0]
        if len(inj['data']) > 1:
            warnings.append(f"{len(inj['data'])} injection marks; the last one ({injection:g}) is used for x = 0")
    if not any(c['type'] == 'signal' for c in curves.values()):
        raise ValueError("file contains no signal curves")
    return {'path': str(path), 'run': run, 'name': name, 'curves': dict(curves),
            'injection': injection, 'warnings': warnings, 'use': True}


def load_sample(path):
    ext = Path(path).suffix.lower()
    if ext == '.zip':
        return load_zip(path)
    if ext == '.csv':
        return load_csv(path)
    raise ValueError(f"unsupported file type: {path}")


def collect_files(paths):
    """Expand files and folders (non-recursive) into a sorted list of .zip/.csv files."""
    out = []
    for p in map(Path, paths):
        if p.is_dir():
            out.extend(sorted(q for q in p.iterdir() if q.suffix.lower() in SUPPORTED))
        elif p.suffix.lower() in SUPPORTED:
            out.append(p)
    return out


_UV_ABS = re.compile(r'^UV\s*\d*_\d+')  # UV 1_280, not 'UV cell path length'


def _curve_sort_key(name):
    m = _UV_ABS.match(name)
    return (0 if m and not name.endswith('_0') else 1, name.lower())


def signal_names(samples):
    names = {n for s in samples for n, c in s['curves'].items() if c['type'] == 'signal'}
    return sorted(names, key=_curve_sort_key)


def all_plot_names(samples):
    """Signals plus the event curves worth plotting (fractions, injection...)."""
    names = {n for s in samples for n, c in s['curves'].items()
             if c['type'] == 'signal' or n not in HIDDEN_EVENTS}
    return sorted(names, key=_curve_sort_key)


_UV_WL = re.compile(r'_(\d{3})\b')


def resolve_curve(sample, wanted):
    """The sample's curve called `wanted`, or the closest stand-in: the same UV
    wavelength under another detector number (UV 1_280 <-> UV 2_280); a
    wavelength-less 'UV...' name takes the first UV curve. Never swaps 280/220.
    Returns (name, curve) or (None, None)."""
    curves = sample['curves']
    if wanted in curves and curves[wanted]['type'] == 'signal':
        return wanted, curves[wanted]
    m = _UV_WL.search(wanted or '')
    uv = [(n, c) for n, c in curves.items() if c['type'] == 'signal' and n.startswith('UV')]
    if m:  # never substitute a different wavelength
        for n, c in uv:
            if n.endswith('_' + m.group(1)):
                return n, c
        return None, None
    if (wanted or '').startswith('UV') and uv:
        return uv[0]
    return None, None
