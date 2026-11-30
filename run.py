# -*- coding: utf-8 -*-
"""启动入口：python run.py

依赖：Python 3.9+，仅标准库（Excel 导入需要 openpyxl，缺了会自动提示改用 CSV）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.server import main  # noqa: E402

if __name__ == "__main__":
    main()
