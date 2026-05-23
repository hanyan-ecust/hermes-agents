import os
import json
import uuid
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from typing import List, Optional
import httpx
load_dotenv()
GOVERNMENT_AGENT_KEY = os.getenv("GOVERNMENT_AGENT_KEY")
GOVERNMENT_AGENT_URL = os.getenv("GOVERNMENT_AGENT_URL")
GOVERNMENT_AGENT_MODEL = os.getenv("GOVERNMENT_AGENT_MODEL")
HERMES_RUNS_URL = os.getenv("HERMES_URL")
HERMES_RUNS_KEY = GOVERNMENT_AGENT_KEY


def build_headers(api_key: Optional[str] = None, content_type: str = "application/json") -> dict:
    headers = {"Content-Type": content_type}
    token = api_key or HERMES_RUNS_KEY
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


async def _send_hermes_request(
    method: str,
    url: str,
    json_payload: Optional[dict] = None,
    api_key: Optional[str] = None,
    timeout_seconds: float = 30.0,
) -> httpx.Response:
    async with httpx.AsyncClient() as client:
        return await client.request(
            method,
            url,
            headers=build_headers(api_key),
            json=json_payload,
            timeout=timeout_seconds,
        )


# 1. 初始化 FastAPI 应用
app = FastAPI(
    title="hermes agent 接口服务",
    version="2.1.0",
    description="封装hermes-agent，单次请求批量多材料真伪鉴别"
)

# --------------------------
# 配置 CORS 中间件
# --------------------------
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # 允许所有来源（生产环境应指定具体域名）
    allow_credentials=True,
    allow_methods=["*"],  # 允许所有 HTTP 方法（包括 OPTIONS）
    allow_headers=["*"],  # 允许所有请求头
)


# --------------------------
# 请求参数模型
# --------------------------
class MaterialItem(BaseModel):
    """单个材料参数（支持前端 React 应用的数据格式）"""
    material_id: str = Field(..., description="材料ID，必填")
    material_name: str = Field(..., description="材料名称，必填")
    material_type: Optional[str] = Field("", description="材料类型，可选")
    images: List[str] = Field(..., description="图片列表（base64或路径），必填")
    verification_rules: Optional[str] = Field("", description="鉴别规则，可选")

class BatchMaterialIdentifyRequest(BaseModel):
    """批量鉴别请求体"""
    materials: List[MaterialItem] = Field(..., description="待鉴别材料列表")
    scene: Optional[str] = Field("", description="应用场景，可选")

class AsyncIdentifyRequest(BaseModel):
    """异步鉴别请求体"""
    materials: List[MaterialItem] = Field(..., description="待鉴别材料列表")
    scene: Optional[str] = Field("", description="应用场景，可选")
    session_id: Optional[str] = Field("", description="会话ID，可选")

# --------------------------
# 重构：批量组装多材料鉴别提示词
# --------------------------
def build_batch_identify_prompt(material_list: List[MaterialItem], scene: str = "") -> str:
    """一次性拼接所有材料信息，生成批量鉴别提示词"""
    prompt_lines = ["请使用材料鉴别skill，一次性完成以下全部材料的真伪鉴别任务。"]
    
    if scene.strip():
        prompt_lines.append(f"\n应用场景：{scene}")
    
    prompt_lines.append("\n===== 待鉴别材料清单 =====")

    for idx, mat in enumerate(material_list, 1):
        prompt_lines.append(f"\n【材料{idx}】")
        prompt_lines.append(f"材料ID：{mat.material_id}")
        prompt_lines.append(f"材料名称：{mat.material_name}")
        
        if mat.material_type and mat.material_type.strip():
            prompt_lines.append(f"材料类型：{mat.material_type}")
        
        # 处理图片列表
        if mat.images:
            prompt_lines.append(f"图片数量：{len(mat.images)}")
            # 如果是 base64，显示 base64 标记；如果是路径，显示路径
            for img_idx, img in enumerate(mat.images, 1):
                if img.startswith("data:"):
                    prompt_lines.append(f"  图片{img_idx}：[BASE64编码图片数据]")
                else:
                    prompt_lines.append(f"  图片{img_idx}：{img}")
        
        if mat.verification_rules and mat.verification_rules.strip():
            prompt_lines.append(f"鉴别规则：{mat.verification_rules}")

    prompt_lines.append("\n请针对每一份材料独立分析判定，按材料ID对应输出完整鉴别结果。")
    return "\n".join(prompt_lines).strip()

