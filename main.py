from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from datetime import datetime
import pymysql
from typing import Optional, List
import os
import uuid
import json
import shutil
import cv2
import numpy as np
from mediapipe.tasks import python as mp_python
from mediapipe.tasks.python.vision import PoseLandmarker, PoseLandmarkerOptions, RunningMode
from mediapipe import Image, ImageFormat

app = FastAPI(title="宿智云 - 宿舍健康治理平台 API", version="1.0.0")

# ==================== 跨域支持 ====================
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ==================== 基础配置 ====================
# 优先读环境变量，其次读 config.json，最后用默认值
CONFIG_FILE = "config.json"


def get_base_url():
    """获取图片访问的基础 URL"""
    # 1. 优先使用环境变量
    env_url = os.getenv("BASE_URL")
    if env_url:
        return env_url
    # 2. 其次读配置文件
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                config = json.load(f)
                if config.get("base_url"):
                    return config["base_url"]
        except Exception:
            pass
    # 3. 默认值（仅本机可访问）
    return "http://127.0.0.1:8000"


BASE_URL = get_base_url()

# ==================== 图片清理：只保留最近 N 张 ====================
MAX_IMAGES = 100


def cleanup_old_images():
    """删除多余的图片，只保留最新的 MAX_IMAGES 张"""
    images_dir = "images"
    files = [f for f in os.listdir(images_dir) if os.path.isfile(os.path.join(images_dir, f))]
    if len(files) <= MAX_IMAGES:
        return
    # 按修改时间排序，旧的在前
    files.sort(key=lambda f: os.path.getmtime(os.path.join(images_dir, f)))
    # 删除超出上限的旧文件
    to_delete = files[:len(files) - MAX_IMAGES]
    for f in to_delete:
        try:
            os.remove(os.path.join(images_dir, f))
        except Exception:
            pass

# ==================== 挂载静态文件目录（用于访问图片） ====================
# 确保 images 文件夹存在
os.makedirs("images", exist_ok=True)
app.mount("/images", StaticFiles(directory="images"), name="images")

# ==================== 数据库连接 ====================
def get_db_connection():
    return pymysql.connect(
        host="localhost",
        user="root",
        password="Yyx2006221$",  # 你的密码
        database="sensor_data",
        charset="utf8mb4"
    )


# ==================== Pydantic 数据模型（用于接收传感器数据） ====================
class SensorData(BaseModel):
    temperature_in: float       # 室内温度
    humidity_in: float          # 室内湿度
    temperature_out: float      # 室外温度
    humidity_out: float         # 室外湿度
    co2: float                  # CO2 浓度 (ppm)
    tvoc: float                 # TVOC 浓度 (ppb)
    hcho: float                 # 甲醛浓度 (mg/m³)
    light: int

# ==================== 初始化 MediaPipe Pose（新版 Tasks API） ====================
# 模型文件路径（首次运行前需下载）
MODEL_PATH = "pose_landmarker_lite.task"

# 创建 PoseLandmarker 选项
pose_options = PoseLandmarkerOptions(
    base_options=mp_python.BaseOptions(model_asset_path=MODEL_PATH),
    running_mode=RunningMode.IMAGE,
    num_poses=1,
    min_pose_detection_confidence=0.5,
    min_pose_presence_confidence=0.5,
    min_tracking_confidence=0.5,
)
pose_landmarker = PoseLandmarker.create_from_options(pose_options)

# 姿态骨架连接关系（MediaPipe BlazePose 33 关键点连接）
POSE_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 7), (0, 4), (4, 5), (5, 6), (6, 8),
    (9, 10), (11, 12), (11, 13), (13, 15), (15, 17), (15, 19), (15, 21),
    (17, 19), (12, 14), (14, 16), (16, 18), (16, 20), (16, 22), (18, 20),
    (11, 23), (12, 24), (23, 24), (23, 25), (24, 26), (25, 27), (26, 28),
    (27, 29), (27, 31), (29, 31), (28, 30), (28, 32), (30, 32),
]


def draw_landmarks(image, landmarks, connections, color=(0, 255, 0), thickness=2):
    """
    在图像上手动绘制姿态关键点和骨架连线（替代旧版 mp_drawing）
    """
    import numpy as np
    h, w = image.shape[:2]

    # 绘制连线
    for conn in connections:
        x1, y1 = int(landmarks[conn[0]].x * w), int(landmarks[conn[0]].y * h)
        x2, y2 = int(landmarks[conn[1]].x * w), int(landmarks[conn[1]].y * h)
        cv2.line(image, (x1, y1), (x2, y2), (0, 255, 0), thickness)

    # 绘制关键点
    for lm in landmarks:
        x, y = int(lm.x * w), int(lm.y * h)
        cv2.circle(image, (x, y), 4, (0, 0, 255), -1)

