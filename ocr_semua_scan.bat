@echo off
chcp 65001 >nul
title OCR Seluruh PDF Scan Bea dan Cukai (Resumable)
cd /d "%~dp0"
echo ============================================================
echo   OCR Lokal (RapidOCR) - Seluruh PDF Scan Bea dan Cukai
echo   Aman dihentikan kapan saja (otomatis lanjut saat dibuka lagi)
echo ============================================================
echo.
echo [Tahap 1/2] Memproses PDF scan tahun 2018 - 2026...
".venv\Scripts\python.exe" -m jdih_rag.ocr_bc --tahun-mulai 2018
echo.
echo [Tahap 2/2] Memproses PDF scan sebelum tahun 2018...
".venv\Scripts\python.exe" -m jdih_rag.ocr_bc --tahun-sampai 2017
echo.
echo ============================================================
echo   SELESAI! Cek laporan akurasi di data\ocr_audit_report.json
echo ============================================================
pause
