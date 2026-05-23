"""
政务材料审批系统 - Web 服务端
端口 8902，代理转发审批请求到 hermes_agent_server (8901)
"""
import os
import json
import uuid
import asyncio
from datetime import datetime
from typing import List
from pathlib import Path
from typing import Optional, List

from fastapi import FastAPI, HTTPException, Depends, Query, BackgroundTasks, Request
from fastapi.responses import StreamingResponse, JSONResponse, FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
import httpx

def _lookup_file_by_ref(ref: str) -> Optional[dict]:
    """通过 file_id、/api/files/{id} 或本地 path 查找文件记录"""
    if not ref:
        return None
    db = _load_files_db()
    if ref.startswith("/api/files/"):
        file_id = ref.split("/api/files/")[-1].split("?")[0]
        return next((f for f in db["files"] if f["file_id"] == file_id), None)
    record = next((f for f in db["files"] if f["file_id"] == ref), None)
    if record:
        return record
    record = next((f for f in db["files"] if f["path"] == ref), None)
    if record:
        return record
    try:
        ref_path = str(Path(ref).resolve())
        for item in db["files"]:
            if str(Path(item["path"]).resolve()) == ref_path:
                return item
    except Exception:
        pass
    return None

def _resolve_image_to_local_path(img_ref: str) -> str:
    """将图片引用统一解析为本地文件路径，供材料校验使用"""
    if not img_ref:
        return img_ref
    if img_ref.startswith("data:") or img_ref.startswith("http://") or img_ref.startswith("https://"):
        return img_ref
    record = _lookup_file_by_ref(img_ref)
    if record:
        return record["path"]
    path = Path(img_ref)
    if path.is_file():
        return str(path.resolve())
    return img_ref

def _resolve_image_to_preview_url(img_ref: str) -> str:
    """将图片引用解析为前端可预览的 URL"""
    if not img_ref:
        return img_ref
    if img_ref.startswith("data:") or img_ref.startswith("http://") or img_ref.startswith("https://"):
        return img_ref
    record = _lookup_file_by_ref(img_ref)
    if record:
        return record["url"]
    if img_ref.startswith("/api/files/"):
        return img_ref
    path = Path(img_ref)
    if path.is_file():
        record = _lookup_file_by_ref(str(path.resolve()))
        if record:
            return record["url"]
    return img_ref

def _normalize_materials_images(materials: List[dict]) -> List[dict]:
    """保存/提交前：将所有图片引用统一为本地文件路径"""
    normalized = []
    for material in materials:
        item = dict(material)
        if item.get("images"):
            item["images"] = [_resolve_image_to_local_path(img) for img in item["images"]]
        normalized.append(item)
    return normalized

def _enrich_materials_display(materials: List[dict]) -> List[dict]:
    """返回工单详情时补充预览 URL，images 仍保留本地路径"""
    enriched = []
    for material in materials:
        item = dict(material)
        images = item.get("images") or []
        item["image_previews"] = [_resolve_image_to_preview_url(img) for img in images]
        enriched.append(item)
    return enriched

# ==================== 配置 ====================
BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

USERS_FILE = DATA_DIR / "users.json"
ORDERS_FILE = DATA_DIR / "orders.json"
RULES_FILE = DATA_DIR / "rules.json"

HERMES_BASE_URL = "http://127.0.0.1:8901"

def _format_hermes_error(exc: Exception) -> str:
    if isinstance(exc, httpx.ConnectError):
        return (
            f"审批服务未启动或不可达（{HERMES_BASE_URL}）。"
            "请先在项目根目录运行：python3 hermes_agent_server.py"
        )
    return f"连接审批服务失败: {str(exc)}"


def _parse_hermes_output(output) -> Optional[dict]:
    if output is None:
        return None
    try:
        parsed = json.loads(output) if isinstance(output, str) else output
        if isinstance(parsed, dict) and isinstance(parsed.get("data"), dict):
            return parsed["data"]
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        if isinstance(output, str) and "material_auth_detail" in output:
            return {
                "material_auth_detail": [],
                "cross_auth_detail": [],
                "parse_error": "审批结果 JSON 不完整，请查看原始输出",
                "raw_output": output[:4000],
            }
        return None
    except Exception:
        return None


