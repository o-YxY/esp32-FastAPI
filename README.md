# 宿智云 — 宿舍健康治理平台 API

基于 FastAPI 的后端服务，连接 ESP32 传感器与前端看板，实现环境监测 + AI 姿态检测 + 下行控制。

## 功能总览

| 方向 | 模块 | 说明 |
|---|---|---|
| 上行 | 环境传感器 | 室内外温湿度、CO₂、TVOC、甲醛、光照 |
| 上行 | AI 姿态检测 | MediaPipe BlazePose 33 关键点，识别站姿/坐姿，低头/驼背/趴桌 |
| 上行 | 图片存储 | 上传图片自动存本地，只保留最近 100 张 |
| 下行 | 设备控制 | 前端下发指令 → ESP32 轮询执行，支持灯光、窗户等设备 |

## API 接口

### 传感器数据
| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/latest` | 最新一条完整数据（含姿态） |
| GET | `/api/history?limit=N` | 历史 N 条记录 |
| GET | `/api/summary` | 宿舍状态摘要 |
| POST | `/api/upload_sensor` | ESP32 上报环境数据 |

### 姿态检测
| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/detect_pose` | 上传图片，返回姿态 + 标注图 |
| POST | `/api/upload_image` | 仅上传图片不检测 |

### 下行控制（HTTP 短轮询）
| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/command` | 前端下发控制指令 |
| GET | `/api/command/pending` | ESP32 轮询待执行指令 |
| POST | `/api/command/ack/{id}` | ESP32 确认指令已执行 |

### 静态资源
| 路径 | 说明 |
|---|---|
| `/images/{filename}` | 图片和标注图访问 |
| `/docs` | Swagger 交互式文档 |

## 数据字段（`/api/latest` 返回示例）

```json
{
  "temperature_in":  25.2,
  "humidity_in":     69.2,
  "temperature_out": 32.1,
  "humidity_out":    55.0,
  "co2":             450.0,
  "tvoc":            120.0,
  "hcho":            0.03,
  "light":           100,
  "human_presence":  "yes",
  "time":            "2026-07-04 17:37:15",
  "pose":            "站姿端正",
  "image_url":       "http://xxx/images/pose_xxx.jpg"
}
```

## 快速启动

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 下载 AI 模型（首次）
# 自动从 Google Storage 下载，或手动放入 pose_landmarker_lite.task

# 3. 创建 config.json
echo '{"base_url": "http://你的IP:8000"}' > config.json

# 4. 启动
python -m uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

## 依赖

- **FastAPI** — Web 框架
- **PyMySQL** — MySQL 数据库
- **OpenCV + NumPy** — 图像处理
- **MediaPipe** — Google AI 姿态检测（BlazePose）
- **Uvicorn** — ASGI 服务器

## 架构

```
ESP32-S3 ──POST /api/upload_sensor──→ FastAPI ──→ MySQL
ESP32-CAM ──POST /api/detect_pose ──→  后端   ──→ images/
ESP32 ──GET /api/command/pending──→  (Python)
前端 ──GET /api/latest ──────────→
前端 ──POST /api/command ────────→
```

## 数据库

- MySQL `sensor_data` — 传感器历史 + 姿态结果
- MySQL `device_commands` — 下行指令队列
