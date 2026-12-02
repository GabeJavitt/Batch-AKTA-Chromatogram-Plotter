# ÄKTA Chromatogram Batch Plotter

A standalone Python script to automatically batch process ÄKTA UNICORN result `.zip` files and generate high-quality chromatogram plots. This tool is designed for modern *UNICORN 6+* result files and has no external dependency on the `PyCORN` library.

![Example Chromatogram Plot](sample.png)

---

## Description

This script provides a simple command-line interface to automate the tedious task of exporting chromatograms. Point it at a folder of your ÄKTA `.zip` files, and it will generate a `.png` plot for each one, saving you time and ensuring consistent output for reports and analysis.

The core parsing logic for the UNICORN 6 format is integrated directly into the script, so you don't need to install or troubleshoot the `PyCORN` library.

---

## Features

- **Batch Processing**: Process an entire folder of `.zip` files with a single command.
- **Standalone**: No `PyCORN` dependency. The necessary code is built-in.
- **Highly Customizable Plots**:
  - Choose exactly which data curves to display (e.g., UV, conductivity, pH).
  - Manually set X and Y-axis limits for standardized, comparable graphs.
- **Smart Defaults**: If no curves are specified, the script automatically plots the most common traces (UV, Conductivity, and Gradient).
- **Multi-Axis Support**: Automatically creates up to three Y-axes to keep plots with different scales readable.
- **High-Quality Output**: Saves plots as 300 DPI `.png` files suitable for presentations and publications.

---

## Requirements

- Python 3.x
- `matplotlib`
- `xmltodict`

---

## Setup

1.  **Clone or Download**: Get the `batch_chromatogram_plotter.py` script from this repository.
2.  **Install Dependencies**: Open your terminal or command prompt and install the required Python libraries using pip.
    ```bash
    pip install matplotlib xmltodict
    ```

---

## Usage

Run the script from your terminal. You must provide an input directory (where your `.zip` files are) and an output directory (where the plots will be saved).


### Basic Syntax

```bash
python BatchChromatogramPlotter.py <path/to/input_folder> <path/to/output_folder> [options]

```

# ÄKTA Smart Plotter Pro

A GUI for plotting ÄKTA chromatograms straight from UNICORN™ result `.zip` files or UNICORN curve-export `.csv` files: one figure per run, or several runs combined in an overlay or stacked panels, with a live preview.
![Example GUI](sample2.png)
---

## Inputs

* **UNICORN 6+ result `.zip` files**: parsed directly (nested ZIPs, binary curve data). You don't need a UNICORN licence or a manual export.
* **UNICORN curve-export `.csv` files**: UTF-16 or UTF-8; tab, comma or semicolon separated. The 3-row header is chromatogram / curve name / unit, followed by x,y column pairs per curve. Event columns (Injection, Fractions) are read as marks. A CSV that holds several chromatograms loads as one run per chromatogram.

Add files or folders with the buttons, or drag them onto the window.

## Layouts

| Layout | What it draws | Export |
|---|---|---|
| **Overlay** | One curve (e.g. `UV 1_280`) from every checked run on one axis. *Autoscale*: each run scaled to 0–100 % of its visible range (compares shape). *Shared*: raw mAU (compares amounts). Optional peak markers. | one figure |
| **Stacked panels** | The same curve, one panel per run, shared x-axis, run name in the panel. Peak volumes labelled; Fractions / Injection marks drawn if they are ticked in the curve list. *Autoscale* or *shared* y-range. | one figure |
| **Individual** | The original plot: a primary curve plus secondary curves on their own y-axes (or all normalized to %), with fraction / injection marks. The preview shows the selected run. | one file per checked run |

## Options

* **Runs table**: check/uncheck runs, rename them (display name only) and reorder them.
* **x = 0 at injection**: shifts each run so its injection mark sits at 0 mL, which lines up runs with different equilibration or loading volumes.
* **Curve stand-ins**: if a run has no curve with the chosen name, the same wavelength under another detector number is used (`UV 1_280` ↔ `UV 2_280`) and a warning is shown. 280 and 220 nm are never swapped.
* **Peak labels / markers**: detected with `scipy.signal.find_peaks`. Only peaks at least *min. height* % of the visible signal range are kept.
* Manual X/Y limits, figure title, label font size.
* **Export**: PNG, PDF, SVG, TIFF or JPG at 72–1200 DPI.

## Requirements

Python 3.8+, `PyQt5`, `matplotlib`, `numpy`, `scipy`, `xmltodict`

```bash
pip install -r requirements.txt
python akta_plotter_gui.py
```

## Code layout

* `unicorn.py`: loaders (`.zip` parser, `.csv` parser), curve lookup
* `plotting.py`: Individual / Overlay / Stacked drawing into a matplotlib Figure
* `akta_plotter_gui.py`: the GUI
* `BatchChromatogramPlotter.py`: the original command-line batch script (zip only)

### Compiling to a standalone executable (.exe)

```bash
build.bat        # -> dist\AKTA_Plotter.exe
```

---

## License

This project is open-source and available under the [MIT License](LICENSE).

---

## Acknowledgments

* Binary unpacking logic inspired by the `pycorn` project.
* Built using the Matplotlib and PyQt5 frameworks.