async def _fetch_hermes_run_state(run_id: str) -> Optional[dict]:
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(f"{HERMES_BASE_URL}/get_state/{run_id}")
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code == 404:
                return {"status": "not_found"}
    except Exception:
        return None
    return None


async def _stop_hermes_run(run_id: str) -> bool:
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(f"{HERMES_BASE_URL}/stop/{run_id}")
            return resp.status_code in (200, 202)
    except Exception:
        return False


async def _sync_processing_order(order: dict, orders: List[dict]) -> dict:
    """若 Hermes 任务已结束但工单仍为 processing，同步状态与结果。"""
    if order.get("status") != "processing" or not order.get("run_id"):
        return order

    state = await _fetch_hermes_run_state(order["run_id"])
    if not state:
        return order

    hermes_status = state.get("status")
    changed = False
    if hermes_status == "completed":
        result = _parse_hermes_output(state.get("output"))
        order["status"] = "completed"
        order["result"] = result or {
            "material_auth_detail": [],
            "cross_auth_detail": [],
            "parse_error": "审批已完成，但未能解析结构化结果",
            "raw_output": (state.get("output") or "")[:4000],
        }
        changed = True
    elif hermes_status == "not_found":
        order["status"] = "rejected"
        order["result"] = {
            "error": "审批任务已失效（Hermes run 不存在），请重新提交审批"
        }
        order["run_id"] = None
        changed = True
    elif hermes_status in ("failed", "error", "cancelled", "stopped"):
        order["status"] = "rejected"
        order["result"] = {
            "error": f"审批任务异常结束：{hermes_status}"
        }
        order["run_id"] = None
        changed = True

    if changed:
        order["updated_at"] = datetime.now().isoformat()
        for i, item in enumerate(orders):
            if item["id"] == order["id"]:
                orders[i] = order
                break
        save_orders(orders)
    return order


async def _sync_all_processing_orders() -> List[str]:
    orders = load_orders()
    updated_ids = []
    for o in orders:
        if o.get("status") != "processing":
            continue
        before = o.get("status")
        synced = await _sync_processing_order(dict(o), orders)
        if synced.get("status") != before:
            updated_ids.append(synced["id"])
    return updated_ids

# 默认管理员
DEFAULT_ADMIN = {
    "id": "admin",
    "username": "admin",
    "password": "admin123",
    "name": "系统管理员",
    "role": "super_admin",
    "status": "active",
    "created_at": datetime.now().isoformat()
}

# ==================== 工具函数 ====================
def load_json(path: Path, default_factory=dict):
    if not path.exists():
        return default_factory()
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default_factory()

def save_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def load_users():
    users = load_json(USERS_FILE, list)
    if not users:
        users = [DEFAULT_ADMIN]
        save_json(USERS_FILE, users)
    return users

def save_users(users: List[dict]):
    save_json(USERS_FILE, users)

def load_orders():
    return load_json(ORDERS_FILE, list)

def save_orders(orders: List[dict]):
    save_json(ORDERS_FILE, orders)

def load_rules():
    rules = load_json(RULES_FILE, list)
    if not rules:
        rules = [
            {
                "id": "rule_001",
                "name": "身份证鉴别规则",
                "content": "复印件有单位盖章，无黑边，证件四角大部分是圆角",
                "material_type": "id_card",
                "enabled": True,
                "created_at": datetime.now().isoformat()
            },
            {
                "id": "rule_002",
                "name": "社保卡鉴别规则",
                "content": "复印件有单位盖章，无黑边，证件四角大部分是圆角",
                "material_type": "social_card",
                "enabled": True,
                "created_at": datetime.now().isoformat()
            }
        ]
        save_json(RULES_FILE, rules)
    return rules

def save_rules(rules: List[dict]):
    save_json(RULES_FILE, rules)

def get_token_from_request(request) -> Optional[str]:
    """从 Authorization header 提取 token"""
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:]
    return None