# ==================== 姿势判断函数 ====================
def calculate_angle(a, b, c):
    """计算以 b 为顶点的夹角 abc（单位：度）"""
    ba = np.array([a.x - b.x, a.y - b.y])
    bc = np.array([c.x - b.x, c.y - b.y])
    cosine = np.dot(ba, bc) / (np.linalg.norm(ba) * np.linalg.norm(bc) + 1e-8)
    return np.degrees(np.arccos(np.clip(cosine, -1.0, 1.0)))


def analyze_pose(landmarks):
    """
    根据 MediaPipe 的 33 个关键点判断站姿/坐姿及其质量
    返回格式："站姿端正" / "坐姿低头、身体前倾" 等
    """
    # ===== 提取关键点 =====
    nose = landmarks[0]
    left_shoulder = landmarks[11]
    right_shoulder = landmarks[12]
    left_hip = landmarks[23]
    right_hip = landmarks[24]
    left_knee = landmarks[25]
    right_knee = landmarks[26]
    left_ankle = landmarks[27]
    right_ankle = landmarks[28]

    # 计算关键点可见度（visibility > 0.5 认为可靠）
    hips_visible = left_hip.visibility > 0.5 and right_hip.visibility > 0.5
    knees_visible = left_knee.visibility > 0.5 and right_knee.visibility > 0.5
    ankles_visible = left_ankle.visibility > 0.5 and right_ankle.visibility > 0.5
    lower_body_visible = knees_visible and ankles_visible

    # ===== 1. 判断站姿还是坐姿（膝关节角度） =====
    if lower_body_visible:
        left_knee_angle = calculate_angle(left_hip, left_knee, left_ankle)
        right_knee_angle = calculate_angle(right_hip, right_knee, right_ankle)
        avg_knee_angle = (left_knee_angle + right_knee_angle) / 2
        # 站姿：膝盖接近伸直（> 150°）；坐姿：膝盖弯曲（< 140°）
        is_standing = avg_knee_angle > 150
    else:
        # 拍不到下半身时，用髋部在图像中的位置估算
        hip_y = (left_hip.y + right_hip.y) / 2
        # 髋部在图像下半部分 → 可能是坐姿；上半部分 → 可能是站姿
        is_standing = hip_y < 0.55

    posture_type = "站姿" if is_standing else "坐姿"

    # ===== 2. 身体前倾：躯干倾斜角度 =====
    shoulder_mid_x = (left_shoulder.x + right_shoulder.x) / 2
    shoulder_mid_y = (left_shoulder.y + right_shoulder.y) / 2
    hip_mid_x = (left_hip.x + right_hip.x) / 2
    hip_mid_y = (left_hip.y + right_hip.y) / 2

    torso_dx = shoulder_mid_x - hip_mid_x
    torso_dy = shoulder_mid_y - hip_mid_y
    # 躯干与垂直线的偏离角度
    torso_angle = abs(np.degrees(np.arctan2(torso_dx, abs(torso_dy) + 1e-8)))

    # ===== 3. 低头：鼻子相对于肩膀的位置 =====
    nose_to_shoulder_y = shoulder_mid_y - nose.y
    # > 0 鼻子在肩膀上方（正常），< 0 鼻子在肩膀下方（低头）

    # ===== 汇总结果 =====
    issues = []

    if torso_angle > 20:
        if is_standing:
            issues.append("驼背")        # 站姿时躯干倾斜 → 驼背
        else:
            issues.append("趴桌")        # 坐姿时躯干倾斜 → 趴桌/前倾

    if nose_to_shoulder_y < 0.02:
        issues.append("低头")

    if not issues:
        return f"{posture_type}端正"
    else:
        return f"{posture_type}{'、'.join(issues)}"

# ==================== 原有接口 ====================

@app.get("/")
def read_root():
    return {"message": "宿智云 API 运行成功！欢迎使用宿舍健康治理平台。"}

