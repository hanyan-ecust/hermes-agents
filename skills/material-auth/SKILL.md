---
name: material-auth
description: 政务材料真伪鉴别（图片），支持单材料/多材料鉴别，按规则动态选择双路径校验或盲审，自动触发交叉比对，统一输出JSON结构化结果。
tools:
  - path: service/api.py
    description: FastAPI 服务，暴露 /analyze_images /dual_path_verification /batch_analyze_materials /health 四个接口，支持本地路径自动转 base64
---

# 政务材料真伪鉴别（图片）

## 服务接口

**服务地址**: `http://127.0.0.1:8080`

> 服务未运行时需手动启动，命令见 `references/vl_service_restart.md`。

> 运维参考（启动/重启/常见错误）：`references/vl_service_restart.md`

**接口列表**:

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/analyze_images` | 通用图片分析，支持本地路径自动转 base64 |
| POST | `/dual_path_verification` | 双路径鉴别（有规则 vs 盲审） |
| POST | `/batch_analyze_materials` | 批量材料分析 |
| GET | `/health` | 健康检查 |

---

### ⚠️ vl_analyzer 函数名注意点（调试记录）

- `batch_analyze_materials` → 实际导出名：`async_batch_analyze_materials`（同步版本不存在）
- `dual_path_verification` → 实际导出名：`async_dual_path_verification`（同步版本不存在）
- api.py 里调用 async 函数必须用 `asyncio.run()` 包装，否则报 `name 'asyncio' is not defined`
- api.py 必须 `import asyncio`

### 接口详细说明

### POST /analyze_images

通用图片分析接口。

**请求体**:
```json
{
  "image_urls": ["data:image/png;base64,...", "/path/to/image.jpg"],
  "prompt": "分析这张图片的内容",
  "model": "qwen-vl-plus",
  "history_context": "可选，历史上下文",
  "timeout": 300
}
```

**响应**:
```json
{
  "success": true,
  "message": "图片分析完成",
  "data": { ... }
}
```

**curl 调用（推荐）**:
```bash
curl -X POST http://127.0.0.1:8080/analyze_images \
  -H "Content-Type: application/json" \
  -d '{"image_urls":["/path/to/image.png"],"prompt":"分析这张图片的内容"}'
```

---

### POST /dual_path_verification

双路径鉴别接口，自动执行"有规则"和"无规则"两条路径并对比结果。

**请求体**:
```json
{
  "image_urls": ["data:image/png;base64,...", "/path/to/image.jpg"],
  "material_name": "社保卡",
  "verification_rules": "复印件有单位盖章，无黑边，证件四角大部分是圆角",
  "base_prompt": "可选，基础分析指令"
}
```

**响应**:
```json
{
  "success": true,
  "data": {
    "path_a_with_rules": { "prompt": "...", "result": {...} },
    "path_b_without_rules": { "prompt": "...", "result": {...} },
    "comparison": { "consistent": true, "doubts": [] }
  }
}
```

**curl 调用（推荐）**:
```bash
curl -X POST http://127.0.0.1:8080/dual_path_verification \
  -H "Content-Type: application/json" \
  -d '{"image_urls":["/path/to/image.png"],"material_name":"身份证","verification_rules":"复印件有单位盖章，无黑边，证件四角大部分是圆角"}'
