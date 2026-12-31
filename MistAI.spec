# -*- mode: python ; coding: utf-8 -*-
import os
import site
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_data_files

block_cipher = None
SPEC_DIR = os.path.dirname(os.path.abspath(SPEC))

# ==========================================
# TESSERACT BUNDLING
# ==========================================
TESSERACT_SOURCE = os.path.join(SPEC_DIR, 'MistAI_OCREngine', 'Tesseract-OCR')

if not os.path.exists(TESSERACT_SOURCE):
    raise FileNotFoundError(f"Tesseract folder not found at: {TESSERACT_SOURCE}")

tesseract_files = []
for root, dirs, files in os.walk(TESSERACT_SOURCE):
    for file in files:
        source_path = os.path.join(root, file)
        rel_path = os.path.relpath(source_path, TESSERACT_SOURCE)
        dest_path = os.path.join('Tesseract-OCR', rel_path)
        dest_folder = os.path.dirname(dest_path)
        tesseract_files.append((source_path, dest_folder))

# ==========================================
# ON-PC SPEECH MODEL (core/stt.py)
# ==========================================
# faster-whisper base.en: not in git (model.bin is over GitHub's file limit);
# CI downloads it into this folder before building.
STT_MODEL = os.path.join('MistAI_STTModel', 'faster-whisper-base.en')
STT_SOURCE = os.path.join(SPEC_DIR, STT_MODEL)
stt_files = []
for name in ('config.json', 'model.bin', 'tokenizer.json', 'vocabulary.txt'):
    path = os.path.join(STT_SOURCE, name)
    if not os.path.isfile(path):
        raise FileNotFoundError(f"Speech model file not found: {path}")
    stt_files.append((path, STT_MODEL))
# "Hey Mist" (core/hey_mist.py): exactly these files, no ready-made wake words.
for name in ('hey_mist.onnx', 'melspectrogram.onnx', 'embedding_model.onnx', 'silero_vad.onnx',
             'NOTICE.txt'):
    path = os.path.join(SPEC_DIR, 'MistAI_WakeModel', name)
    if not os.path.isfile(path):
        raise FileNotFoundError(f"Wake word file not found: {path}")
    stt_files.append((path, 'MistAI_WakeModel'))
# The voice activity detector that ships inside faster-whisper.
stt_files += collect_data_files('faster_whisper')

# ==========================================
# SPLASH IMAGE & ICON
# ==========================================
splash_image = os.path.join(SPEC_DIR, 'splash.png')
icon_path = os.path.join(SPEC_DIR, 'mistaifaviocn', 'favicon.ico')

data_files = tesseract_files.copy()
if not os.path.isfile(icon_path):
    raise FileNotFoundError(f"Icon not found: {icon_path}")
data_files.append((icon_path, 'mistaifaviocn'))   # the window icon (core/app_window.py)
if os.path.exists(splash_image):
    data_files.append((splash_image, '.'))
    print(f"Found splash.png")

# BrowserSession uses Playwright's bundled driver and Firefox binary at
# runtime. With PLAYWRIGHT_BROWSERS_PATH=0 in CI, collect_all includes the
# package-local browser payload instead of producing an EXE that launches but
# cannot perform any browser action on a clean machine.
playwright_datas, playwright_binaries, playwright_hiddenimports = collect_all(
    "playwright"
)

# ==========================================
# PYINSTALLER ANALYSIS
# ==========================================
a = Analysis(
    ['assistant.py'],
    pathex=[],
    binaries=playwright_binaries,
    datas=data_files + playwright_datas + stt_files,
    hiddenimports=[
        'webview',
        'pyautogui',
        'requests',
        'speech_recognition',
        'pyttsx3',
        'pyttsx3.drivers',
        'pyttsx3.drivers.sapi5',   # loaded by name at runtime (the Windows voice)
        'pyaudio',
        '_portaudio',
        'audioop',          # stdlib before 3.13, the audioop-lts package from 3.13
        'psutil',
        'pytesseract',
        'PIL',
        'PIL.Image',
        'PIL.ImageTk',
        'cv2',
        'numpy',
        'win32gui',
        'win32con',
        'win32com',
        'win32com.client',
        'pythoncom',
        'pywintypes',
        'tkinter',
        'tkinter.font',
        'queue',
        'threading',
        'datetime',
        'json',
        'difflib',
        'pycaw.pycaw',
        'comtypes',
        'comtypes.client',
        'browser_cookie3',
        'faster_whisper',
        'ctranslate2',
        'tokenizers',
        'onnxruntime',
        'winsound',
    ] + playwright_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'matplotlib',
        'pandas',
        'scipy',
        'sklearn',
        'tensorflow',
        'torch',
        'keras',
        # PyAV (x264/x265 libraries) only decodes audio files; core/stt.py
        # stands in for it, so it is never bundled.
        'av',
        'hf_xet',   # model downloads only; the model ships with the app
        'core.phone_link',   # private, optional: never in a build
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

# Playwright's install bookkeeping (.local-browsers/.links) holds the build PC's
# full path, user name included; the app never reads it. Dropped here because
# Playwright's own PyInstaller hook collects it too.
a.datas = [d for d in a.datas if '.links' not in Path(d[0]).parts]

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='MistAI',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon_path,
)