# --------------------------
# 单次调用模型，支持多材料批量鉴别
# --------------------------
def _call_agent(batch_prompt: str) -> str:
    payload = {
        "model": GOVERNMENT_AGENT_MODEL,
        "messages": [{"role": "user", "content": batch_prompt}],
        "stream": False,
        "temperature": 0.1,
    }

    try:
        resp = httpx.post(
            url=GOVERNMENT_AGENT_URL,
            headers=build_headers(GOVERNMENT_AGENT_KEY),
            json=payload,
            timeout=120,
        )
        if resp.status_code != 200:
            raise Exception(f"模型接口异常 状态码:{resp.status_code} 详情:{resp.text}")

        res_json = resp.json()
        return res_json["choices"][-1]["message"]["content"].strip()

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"批量鉴别调用失败：{str(e)}")

# --------------------------
# 批量鉴别对外接口
# --------------------------
@app.post("/identify-material", summary="多材料批量真伪鉴别")
async def identify_material(request: BatchMaterialIdentifyRequest):
    response = ""
    try:
        # 1. 批量组装统一提示词
        total_prompt = build_batch_identify_prompt(request.materials, request.scene)
        # 2. 单次调用模型完成全部材料鉴别
        response = _call_agent(total_prompt)
        print(response)
        # 3. 解析Agent返回的JSON
        result = json.loads(response)
        
        # 4. 判断Agent业务状态码
        if result.get("state") != 200:
            return {
                "code": 500,
                "message": "agent_error",
                "data": result.get("data", {})
            }
        
        # 5. 成功返回
        return {
            "code": 200,
            "message": "success",
            "data": result.get("data", {})
        }

    # 捕获JSON解析异常
    except json.JSONDecodeError as e:
        return {
            "code": 500,
            "message": f"json_parse_error: {str(e)}",
            "data": response
        }
    # 捕获Agent调用/网络/超时等异常
    except Exception as e:
        return {
            "code": 500,
            "message": f"internal_error: {str(e)}",
            "data": {}
        }


# --------------------------
# 异步鉴别接口（基于runs SSE）
# --------------------------
class AsyncIdentifyRequest(BaseModel):
    """异步鉴别请求体"""
    materials: List[MaterialItem] = Field(..., description="待鉴别材料列表")
    session_id: Optional[str] = Field("", description="会话ID，可选")


async def _start_hermes_run(input_text: str, session_id: str) -> str:
    """调用 Hermes runs API，返回 run_id。"""
    payload = {
        "input": input_text,
        "session_id": session_id,
    }

    resp = await _send_hermes_request(
        "POST",
        f"{HERMES_RUNS_URL}/v1/runs",
        json_payload=payload,
        timeout_seconds=30.0,
    )

    if resp.status_code not in (200, 202):
        raise HTTPException(status_code=resp.status_code, detail=f"Runs API error: {resp.text}")

    return resp.json()["run_id"]


async def build_hermes_run_started_response(run_id: str, event_url_template: str = "/async-events/{run_id}") -> dict:
    """构建 Hermes run 启动后的标准返回结构。"""
    return {
        "code": 200,
        "message": "started",
        "data": {
            "run_id": run_id,
            "event_url": event_url_template.format(run_id=run_id),
        },
    }


async def _stop_hermes_run(run_id: str, base_url: Optional[str] = None, api_key: Optional[str] = None) -> dict:
    """调用 Hermes stop API，立即请求停止指定 run。"""
    resp = await _send_hermes_request(
        "POST",
        f"{base_url or HERMES_RUNS_URL}/v1/runs/{run_id}/stop",
        api_key=api_key,
        timeout_seconds=30.0,
    )

    if resp.status_code not in (200, 202):
        raise HTTPException(status_code=resp.status_code, detail=f"Hermes stop API error: {resp.text}")

    return resp.json()


