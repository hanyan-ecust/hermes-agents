"""
材料鉴别 VL 模型接口服务
暴露 analyze_images / dual_path_verification / batch_analyze_materials 三个接口
运行方式：python service/api.py
"""

import asyncio
import base64
import sys
import os

# Add parent dir to path so 'tools' package resolves
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any

from tools.vl_analyzer import analyze_images, async_dual_path_verification, async_batch_analyze_materials

app = FastAPI(title="材料鉴别VL模型接口", version="1.0")


# ====================== 请求/响应模型 ======================

class AnalyzeImagesRequest(BaseModel):
    image_urls: List[str] = Field(description="图片URL或base64 data URL列表")
    prompt: str = Field(description="分析指令")
    model: Optional[str] = Field(default="qwen-vl-plus", description="模型名称")
    history_context: Optional[str] = Field(default=None, description="历史上下文")
    timeout: Optional[int] = Field(default=300, description="超时时间（秒）")


class DualPathRequest(BaseModel):
    image_urls: List[str] = Field(description="图片URL或base64 data URL列表")
    material_name: str = Field(description="材料名称")
    verification_rules: Optional[str] = Field(default=None, description="鉴别规则")
    base_prompt: Optional[str] = Field(default=None, description="基础分析指令")


class MaterialItem(BaseModel):
    image_urls: List[str]
    material_name: str
    prompt: Optional[str] = "识别图片内容并分析"
    verification_rules: Optional[str] = None


class BatchAnalyzeRequest(BaseModel):
    materials: List[MaterialItem] = Field(description="材料列表")
    scene: Optional[str] = Field(default=None, description="场景描述")


# ====================== 通用响应封装 ======================

def success_response(data: Any, message: str = "成功"):
    return JSONResponse(content={
        "success": True,
        "message": message,
        "data": data,
    })


def error_response(message: str, error: str = ""):
    return JSONResponse(
        status_code=400,
        content={
            "success": False,
            "message": message,
            "error": error,
        }
    )


def _ensure_data_url(path_or_url: str) -> str:
    """如果传入的是本地路径则自动转为 data URL，否则原样返回"""
    if path_or_url.startswith("data:") or path_or_url.startswith("http"):
        return path_or_url
    if not os.path.exists(path_or_url):
        raise FileNotFoundError(f"文件不存在: {path_or_url}")
    with open(path_or_url, "rb") as f:
        data = f.read()
    b64 = base64.b64encode(data).decode("utf-8")
    mime = "image/jpeg" if path_or_url.lower().endswith((".jpg", ".jpeg")) else "image/png"
    return f"data:{mime};base64,{b64}"


def _convert_images(paths_or_urls: List[str]) -> List[str]:
    """批量转换，自动识别本地路径和 URL"""
    return [_ensure_data_url(p) for p in paths_or_urls]


# ====================== 接口路由 ======================

@app.get("/")
def root():
    return {"message": "材料鉴别VL模型接口服务", "version": "1.0", "endpoints": ["/analyze_images", "/dual_path_verification", "/batch_analyze_materials", "/health"]}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/analyze_images")
def api_analyze_images(req: AnalyzeImagesRequest):
    """通用图片分析接口"""
    try:
        image_urls = _convert_images(req.image_urls)
        result = analyze_images(
            image_urls=image_urls,
            prompt=req.prompt,
            model=req.model or "qwen-vl-plus",
            history_context=req.history_context,
            timeout=req.timeout or 300,
        )
        if not result.get("success"):
            return error_response("图片分析失败", result.get("error", ""))
        return success_response(result, "图片分析完成")
    except FileNotFoundError as e:
        return error_response("文件不存在", str(e))
    except Exception as e:
        return error_response("接口异常", str(e))


@app.post("/dual_path_verification")
def api_dual_path_verification(req: DualPathRequest):
    """双路径鉴别接口（有规则 vs 盲审）"""
    try:
        image_urls = _convert_images(req.image_urls)
        result = asyncio.run(async_dual_path_verification(
            image_urls=image_urls,
            material_name=req.material_name,
            verification_rules=req.verification_rules,
            base_prompt=req.base_prompt,
        ))
        return success_response(result, "双路径鉴别完成")
    except FileNotFoundError as e:
        return error_response("文件不存在", str(e))
    except Exception as e:
        return error_response("接口异常", str(e))


@app.post("/batch_analyze_materials")
def api_batch_analyze_materials(req: BatchAnalyzeRequest):
    """批量材料分析接口"""
    try:
        materials = [m.model_dump() for m in req.materials]
        for m in materials:
            m["image_urls"] = _convert_images(m["image_urls"])
        result = asyncio.run(async_batch_analyze_materials(
            materials=materials,
            scene=req.scene,
        ))
        return success_response(result, "批量分析完成")
    except FileNotFoundError as e:
        return error_response("文件不存在", str(e))
    except Exception as e:
        return error_response("接口异常", str(e))


# ====================== 启动命令 ======================

if __name__ == "__main__":
    import uvicorn
    # 默认端口 8080，可通过环境变量 PORT 覆盖
    port = int(os.getenv("PORT", "8080"))
    uvicorn.run(app, host="0.0.0.0", port=port)