@app.get("/api/latest")
def get_latest():
    """获取最新一条环境数据"""
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT temperature_in, humidity_in, temperature_out, humidity_out,"
                " co2, tvoc, hcho, light, human_presence, time, pose, image_url "
                "FROM sensor_data ORDER BY time DESC LIMIT 1"
            )
            row = cursor.fetchone()
            if row is None:
                return {"error": "暂无数据，请等待传感器上报"}
            return {
                "temperature_in": row[0],
                "humidity_in": row[1],
                "temperature_out": row[2],
                "humidity_out": row[3],
                "co2": row[4],
                "tvoc": row[5],
                "hcho": row[6],
                "light": row[7],
                "human_presence": row[8],
                "time": row[9].strftime("%Y-%m-%d %H:%M:%S"),
                "pose": row[10],
                "image_url": row[11],
            }
    finally:
        conn.close()

@app.get("/api/history")
def get_history(limit: int = 10):
    """获取历史数据列表，默认返回10条"""
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT temperature_in, humidity_in, temperature_out, humidity_out,"
                " co2, tvoc, hcho, light, human_presence, time, pose, image_url "
                "FROM sensor_data ORDER BY time DESC LIMIT %s",
                (limit,)
            )
            rows = cursor.fetchall()
            return [
                {
                    "temperature_in": row[0],
                    "humidity_in": row[1],
                    "temperature_out": row[2],
                    "humidity_out": row[3],
                    "co2": row[4],
                    "tvoc": row[5],
                    "hcho": row[6],
                    "light": row[7],
                    "human_presence": row[8],
                    "time": row[9].strftime("%Y-%m-%d %H:%M:%S"),
                    "pose": row[10],
                    "image_url": row[11],
                }
                for row in rows
            ]
    finally:
        conn.close()

@app.get("/api/summary")
def get_summary():
    """获取当前宿舍状态摘要"""
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT temperature_in, humidity_in, temperature_out, humidity_out,"
                " co2, tvoc, hcho, light, human_presence, time, pose, image_url "
                "FROM sensor_data ORDER BY time DESC LIMIT 1"
            )
            row = cursor.fetchone()
            if row is None:
                return {"error": "暂无数据"}
            status = "有人" if row[9] == "yes" else "无人"
            return {
                "temperature_in": row[0],
                "humidity_in": row[1],
                "temperature_out": row[2],
                "humidity_out": row[3],
                "co2": row[4],
                "tvoc": row[5],
                "hcho": row[6],
                "light": row[7],
                "human_presence": row[8],
                "status": status,
                "updated_at": row[9].strftime("%Y-%m-%d %H:%M:%S"),
                "pose": row[10],
                "image_url": row[11],
            }
    finally:
        conn.close()

# ==================== 新增接口1：接收传感器数据上报 ====================

@app.post("/api/upload_sensor")
async def upload_sensor(data: SensorData):
    """
    ESP32 上报传感器数据
    """
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            sql = """
                INSERT INTO sensor_data
                (temperature_in, humidity_in, temperature_out, humidity_out, co2, tvoc, hcho, light, time)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NOW())
            """
            cursor.execute(sql, (
                data.temperature_in,
                data.humidity_in,
                data.temperature_out,
                data.humidity_out,
                data.co2,
                data.tvoc,
                data.hcho,
                data.light
            ))
            conn.commit()
            return {"status": "success", "message": "数据上报成功"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"数据库写入失败: {str(e)}")
    finally:
        conn.close()

# ==================== 新增接口2：上传图片（仅存储） ====================

MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB
ALLOWED_CONTENT_TYPES = ['image/jpeg', 'image/jpg', 'image/png', 'image/webp']

@app.post("/api/upload_image")
async def upload_image(file: UploadFile = File(...)):
    """
    ESP32 上传图片，仅保存到本地，返回访问 URL
    """
    if file.content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(status_code=400, detail="不支持的文件格式")

    content = await file.read()
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(status_code=400, detail="文件过大")

    # 生成唯一文件名
    file_extension = file.filename.split('.')[-1].lower()
    file_name = f"{uuid.uuid4()}.{file_extension}"
    file_path = os.path.join("images", file_name)

    with open(file_path, "wb") as f:
        f.write(content)

    cleanup_old_images()

    image_url = f"{BASE_URL}/images/{file_name}"
    return {
        "status": "success",
        "image_url": image_url,
        "filename": file_name
    }

# ==================== 新增接口3：上传图片并进行姿势检测 ====================

