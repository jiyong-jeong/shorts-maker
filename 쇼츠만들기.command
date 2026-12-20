#!/bin/bash
# 더블클릭하면 쇼츠 만들기 대시보드가 브라우저에서 열림
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
python3 app.py