def verify_token(token: str) -> Optional[dict]:
    """验证 token，返回用户信息"""
    if not token:
        return None
    sessions = load_json(DATA_DIR / "sessions.json", dict)
    user_id = sessions.get(token)
    if not user_id:
        return None
    users = load_users()
    for u in users:
        if u["id"] == user_id:
            return u
    return None

def require_auth(request: Request):
    """从 Authorization header 提取并验证 token"""
    token = get_token_from_request(request)
    user = verify_token(token)
    if not user:
        raise HTTPException(status_code=401, detail="未授权，请重新登录")
    return user

def require_role(*roles):
    def check(user: dict = Depends(require_auth)):
        if user["role"] not in roles:
            raise HTTPException(status_code=403, detail="权限不足")
        return user
    return check

# ==================== 数据模型 ====================
class LoginRequest(BaseModel):
    username: str
    password: str

class UserCreate(BaseModel):
    username: str
    password: str
    name: str
    role: str = "operator"
    status: str = "active"

class UserUpdate(BaseModel):
    name: Optional[str] = None
    password: Optional[str] = None
    role: Optional[str] = None
    status: Optional[str] = None

class MaterialInput(BaseModel):
    material_id: str
    material_name: str
    material_type: Optional[str] = ""
    images: List[str] = Field(default_factory=list)
    verification_rules: Optional[str] = ""

class OrderCreate(BaseModel):
    name: str
    business_type: str = ""
    remark: str = ""
    materials: List[MaterialInput] = Field(default_factory=list)

class OrderUpdate(BaseModel):
    name: Optional[str] = None
    business_type: Optional[str] = None
    remark: Optional[str] = None
    materials: Optional[List[MaterialInput]] = None

class BatchOrderRequest(BaseModel):
    order_ids: List[str] = Field(default_factory=list, min_length=1)

class RuleCreate(BaseModel):
    name: str
    content: str
    material_type: str = ""
    enabled: bool = True

class RuleUpdate(BaseModel):
    name: Optional[str] = None
    content: Optional[str] = None
    material_type: Optional[str] = None
    enabled: Optional[bool] = None

# ==================== FastAPI ====================
app = FastAPI(title="政务材料审批系统", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ==================== 文件存储 ====================
FILES_DIR = BASE_DIR / "data" / "files"
FILES_DIR.mkdir(parents=True, exist_ok=True)
FILES_DB = BASE_DIR / "data" / "files.json"

def _load_files_db():
    if FILES_DB.exists():
        with open(FILES_DB, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"files": []}

def _save_files_db(db):
    with open(FILES_DB, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)

@app.post("/api/upload")
async def upload_file(request: Request, user: dict = Depends(require_auth)):
    """上传材料图片，保存到 data/files/，记录到 files.json，返回 file_id"""
    try:
        form = await request.form()
        file = form.get("file")
        if not file or not file.filename:
            return JSONResponse({"code": 400, "message": "未检测到文件"}, status_code=400)

        ext = Path(file.filename).suffix.lower()
        allowed = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
        if ext not in allowed:
            return JSONResponse({"code": 400, "message": f"不支持的图片格式：{ext}"}, status_code=400)

        file_id = uuid.uuid4().hex
        unique_name = f"{file_id}{ext}"
        file_path = FILES_DIR / unique_name

        content = await file.read()
        with open(file_path, "wb") as out:
            out.write(content)

        db = _load_files_db()
        record = {
            "file_id": file_id,
            "filename": unique_name,
            "original_name": file.filename,
            "ext": ext,
            "size": len(content),
            "path": str(file_path),
            "url": f"/api/files/{file_id}",
            "uploaded_by": user.get("username", "unknown"),
            "uploaded_at": datetime.now().isoformat()
        }
        db["files"].insert(0, record)
        _save_files_db(db)

        return {
            "code": 200,
            "message": "上传成功",
            "data": {
                "file_id": file_id,
                "url": record["url"],
                "path": record["path"],
                "filename": unique_name
            }
        }
    except Exception as e:
        return JSONResponse({"code": 500, "message": f"上传失败：{str(e)}"}, status_code=500)

@app.get("/api/files/resolve")
async def resolve_file(ref: str = Query(...), user: dict = Depends(require_auth)):
    """将 file_id、/api/files/{id} 或本地 path 解析为预览 URL 与本地路径"""
    record = _lookup_file_by_ref(ref)
    if record:
        return {
            "code": 200,
            "message": "success",
            "data": {
                "file_id": record["file_id"],
                "url": record["url"],
                "path": record["path"],
            },
        }
    path = Path(ref)
    if path.is_file():
        resolved = str(path.resolve())
        return {
            "code": 200,
            "message": "success",
            "data": {
                "file_id": None,
                "url": None,
                "path": resolved,
            },
        }
    return JSONResponse({"code": 404, "message": "无法解析图片引用", "data": None}, status_code=404)

@app.get("/api/files")
async def list_files(user: dict = Depends(require_auth)):
    """列出所有文件"""
    db = _load_files_db()
    return {"code": 200, "data": {"files": db["files"], "total": len(db["files"])}}

@app.get("/api/files/{file_id}")
async def serve_file(file_id: str):
    """按 file_id 访问图片"""
    db = _load_files_db()
    record = next((f for f in db["files"] if f["file_id"] == file_id), None)
    if not record:
        raise HTTPException(status_code=404, detail="文件不存在")
    file_path = Path(record["path"])
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="文件已丢失")
    return FileResponse(str(file_path))