```

---

### POST /batch_analyze_materials

批量分析多份材料。

**请求体**:
```json
{
  "materials": [
    {
      "image_urls": ["data:image/png;base64,...", "/path/to/image2.jpg"],
      "material_name": "身份证",
      "prompt": "识别图片内容并分析",
      "verification_rules": "复印件需单位盖章"
    }
  ],
  "scene": "退休预审"
}
```

---

## 输入参数（Agent 接收格式）

用户调用时需提供以下参数（JSON格式）：

```json
{
  "materials": [
    {
      "material_id": "1",
      "material_name": "身份证",
      "material_type": "证件类",
      "images": ["图片路径或URL列表"],
      "verification_rules": "可选，鉴别规则描述"
    }
  ],
  "scene": "可选，应用场景描述",
  "metadata": {
    "cross_reference_materials": ["可选，其他材料图片路径，用于交叉比对"],
    "previous_doubts": ["可选，历史存疑点列表"],
    "iteration": 1
  }
}
```

**参数说明：**

| 参数 | 必填 | 说明 |
|------|------|------|
| `materials` | ✅ | 材料列表，每项包含材料名、图片、规则 |
| `material_id` | ✅ | 材料唯一标识符，用于关联校验结果 |
| `material_name` | ✅ | 材料名称（自由文本，如"独生子女证"、"解除劳动合同表"） |
| `material_type` | ❌ | 材料大类（证件类/证明类/登记表类/其他），用于辅助判断鉴别重点 |
| `images` | ✅ | 图片路径或URL列表，支持1张或多张 |
| `verification_rules` | ❌ | 自定义鉴别规则，无则使用默认规则 |
| `scene` | ❌ | 应用场景，如"退休预审"、"社保核查" |
| `cross_reference_materials` | ❌ | 用于交叉比对的关联材料图片 |
| `previous_doubts` | ❌ | 前次鉴别中发现的存疑点 |
| `iteration` | ❌ | 当前迭代轮次，默认1 |

---

## 接口调用方式

**统一用 curl 单行调用，不写 .py 脚本文件**（`python -c` 在本环境会被安全审批拦截，写文件增加额外工具调用）。

所有接口支持直接传入本地绝对路径，路径转换逻辑已内嵌到 `_convert_images()`，无需自行 base64 编码。

curl 调用示例：
```bash
# 双路径鉴别（单材料有规则）
curl -X POST http://127.0.0.1:8080/dual_path_verification \
  -H "Content-Type: application/json" \
  -d '{"image_urls":["/path/to/image.png"],"material_name":"身份证","verification_rules":"复印件有单位盖章，无黑边，证件四角大部分是圆角"}'

# 通用图片分析（盲审或针对性核验）
curl -X POST http://127.0.0.1:8080/analyze_images \
  -H "Content-Type: application/json" \
  -d '{"image_urls":["/path/to/image.png"],"prompt":"分析这张图片的内容"}'
```

---

## 鉴别流程总览

### 服务就绪检查

调用 `curl -s http://127.0.0.1:8080/health`，若失败（exit_code 7），立即用 background=true 启动服务：

```
terminal(background=true, command="cd /Users/hanyan/.hermes/profiles/doc-verifier/skills/material-verification && /opt/anaconda3/bin/python -m service.api")
```

等待约5秒后重试 health 确认就绪，再继续后续流程。

### 入口判断

```
材料数量 == 1？
├── 是 → 单材料鉴别
│   ├── 有 verification_rules → 双路径校验（有规则 + 盲审）
│   │   ├── 有存疑点 → 继续用 VL 图片分析工具校验，带着存疑点
│   │   └── 无存疑点 → 总结结论
│   └── 无 verification_rules → 直接盲审
└── 否 → 多材料鉴别
    ├── 批量单材料检验（每批 ≤4 张图片）
    ├── 所有材料检验完成后，总结多材料存疑点
    │   ├── 有存疑点 → 交叉校验多张材料
    │   └── 无存疑点 → 总结结论
    └── 总结所有校验结论
```

---

## 一、单材料鉴别

### 1.1 有鉴别规则（verification_rules 存在）

执行双路径校验（调用 `/dual_path_verification` 接口）：

**路径A — 有规则校验**
- 加载 `verification_rules`
- 按规则逐项检查图片
- prompt 示例：`鉴别规则：{rules}\n请分析这张{material_name}图片，判断是否符合上述规则`

**路径B — 盲审（无规则）**
- 不使用任何鉴别规则
- 仅凭通用观察点独立判断
- prompt 示例：`请仅凭图片内容，独立分析这张{material_name}，不要受任何预设规则影响，自行判断真伪`

**路径对比**
- 两路径结论一致 → 置信度升高
- 两路径结论矛盾 → 标记存疑点

**若有存疑点**
- 以存疑点为 context，调用 `/analyze_images` 接口进行针对性校验
- prompt 示例：`历史存疑点：{doubts}\n请针对以上存疑点，对图片进行进一步核验`

**最终输出**：对该材料的完整鉴别结论

### 1.2 无鉴别规则

直接调用 `/analyze_images` 接口执行盲审（路径B），不使用任何预设规则，仅凭图片内容独立判断真伪。

---

## 二、多材料鉴别

### 2.1 批量单材料检验

将材料分批，每批不超过 4 张图片，分别按单材料鉴别流程（1.1 或 1.2）处理。

### 2.2 多材料存疑点汇总

待所有材料鉴别完成后，汇总各材料中发现的存疑点。

### 2.3 交叉校验

