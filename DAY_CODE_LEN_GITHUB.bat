@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================================
echo   DAY MA NGUON LEN GITHUB REPO: ndkhanh6886-blip/abt-rd-capstone-de0
echo ============================================================================
echo [Kiem tra an toan] Dam bao file .env KHONG nam trong danh sach day len Git...
git status --short
echo.
echo Dang day nhanh main len https://github.com/ndkhanh6886-blip/abt-rd-capstone-de0.git ...
echo (Neu cua so dang nhap GitHub hien ra, ban hay bam Sign in with your browser)
git push -u origin main
echo.
if %ERRORLEVEL% EQU 0 (
    echo [THANH CONG] Da day toan bo ma nguon, Bao cao PDF va bo Eval 40 ca len GitHub!
    echo Link nop source cua ban la: https://github.com/ndkhanh6886-blip/abt-rd-capstone-de0
) else (
    echo [THONG BAO] Neu chua dang nhap Git tren may, hay dang nhap theo cua so vua hien hoac chay lai file nay.
)
pause