@app.delete("/api/files/{file_id}")
async def delete_file(file_id: str, user: dict = Depends(require_auth)):
    """删除文件记录及本地文件"""
    db = _load_files_db()
    idx = next((i for i, f in enumerate(db["files"]) if f["file_id"] == file_id), None)
    if idx is None:
        return JSONResponse({"code": 404, "message": "文件不存在"}, status_code=404)
    record = db["files"][idx]
    Path(record["path"]).unlink(missing_ok=True)
    db["files"].pop(idx)
    _save_files_db(db)
    return {"code": 200, "message": "删除成功"}

# ==================== 认证接口 ====================
@app.post("/api/auth/login")
async def login(req: LoginRequest):
    users = load_users()
    for u in users:
        if u["username"] == req.username and u["password"] == req.password:
            if u["status"] != "active":
                return JSONResponse({"code": 403, "message": "账号已被禁用", "data": None}, status_code=403)
            token = str(uuid.uuid4())
            sessions = load_json(DATA_DIR / "sessions.json", dict)
            sessions[token] = u["id"]
            save_json(DATA_DIR / "sessions.json", sessions)
            return {
                "code": 200,
                "message": "登录成功",
                "data": {
                    "token": token,
                    "user": {k: v for k, v in u.items() if k != "password"}
                }
            }
    return JSONResponse({"code": 401, "message": "用户名或密码错误", "data": None}, status_code=401)

@app.post("/api/auth/logout")
async def logout(token: str = Query(...)):
    sessions = load_json(DATA_DIR / "sessions.json", dict)
    sessions.pop(token, None)
    save_json(DATA_DIR / "sessions.json", sessions)
    return {"code": 200, "message": "已退出登录", "data": None}

@app.get("/api/auth/me")
async def get_me(user: dict = Depends(require_auth)):
    return {
        "code": 200,
        "message": "success",
        "data": {k: v for k, v in user.items() if k != "password"}
    }

# ==================== 用户管理 ====================
@app.get("/api/users")
async def list_users(user: dict = Depends(require_auth)):
    if user["role"] not in ["super_admin", "admin"]:
        raise HTTPException(status_code=403, detail="权限不足")
    users = load_users()
    return {
        "code": 200,
        "message": "success",
        "data": [{k: v for k, v in u.items() if k != "password"} for u in users]
    }

@app.post("/api/users")
async def create_user(req: UserCreate, user: dict = Depends(require_role("super_admin", "admin"))):
    users = load_users()
    if any(u["username"] == req.username for u in users):
        return JSONResponse({"code": 400, "message": "用户名已存在", "data": None}, status_code=400)
    new_user = {
        "id": str(uuid.uuid4())[:8],
        "username": req.username,
        "password": req.password,
        "name": req.name,
        "role": req.role,
        "status": req.status,
        "created_at": datetime.now().isoformat()
    }
    users.append(new_user)
    save_users(users)
    return {"code": 200, "message": "创建成功", "data": {k: v for k, v in new_user.items() if k != "password"}}

