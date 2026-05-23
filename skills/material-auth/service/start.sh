#!/bin/bash
# 启动材料鉴别 FastAPI 服务
cd "$(dirname "$0")/.." || exit 1
export PYTHONPATH="$(pwd)"
python service/api.py