def create_async_events_stream_response(run_id: str, base_url: Optional[str] = None, api_key: Optional[str] = None, timeout_seconds: float = 3600.0) -> StreamingResponse:
    """返回 Hermes run 事件的通用 SSE StreamingResponse。"""
    base_url = base_url or HERMES_RUNS_URL
    headers = build_headers(api_key, content_type="text/event-stream")

    async def event_generator():
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds)) as client:
                async with client.stream(
                    "GET",
                    f"{base_url}/v1/runs/{run_id}/events",
                    headers=headers,
                ) as resp:
                    if resp.status_code == 401:
                        yield "data: {\"event\": \"error\", \"data\": {\"error\": \"Unauthorized\"}}\n\n"
                        return
                    if resp.status_code == 404:
                        yield f"data: {{\"event\": \"error\", \"data\": {{\"error\": \"Run {run_id} not found\"}}}}\n\n"
                        return
                    if resp.status_code not in (200, 202):
                        yield f"data: {{\"event\": \"error\", \"data\": {{\"error\": \"HTTP {resp.status_code}\"}}}}\n\n"
                        return

                    async for line in resp.aiter_lines():
                        if line.startswith("data:"):
                            data = line[5:].strip()
                            if data:
                                yield f"data: {data}\n\n"
                        elif line.strip():
                            yield f"data: {line.strip()}\n\n"
        except httpx.TimeoutException:
            yield "data: {\"event\": \"error\", \"data\": {\"error\": \"SSE stream timeout\"}}\n\n"
        except Exception as e:
            yield f"data: {{\"event\": \"error\", \"data\": {{\"error\": \"{str(e)}\"}}}}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        }
    )


@app.post("/async-skills/identify-material", summary="多材料批量真伪鉴别（异步SSE流）")
async def identify_material_async(request: AsyncIdentifyRequest):
    """
    基于 Hermes runs SSE API 的异步鉴别接口。
    立即返回 run_id，客户端通过 /async-events/{run_id} 订阅事件流。
    """
    if not request.materials:
        raise HTTPException(status_code=400, detail="materials 不能为空")

    # 1. 构建提示词
    total_prompt = build_batch_identify_prompt(request.materials)

    # 2. 调用 runs API 启动异步任务
    run_id = await _start_hermes_run(
        input_text=total_prompt,
        session_id=request.session_id or str(uuid.uuid4()),
    )

    return {
        "code": 200,
        "message": "started",
        "data": {
            "run_id": run_id,
            "event_url": f"/async-events/{run_id}",
        }
    }

@app.get("/async-events/{run_id}", summary="订阅异步SSE事件")
async def get_async_events(run_id: str):
    """
    订阅指定 run_id 的 SSE 事件流。
    返回与 /v1/runs/{run_id}/events 相同的事件格式。
    """
    return create_async_events_stream_response(run_id)


async def _get_hermes_run_state(run_id: str, base_url: Optional[str] = None, api_key: Optional[str] = None) -> dict:
    """调用 Hermes run 状态查询 API，返回当前 run 信息。"""
    resp = await _send_hermes_request(
        "GET",
        f"{base_url or HERMES_RUNS_URL}/v1/runs/{run_id}",
        api_key=api_key,
        timeout_seconds=30.0,
    )

    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail=f"Hermes run state API error: {resp.text}")

    return resp.json()


@app.get("/get_state/{run_id}", summary="查询异步运行状态")
async def get_run_state(run_id: str):
    """
    查询指定 run_id 的 Hermes 运行状态。
    返回类似 Hermes /v1/runs/{run_id} 的运行详情。
    """
    return await _get_hermes_run_state(run_id)


@app.post("/stop/{run_id}", summary="停止异步SSE任务")
async def stop_run(run_id: str):
    """
    中断指定 run_id 的 Hermes 运行。
    返回 Hermes stop endpoint 的结果，通常为 {"status": "stopping"}。
    """
    return await _stop_hermes_run(run_id)


# --------------------------
# 启动服务
# --------------------------
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8901)