@app.put("/api/users/{user_id}")
async def update_user(user_id: str, req: UserUpdate, user: dict = Depends(require_role("super_admin", "admin"))):
    users = load_users()
    for u in users:
        if u["id"] == user_id:
            if req.name is not None:
                u["name"] = req.name
            if req.password is not None:
                u["password"] = req.password
            if req.role is not None:
                u["role"] = req.role
            if req.status is not None:
                u["status"] = req.status
            save_users(users)
            return {"code": 200, "message": "更新成功", "data": {k: v for k, v in u.items() if k != "password"}}
    return JSONResponse({"code": 404, "message": "用户不存在", "data": None}, status_code=404)

@app.delete("/api/users/{user_id}")
async def delete_user(user_id: str, user: dict = Depends(require_role("super_admin", "admin"))):
    users = load_users()
    if user_id == user["id"]:
        return JSONResponse({"code": 400, "message": "不能删除自己", "data": None}, status_code=400)
    new_users = [u for u in users if u["id"] != user_id]
    if len(new_users) == len(users):
        return JSONResponse({"code": 404, "message": "用户不存在", "data": None}, status_code=404)
    save_users(new_users)
    return {"code": 200, "message": "删除成功", "data": None}

# ==================== 审批规则 ====================
@app.get("/api/rules")
async def list_rules(user: dict = Depends(require_auth)):
    rules = load_rules()
    return {"code": 200, "message": "success", "data": rules}

@app.post("/api/rules")
async def create_rule(req: RuleCreate, user: dict = Depends(require_role("super_admin", "admin", "rule_admin"))):
    rules = load_rules()
    new_rule = {
        "id": f"rule_{str(uuid.uuid4())[:8]}",
        "name": req.name,
        "content": req.content,
        "material_type": req.material_type,
        "enabled": req.enabled,
        "created_at": datetime.now().isoformat()
    }
    rules.append(new_rule)
    save_rules(rules)
    return {"code": 200, "message": "创建成功", "data": new_rule}

@app.put("/api/rules/{rule_id}")
async def update_rule(rule_id: str, req: RuleUpdate, user: dict = Depends(require_role("super_admin", "admin", "rule_admin"))):
    rules = load_rules()
    for r in rules:
        if r["id"] == rule_id:
            if req.name is not None:
                r["name"] = req.name
            if req.content is not None:
                r["content"] = req.content
            if req.material_type is not None:
                r["material_type"] = req.material_type
            if req.enabled is not None:
                r["enabled"] = req.enabled
            save_rules(rules)
            return {"code": 200, "message": "更新成功", "data": r}
    return JSONResponse({"code": 404, "message": "规则不存在", "data": None}, status_code=404)

@app.delete("/api/rules/{rule_id}")
async def delete_rule(rule_id: str, user: dict = Depends(require_role("super_admin", "admin", "rule_admin"))):
    rules = load_rules()
    new_rules = [r for r in rules if r["id"] != rule_id]
    if len(new_rules) == len(rules):
        return JSONResponse({"code": 404, "message": "规则不存在", "data": None}, status_code=404)
    save_rules(new_rules)
    return {"code": 200, "message": "删除成功", "data": None}

# ==================== 工单管理 ====================
@app.get("/api/orders")
async def list_orders(
    status: Optional[str] = None,
    keyword: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
    user: dict = Depends(require_auth)
):
    orders = load_orders()
    if status:
        orders = [o for o in orders if o.get("status") == status]
    if keyword:
        kw = keyword.lower()
        orders = [o for o in orders if kw in o.get("name", "").lower() or kw in o.get("business_type", "").lower()]
    total = len(orders)
    orders = orders[(page - 1) * page_size: page * page_size]
    return {
        "code": 200,
        "message": "success",
        "data": {
            "total": total,
            "page": page,
            "page_size": page_size,
            "list": orders
        }
    }

