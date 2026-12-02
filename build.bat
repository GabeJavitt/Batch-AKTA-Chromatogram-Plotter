@echo off
REM Builds dist\AKTA_Plotter.exe (single file, no console window, custom icon)
python -m PyInstaller --noconfirm --onefile --windowed --name AKTA_Plotter --icon icon.ico --add-data "icon.ico;." --hidden-import=matplotlib.backends.backend_agg --hidden-import=matplotlib.backends.backend_pdf --hidden-import=matplotlib.backends.backend_svg akta_plotter_gui.py