若存在存疑点，将所有材料图片并列展示，针对存疑点进行交叉比对：
- 比对姓名、身份证号、日期逻辑、印章一致性、单位名称一致性
- 调用 `/analyze_images` 接口，prompt 包含：所有材料图片 + 存疑点列表 + 交叉比对要求

### 2.4 最终结论

综合各材料单检结论 + 交叉校验结论，输出最终 JSON。

---

## 三、输出格式（严格按此 JSON Schema）

**最终输出统一包装**：
```json
{ "state": 200, "data": { <最终鉴别结果> } }
```

**流程错误输出**：
```json
{ "state": 500, "data": "错误描述信息" }
```

**最终鉴别结果 JSON Schema**：
```json
{
    "material_auth_detail": [
        {
            "material_id": "1",
            "identify_result": "pass / suspicious / fail",
            "confidence_degree": 0.85,
            "analysis_summary": "该材料鉴别流程简述、发现异常点、核心判定依据精简总结",
            "process_list": [
                {
                    "prompt": "本次核验下达的审核指令与要求",
                    "think": "模型内部分析推理、研判思考过程",
                    "content": "工具调用返回的原始审核详情与内容"
                }
            ]
        }
    ],
    "cross_auth_detail": [
        {
            "cross_batch_id": "1",
            "analysis_summary": "整体审核流程简述、发现异常点、核心判定依据精简总结",
            "process_list": [
                {
                    "prompt": "本次核验下达的审核指令与要求",
                    "think": "模型内部分析推理、研判思考过程",
                    "content": "工具调用返回的原始审核详情与内容"
                }
            ]
        }
    ]
}
```

**字段说明：**

| 字段 | 必填 | 说明 |
|------|------|------|
| `material_auth_detail` | ✅ | 材料校验详情，支持单材料和多材料 |
| `material_auth_detail[].material_id` | ✅ | 与输入材料的 material_id 一一对应 |
| `material_auth_detail[].identify_result` | ✅ | pass / suspicious / fail |
| `material_auth_detail[].confidence_degree` | ✅ | 0.0-1.0 置信度 |
| `material_auth_detail[].analysis_summary` | ✅ | 精简总结，含流程、异常点、判定依据 |
| `material_auth_detail[].process_list` | ✅ | 每次接口调用的完整记录 |
| `cross_auth_detail` | ❌ | 仅在存在交叉校验时才有 |
| `cross_auth_detail[].cross_batch_id` | ✅ | 交叉校验批次号 |

---

## 四、鉴别结论定义

| 结论 | 含义 |
|------|------|
| `pass` | 校验通过，未发现明显异常 |
| `suspicious` | 存在疑点，建议补充材料或人工复核 |
| `fail` | 明显造假或无效材料 |

---

## 五、置信度标准

| 分数 | 含义 |
|------|------|
| 0.9-1.0 | 高度确信为真/假 |
| 0.7-0.89 | 较确信，偶有细节无法确认 |
| 0.5-0.69 | 存疑，无法独立判断 |
| < 0.5 | 高度怀疑 |

---

## 六、调用示例

**示例1 — 单材料有规则：**
```
用户：请鉴别这张身份证图片
材料1: 身份证
规则: 复印件有单位盖章，无黑边，证件四角大部分是圆角
```
输入 material_id="1"，verification_rules 存在 → 调用 /dual_path_verification，有存疑点则继续调用 /analyze_images

**示例2 — 单材料无规则：**
```
用户：请帮我看看这张社保卡图片有没有问题
材料1: 社保卡
```
输入 material_id="1"，无 verification_rules → 直接调用 /analyze_images 盲审

**示例3 — 多材料：**
```
用户：请鉴别以下材料
材料1: 独生子女证
规则: 检查"自愿生一个孩子"字样、发证机关章
材料2: 身份证
规则: 复印件需单位盖章
材料3: 社保卡
材料4: 招工录取通知书
```
4份材料 → 分批（≤4）单材料检验 → 汇总存疑点 → 存在存疑点则交叉校验 → 输出 JSON

---

## 七、质量要求

- `process_list` 必须记录每次接口调用的完整 prompt/think/content
- `material_id` 与输入材料一一对应，多材料场景不能重复
- 交叉校验触发时必须记录新的 `cross_auth_detail` 条目
- `identify_result` 必须综合所有 `process_list` 结果得出
- 存疑不等于 fail，需明确标注疑点供人工复核
- 输出始终为严格 JSON，不输出自然语言报告