@app.post("/api/orders")
async def create_order(req: OrderCreate, user: dict = Depends(require_auth)):
    orders = load_orders()
    now = datetime.now().isoformat()
    order = {
        "id": f"ord_{str(uuid.uuid4())[:8]}",
        "name": req.name,
        "business_type": req.business_type,
        "remark": req.remark,
        "materials": _normalize_materials_images([m.model_dump() for m in req.materials]),
        "status": "draft",
        "created_by": user["id"],
        "created_by_name": user.get("name", user["username"]),
        "created_at": now,
        "updated_at": now,
        "run_id": None,
        "result": None
    }
    orders.insert(0, order)
    save_orders(orders)
    return {"code": 200, "message": "创建成功", "data": order}

@app.get("/api/orders/{order_id}")
async def get_order(order_id: str, user: dict = Depends(require_auth)):
    orders = load_orders()
    for o in orders:
        if o["id"] == order_id:
            order = await _sync_processing_order(dict(o), orders)
            order["materials"] = _enrich_materials_display(order.get("materials") or [])
            return {"code": 200, "message": "success", "data": order}
    return JSONResponse({"code": 404, "message": "工单不存在", "data": None}, status_code=404)

@app.post("/api/orders/{order_id}/sync-status")
async def sync_order_status(order_id: str, user: dict = Depends(require_auth)):
    orders = load_orders()
    for o in orders:
        if o["id"] == order_id:
            order = await _sync_processing_order(dict(o), orders)
            order["materials"] = _enrich_materials_display(order.get("materials") or [])
            return {"code": 200, "message": "success", "data": order}
    return JSONResponse({"code": 404, "message": "工单不存在", "data": None}, status_code=404)

@app.post("/api/orders/sync-processing")
async def sync_all_processing_orders(user: dict = Depends(require_auth)):
    updated_ids = await _sync_all_processing_orders()
    return {
        "code": 200,
        "message": "success",
        "data": {"updated_ids": updated_ids, "count": len(updated_ids)},
    }


async def _submit_single_order(order: dict, orders: List[dict]) -> tuple[bool, str, Optional[dict]]:
    if order.get("status") not in ["draft", "rejected", "completed"]:
        return False, "当前状态不允许提交审批", None
    if not order.get("materials"):
        return False, "工单中没有材料", None

    materials_to_submit = _normalize_materials_images(list(order.get("materials", [])))
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{HERMES_BASE_URL}/async-skills/identify-material",
                json={
                    "materials": materials_to_submit,
                    "session_id": order["id"],
                },
            )
            result = resp.json()
            if result.get("code") not in (200, 202):
                return False, "提交审批失败：" + str(result), None

            run_id = result.get("data", {}).get("run_id")
            order["status"] = "processing"
            order["run_id"] = run_id
            order["submitted_at"] = datetime.now().isoformat()
            order["updated_at"] = datetime.now().isoformat()
            order["result"] = None
            for i, item in enumerate(orders):
                if item["id"] == order["id"]:
                    orders[i] = order
                    break
            save_orders(orders)
            return True, "提交成功", {
                "order_id": order["id"],
                "run_id": run_id,
                "event_url": f"/api/orders/{order['id']}/stream",
            }
    except Exception as e:
        return False, _format_hermes_error(e), None


def _can_delete_order(order: dict, user: dict) -> Optional[str]:
    if order.get("status") == "processing":
        return "审批中的工单不能删除，请先停止审批"
    if order.get("created_by") != user["id"] and user["role"] not in ["super_admin", "admin"]:
        return "无权删除此工单"
    return None


@app.post("/api/orders/batch-submit")
async def batch_submit_orders(req: BatchOrderRequest, user: dict = Depends(require_auth)):
    orders = load_orders()
    order_map = {o["id"]: o for o in orders}
    success = []
    failed = []

    for order_id in req.order_ids:
        order = order_map.get(order_id)
        if not order:
            failed.append({"id": order_id, "message": "工单不存在"})
            continue
        ok, message, data = await _submit_single_order(dict(order), orders)
        if ok:
            success.append(data)
            order_map[order_id] = next(o for o in orders if o["id"] == order_id)
        else:
            failed.append({"id": order_id, "message": message})

    return {
        "code": 200,
        "message": "批量提交完成",
        "data": {
            "success_count": len(success),
            "failed_count": len(failed),
            "success": success,
            "failed": failed,
        },
    }