@app.post("/api/detect_pose")
async def detect_pose(file: UploadFile = File(...)):
    """
    ESP32 上传图片，用 MediaPipe 检测人体姿态，返回姿态结果和标注图
    """
    if file.content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(status_code=400, detail="不支持的文件格式")

    content = await file.read()
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(status_code=400, detail="文件过大")

    # 转换为 OpenCV 图像
    nparr = np.frombuffer(content, np.uint8)
    img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
    if img is None:
        raise HTTPException(status_code=400, detail="无法解析图片")

    # BGR -> RGB（MediaPipe 需要 RGB）
    img_rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)

    # 转换为 MediaPipe Image 对象
    mp_image = Image(image_format=ImageFormat.SRGB, data=img_rgb)

    # 调用 MediaPipe Tasks API
    result = pose_landmarker.detect(mp_image)

    if not result.pose_landmarks:
        # 未检测到人体 → 更新数据库 human_presence = "no"
        conn = get_db_connection()
        try:
            with conn.cursor() as cursor:
                cursor.execute("SELECT id FROM sensor_data ORDER BY id DESC LIMIT 1")
                row = cursor.fetchone()
                if row:
                    cursor.execute(
                        "UPDATE sensor_data SET human_presence='no' WHERE id=%s",
                        (row[0],)
                    )
                else:
                    cursor.execute(
                        "INSERT INTO sensor_data (human_presence, time) VALUES ('no', NOW())"
                    )
                conn.commit()
        finally:
            conn.close()
        return {
            "status": "no_pose",
            "message": "未检测到人体，请确保图片中有完整的人体"
        }

    # 取第一个检测到的人体
    landmarks = result.pose_landmarks[0]
    pose_result = analyze_pose(landmarks)

    # 绘制骨架并保存标注图
    annotated_img = cv2.cvtColor(img_rgb.copy(), cv2.COLOR_RGB2BGR)
    draw_landmarks(annotated_img, landmarks, POSE_CONNECTIONS)
    file_name = f"pose_{uuid.uuid4()}.jpg"
    file_path = os.path.join("images", file_name)
    cv2.imwrite(file_path, annotated_img)

    cleanup_old_images()

    image_url = f"{BASE_URL}/images/{file_name}"

    # 将姿态结果写入数据库：更新最新一条记录，若无记录则插入
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT id FROM sensor_data ORDER BY id DESC LIMIT 1")
            row = cursor.fetchone()
            if row:
                cursor.execute(
                    "UPDATE sensor_data SET pose=%s, image_url=%s, human_presence='yes' WHERE id=%s",
                    (pose_result, image_url, row[0])
                )
            else:
                cursor.execute(
                    "INSERT INTO sensor_data (pose, image_url, human_presence, time) VALUES (%s, %s, 'yes', NOW())",
                    (pose_result, image_url)
                )
            conn.commit()
    finally:
        conn.close()

    return {
        "status": "success",
        "pose": pose_result,
        "image_url": image_url,
        "landmarks_count": len(landmarks)
    }

# ==================== 下行控制：前端 → 服务器 → ESP32 ====================

class CommandRequest(BaseModel):
    device: str      # 设备名：light / window
    command: str     # 指令：on / off / set_brightness / open / close
    value: Optional[str] = None  # 参数（如亮度值 80）


@app.post("/api/command")
def send_command(cmd: CommandRequest):
    """前端发送下行指令，存入数据库等待 ESP32 轮询"""
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                "INSERT INTO device_commands (device, command, value, status) "
                "VALUES (%s, %s, %s, 'pending')",
                (cmd.device, cmd.command, cmd.value)
            )
            conn.commit()
            return {"status": "success", "message": f"指令已下发到 {cmd.device}: {cmd.command}"}
    finally:
        conn.close()


@app.get("/api/command/pending")
def get_pending_command():
    """ESP32 轮询：获取最旧的一条待执行指令"""
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT id, device, command, value, created_at "
                "FROM device_commands WHERE status='pending' "
                "ORDER BY id ASC LIMIT 1"
            )
            row = cursor.fetchone()
            if row is None:
                return {"status": "empty", "message": "暂无待执行指令"}
            return {
                "status": "success",
                "id": row[0],
                "device": row[1],
                "command": row[2],
                "value": row[3],
                "created_at": row[4].strftime("%Y-%m-%d %H:%M:%S")
            }
    finally:
        conn.close()


@app.post("/api/command/ack/{cmd_id}")
def ack_command(cmd_id: int):
    """ESP32 确认指令已执行"""
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                "UPDATE device_commands SET status='executed', executed_at=NOW() "
                "WHERE id=%s AND status='pending'",
                (cmd_id,)
            )
            conn.commit()
            if cursor.rowcount == 0:
                raise HTTPException(status_code=404, detail="指令不存在或已执行")
            return {"status": "success", "message": f"指令 {cmd_id} 已确认执行"}
    finally:
        conn.close()