"""
VL视觉模型图像处理工具
通用版：支持任意图片分析，基于通义千问多模态模型
"""

import os
from typing import List, Optional, Dict, Any
import asyncio
from dotenv import load_dotenv

load_dotenv()
DASHSCOPE_API_KEY = os.getenv("DASHSCOPE_API_KEY")

import dashscope
from dashscope import MultiModalConversation

# 配置 DashScope API Key
dashscope.api_key = DASHSCOPE_API_KEY
if not dashscope.api_key:
    raise ValueError("环境变量中未配置 DASHSCOPE_API_KEY")

# 默认模型
DEFAULT_MODEL = "qwen-vl-plus"


# ====================== 1. 核心分析函数 ======================

def analyze_images(
    image_urls: List[str],
    prompt: str,
    model: str = DEFAULT_MODEL,
    history_context: Optional[str] = None,
    timeout: int = 300,
) -> Dict[str, Any]:
    """
    调用通义千问多模态模型分析图片

    Args:
        image_urls: 图片URL列表（支持http/https路径或base64 data URL）
        prompt: 分析指令
        model: 模型名称，默认 qwen-vl-plus
        history_context: 历史上下文，用于多轮对话
        timeout: 超时时间（秒）

    Returns:
        {
            "success": bool,
            "message": str,
            "data": Any,
            "error": str | None
        }
    """
    try:
        # 拼接历史上下文
        if history_context and history_context.strip():
            full_prompt = f"历史上下文：{history_context}\n当前分析指令：{prompt}"
        else:
            full_prompt = prompt

        # 组装多模态内容
        content_list = [{"image": url for url in image_urls}]
        content_list.append({"text": full_prompt})

        messages = [{"role": "user", "content": content_list}]

        # 调用模型
        response = MultiModalConversation.call(
            model=model,
            messages=messages,
            timeout=timeout,
        )

        # 解析响应
        if response.status_code == 200:
            result = response.output.choices[0].message.content
            return {
                "success": True,
                "message": "图片分析完成",
                "model": model,
                "image_count": len(image_urls),
                "data": result,
                "error": None,
            }
        else:
            return {
                "success": False,
                "message": f"模型调用失败",
                "model": model,
                "data": None,
                "error": response.message or f"HTTP {response.status_code}",
            }

    except Exception as e:
        return {
            "success": False,
            "message": "图片分析异常",
            "model": model,
            "data": None,
            "error": str(e),
        }


# ====================== 2. 退休预审材料专用分析函数 ======================

def analyze_retirement_material(
    image_urls: List[str],
    prompt: str,
    history_context: Optional[str] = None,
) -> Dict[str, Any]:
    """
    退休预审材料专用分析（封装版）

    Args:
        image_urls: 材料图片URL列表
        prompt: 分析指令
        history_context: 历史审核上下文

    Returns:
        同上
    """
    return analyze_images(
        image_urls=image_urls,
        prompt=prompt,
        model=DEFAULT_MODEL,
        history_context=history_context,
    )



# ====================== 3. 批量材料分析（asyncio 异步并发） ======================
async def async_batch_analyze_materials(
    materials: List[Dict[str, Any]],
    scene: Optional[str] = None,
    model: str = DEFAULT_MODEL,
) -> Dict[str, Any]:
    """异步批量分析：asyncio 并发执行所有材料分析"""
    tasks = []
    
    for idx, mat in enumerate(materials):
        material_name = mat.get("material_name", f"材料{idx+1}")
        image_urls = mat.get("image_urls", [])
        prompt = mat.get("prompt", "识别图片内容并分析")
        rules = mat.get("verification_rules")

        full_prompt = f"鉴别规则：{rules}\n{prompt}" if rules else prompt
        
        # 核心：用 asyncio.to_thread 包装同步函数，实现异步非阻塞
        task = asyncio.to_thread(
            analyze_images,
            image_urls=image_urls,
            prompt=full_prompt,
            model=model
        )
        tasks.append((idx, material_name, task))

    # 并发执行所有任务
    results = []
    for idx, material_name, task in tasks:
        try:
            analyze_result = await task
        except Exception as e:
            analyze_result = {"success": False, "message": "异步执行异常", "error": str(e)}
        
        results.append({
            "material_name": material_name,
            "analyze_result": analyze_result,
            "index": idx
        })

    # 保持原始顺序
    results.sort(key=lambda x: x["index"])
    for res in results:
        res.pop("index")

    return {
        "success": all(r["analyze_result"]["success"] for r in results),
        "scene": scene or "通用场景",
        "total_count": len(results),
        "results": results,
    }


# ====================== 4. 双路径鉴别（asyncio 异步并发） ======================
async def async_dual_path_verification(
    image_urls: List[str],
    material_name: str,
    verification_rules: Optional[str] = None,
    base_prompt: Optional[str] = None,
) -> Dict[str, Any]:
    """异步双路径鉴别：asyncio 并发执行规则路径+盲审路径"""
    default_prompt = base_prompt or f"请分析这张{material_name}图片，判断真伪并指出任何可疑之处"

    # 构造双路径指令
    prompt_a = f"鉴别规则：{verification_rules}\n{default_prompt}" if verification_rules else default_prompt
    prompt_b = f"请仅凭图片内容，独立分析这张{material_name}，不要受任何预设规则影响，自行判断真伪。"

    # 核心：asyncio.gather 并发执行两个任务
    result_a, result_b = await asyncio.gather(
        asyncio.to_thread(analyze_images, image_urls=image_urls, prompt=prompt_a),
        asyncio.to_thread(analyze_images, image_urls=image_urls, prompt=prompt_b),
    )

    # 结果对比
    consistent = result_a["success"] and result_b["success"]
    doubts = ["两条路径结果不一致，需人工复核"] if not consistent else []

    return {
        "path_a_with_rules": {
            "rules_used": verification_rules,
            "prompt": prompt_a,
            "result": result_a,
        },
        "path_b_without_rules": {
            "prompt": prompt_b,
            "result": result_b,
        },
        "comparison": {
            "consistent": consistent,
            "doubts": doubts,
        },
    }

# ====================== 6. 便捷入口函数 ======================

def vl(image_urls: List[str], prompt: str, **kwargs) -> Dict[str, Any]:
    """
    便捷调用函数 vl(image_urls, prompt, ...)
    等同于调用 analyze_images()
    """
    return analyze_images(image_urls=image_urls, prompt=prompt, **kwargs)


if __name__ == "__main__":
    # 快速测试
    print("VL 图像处理工具已加载")
    print(f"模型: {DEFAULT_MODEL}")
    print("函数列表: analyze_images, analyze_retirement_material, batch_analyze_materials, dual_path_verification, vl")