@app.post("/api/orders/batch-delete")
async def batch_delete_orders(req: BatchOrderRequest, user: dict = Depends(require_auth)):
    orders = load_orders()
    order_map = {o["id"]: o for o in orders}
    success = []
    failed = []

    for order_id in req.order_ids:
        order = order_map.get(order_id)
        if not order:
            failed.append({"id": order_id, "message": "工单不存在"})
            continue
        err = _can_delete_order(order, user)
        if err:
            failed.append({"id": order_id, "message": err})
            continue
        success.append(order_id)

    if success:
        remaining = [o for o in orders if o["id"] not in success]
        save_orders(remaining)

    return {
        "code": 200,
        "message": "批量删除完成",
        "data": {
            "success_count": len(success),
            "failed_count": len(failed),
            "success": success,
            "failed": failed,
        },
    }


@app.post("/api/orders/batch-cancel")
async def batch_cancel_orders(req: BatchOrderRequest, user: dict = Depends(require_auth)):
    orders = load_orders()
    order_map = {o["id"]: o for o in orders}
    success = []
    failed = []

    for order_id in req.order_ids:
        order = order_map.get(order_id)
        if not order:
            failed.append({"id": order_id, "message": "工单不存在"})
            continue
        if order.get("status") != "processing":
            failed.append({"id": order_id, "message": "仅审批中的工单可以停止"})
            continue
        
        run_id = order.get("run_id")
        if run_id:
            await _stop_hermes_run(run_id)
        order["status"] = "rejected"
        order["run_id"] = None
        order["result"] = {"error": "审批已手动停止，可重新提交审批"}
        order["updated_at"] = datetime.now().isoformat()
        success.append(order_id)

    if success:
        save_orders(orders)

    return {
        "code": 200,
        "message": "批量停止完成",
        "data": {
            "success_count": len(success),
            "failed_count": len(failed),
            "success": success,
            "failed": failed,
        },
    }

@app.post("/api/orders/{order_id}/cancel")
async def cancel_order(order_id: str, user: dict = Depends(require_auth)):
    orders = load_orders()
    for o in orders:
        if o["id"] == order_id:
            if o["status"] != "processing":
                return JSONResponse(
                    {"code": 400, "message": "仅审批中的工单可以停止", "data": None},
                    status_code=400,
                )
            run_id = o.get("run_id")
            if run_id:
                await _stop_hermes_run(run_id)
            o["status"] = "rejected"
            o["run_id"] = None
            o["result"] = {"error": "审批已手动停止，可重新提交审批"}
            o["updated_at"] = datetime.now().isoformat()
            save_orders(orders)
            order = dict(o)
            order["materials"] = _enrich_materials_display(order.get("materials") or [])
            return {"code": 200, "message": "已停止审批", "data": order}
    return JSONResponse({"code": 404, "message": "工单不存在", "data": None}, status_code=404)

@app.put("/api/orders/{order_id}")
async def update_order(order_id: str, req: OrderUpdate, user: dict = Depends(require_auth)):
    orders = load_orders()
    for o in orders:
        if o["id"] == order_id:
            if o["status"] not in ["draft", "rejected"]:
                return JSONResponse({"code": 400, "message": "当前状态不允许修改", "data": None}, status_code=400)
            if req.name is not None:
                o["name"] = req.name
            if req.business_type is not None:
                o["business_type"] = req.business_type
            if req.remark is not None:
                o["remark"] = req.remark
            if req.materials is not None:
                raw_materials = [m.model_dump() if hasattr(m, "model_dump") else m for m in req.materials]
                o["materials"] = _normalize_materials_images(raw_materials)
            o["updated_at"] = datetime.now().isoformat()
            save_orders(orders)
            return {"code": 200, "message": "更新成功", "data": o}
    return JSONResponse({"code": 404, "message": "工单不存在", "data": None}, status_code=404)

@app.delete("/api/orders/{order_id}")
async def delete_order(order_id: str, user: dict = Depends(require_auth)):
    orders = load_orders()
    for i, o in enumerate(orders):
        if o["id"] == order_id:
            err = _can_delete_order(o, user)
            if err:
                status_code = 403 if "无权" in err else 400
                return JSONResponse({"code": status_code, "message": err, "data": None}, status_code=status_code)
            orders.pop(i)
            save_orders(orders)
            return {"code": 200, "message": "删除成功", "data": None}
    return JSONResponse({"code": 404, "message": "工单不存在", "data": None}, status_code=404)

class OrderCompleteRequest(BaseModel):
    result: dict

@app.put("/api/orders/{order_id}/complete")
async def complete_order(order_id: str, req: OrderCompleteRequest, user: dict = Depends(require_auth)):
    orders = load_orders()
    for o in orders:
        if o["id"] == order_id:
            o["status"] = "completed"
            o["result"] = req.result
            o["updated_at"] = datetime.now().isoformat()
            save_orders(orders)
            return {"code": 200, "message": "success", "data": o}
    return JSONResponse({"code": 404, "message": "工单不存在", "data": None}, status_code=404)

# ==================== 提交审批 ====================
@app.post("/api/orders/{order_id}/submit")
async def submit_order(order_id: str, user: dict = Depends(require_auth)):
    orders = load_orders()
    for o in orders:
        if o["id"] == order_id:
            ok, message, data = await _submit_single_order(dict(o), orders)
            if not ok:
                status_code = 404 if message == "工单不存在" else 500
                if "不允许" in message or "没有材料" in message:
                    status_code = 400
                return JSONResponse({"code": status_code, "message": message, "data": None}, status_code=status_code)
            return {"code": 200, "message": "提交成功", "data": data}
    return JSONResponse({"code": 404, "message": "工单不存在", "data": None}, status_code=404)

# ==================== SSE 流式事件 ====================
@app.get("/api/orders/{order_id}/stream")
async def stream_order_events(order_id: str, token: Optional[str] = Query(default=None)):
    if token:
        user = verify_token(token)
        if not user:
            return JSONResponse({"code": 401, "message": "未授权"}, status_code=401)
    
    orders = load_orders()
    order = None
    for o in orders:
        if o["id"] == order_id:
            order = o
            break
    if not order:
        return JSONResponse({"code": 404, "message": "工单不存在"}, status_code=404)
    
    run_id = order.get("run_id")
    if not run_id:
        return JSONResponse({"code": 400, "message": "工单没有进行中的审批任务"}, status_code=400)
    
    async def event_generator():
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(3600.0)) as client:
                async with client.stream(
                    "GET",
                    f"{HERMES_BASE_URL}/async-events/{run_id}",
                    headers={"Accept": "text/event-stream"}
                ) as resp:
                    if resp.status_code not in (200, 202):
                        yield f"data: {json.dumps({'event': 'error', 'data': {'error': f'Hermes API error: {resp.status_code}'}})}\n\n"
                        return
                    
                    async for line in resp.aiter_lines():
                        if line.startswith("data:"):
                            data = line[5:].strip()
                            if data:
                                yield f"data: {data}\n\n"
                        elif line.strip():
                            yield f"data: {line.strip()}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'event': 'error', 'data': {'error': str(e)}})}\n\n"
    
    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        }
    )

# ==================== 工作台统计 ====================
@app.get("/api/dashboard/stats")
async def get_stats(user: dict = Depends(require_auth)):
    orders = load_orders()
    total = len(orders)
    processing = len([o for o in orders if o.get("status") == "processing"])
    completed = len([o for o in orders if o.get("status") == "completed"])
    draft = len([o for o in orders if o.get("status") == "draft"])
    rejected = len([o for o in orders if o.get("status") == "rejected"])
    
    return {
        "code": 200,
        "message": "success",
        "data": {
            "total": total,
            "processing": processing,
            "completed": completed,
            "draft": draft,
            "rejected": rejected
        }
    }

# ==================== 静态文件 ====================
from fastapi.responses import FileResponse

@app.get("/")
async def serve_index():
    return FileResponse(str(Path(__file__).parent / "index.html"))

@app.get("/index.html")
async def serve_index_html():
    return FileResponse(str(Path(__file__).parent / "index.html"))

# ==================== 启动 ====================
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8902)
