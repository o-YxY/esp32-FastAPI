"""Update suzhiyun.html to connect to real backend API."""
import re

with open(r"d:\Study\ESP\suzhiyun.html", "r", encoding="utf-8") as f:
    content = f.read()

# ===== 1. Replace global state section =====
old_state = """    /* ========== 全局状态 ========== */
    let currentUser = null;
    let windowOpen  = true;      // 窗户默认开启
    let brightness  = 65;        // 亮度默认值
    let postureState = 'normal'; // normal | sedentary | head_down | no_person
    let sedentaryTimer = 0;      // 久坐累计秒数
    let postureTimers = {};      // 不同场景的计时器
    let notificationHistory = [];// 历史通知记录
    let intervalHandles = [];    // 收集所有定时器便于清理"""

new_state = """    /* ========== 后端 API 配置 ========== */
    const SERVER_URL = 'http://172.27.100.155:8000';  // 与 FastAPI 后端 config.json 保持一致

    /* ========== 全局状态 ========== */
    let currentUser = null;
    let windowOpen  = true;      // 窗户默认开启
    let brightness  = 65;        // 亮度默认值
    let notificationHistory = [];// 历史通知记录
    let intervalHandles = [];    // 收集所有定时器便于清理
    let lastPose = null;         // 上次姿态结果（用于去重提醒）
    let lastAlertKey = '';       // 上次提醒的类型键"""

if old_state not in content:
    print("ERROR: old_state not found!")
    # Try to find what's actually there
    idx = content.find("全局状态")
    if idx >= 0:
        print("Found at index", idx)
        print(repr(content[idx:idx+400]))
    exit(1)

content = content.replace(old_state, new_state, 1)
print("1. Global state replaced OK")

# ===== 2. Replace simulateEnvData block =====
# We need to find and replace the entire simulate section
# Start marker
start_marker = "    /* ========== 环境数据模拟 ========== */"
end_marker = "    function updateBrightness(val){\n        const bv = $('#brightVal'); if(!bv) return;\n        const bp = $('#brightPct');\n        bv.textContent = val+'%';\n        bp.textContent = val+'%';\n    }"

idx_start = content.find(start_marker)
idx_end = content.find(end_marker)

if idx_start < 0:
    print("ERROR: start_marker not found!")
    exit(1)
if idx_end < 0:
    print("ERROR: end_marker not found!")
    exit(1)

old_sim = content[idx_start:idx_end + len(end_marker)]

new_sim = """    /* ========== 后端 API 数据拉取 ========== */
    async function fetchLatestData(){
        try {
            const res = await fetch(SERVER_URL + '/api/latest');
            if(!res.ok) throw new Error('HTTP '+res.status);
            const data = await res.json();
            if(data.error) return;

            updateAirQuality(data.air_quality);
            updateTemperature(data.temperature, data.humidity);
            updateBrightnessFromRaw(data.light);
            updatePoseFromData(data);
            updateHumanPresence(data.human_presence);
            updateTimestamp(data.time);
        } catch(e){
            console.warn('API 请求失败:', e.message);
        }
    }

    /** 更新空气质量卡片（后端 air_quality 为整数，数值越小越好） */
    function updateAirQuality(aq){
        const badgeEl = $('#airBadge'); if(!badgeEl) return;
        const co2El = $('#co2Val'); if(!co2El) return;
        const hchoEl = $('#hchoVal'); if(!hchoEl) return;

        co2El.innerHTML = aq+'<span class="unit"> AQI</span>';
        hchoEl.innerHTML = (aq/1000).toFixed(2)+'<span class="unit"> 指数</span>';

        let quality, badgeText, badgeClass;
        if(aq < 300){
            quality='good'; badgeText='良好'; badgeClass='quality-good';
        } else if(aq < 600){
            quality='warn'; badgeText='⚠ 偏高'; badgeClass='quality-warn';
        } else {
            quality='bad'; badgeText='⚠ 超标'; badgeClass='quality-bad';
        }
        badgeEl.textContent = badgeText;
        badgeEl.className = 'quality-badge '+badgeClass;

        if(quality === 'bad'){
            addNotification('danger','空气质量超标','AQI '+aq+' — 请开窗通风！');
        }
    }

    /** 更新温湿度卡片 */
    function updateTemperature(temp, humid){
        const tempEl = $('#tempVal'); if(!tempEl) return;
        const humidEl = $('#humidVal');
        tempEl.innerHTML = temp+'<span class="unit">℃</span>';
        humidEl.innerHTML = humid+'<span class="unit">%</span>';

        if(temp > 30) addNotification('warn','温度偏高',`当前室温 ${temp}℃，请开空调降温。`);
        else if(temp < 15) addNotification('warn','温度偏低',`当前室温 ${temp}℃，请注意保暖。`);
        if(humid > 75) addNotification('warn','湿度过高',`当前湿度 ${humid}%，注意防潮。`);
    }

    /** 更新亮度（raw 为传感器原始值，归一化到 0-100%） */
    function updateBrightnessFromRaw(raw){
        const pct = Math.min(100, Math.max(0, Math.round(raw / 10)));
        updateBrightness(pct);
        const slider = $('#brightSlider'); if(slider) slider.value = pct;
    }

    function updateBrightness(val){
        const bv = $('#brightVal'); if(!bv) return;
        const bp = $('#brightPct');
        bv.textContent = val+'%';
        bp.textContent = val+'%';
    }

    /** 更新时间戳 */
    function updateTimestamp(t){
        const el = $('#thTime'); if(el) el.textContent = '更新于 '+t;
    }

    /** 更新人体存在状态 */
    let _lastNoPersonTs = 0;
    function updateHumanPresence(presence){
        if(presence === 0){
            const ts = Date.now();
            if(ts - _lastNoPersonTs > 300000){  // 5分钟内不重复提醒
                _lastNoPersonTs = ts;
                addNotification('info','无人提醒','检测不到人体，请记得关灯关窗。');
            }
        }
    }

    /** 从后端数据更新姿态 UI */
    function updatePoseFromData(data){
        const pose = data.pose;
        const imageUrl = data.image_url;
        if(!pose) return;

        // 更新摄像头预览为实际标注图
        if(imageUrl){
            const camDiv = $('#cameraPreview');
            if(camDiv){
                camDiv.innerHTML = '<img src=\"'+imageUrl+'\" style=\"width:100%;height:100%;object-fit:cover;border-radius:var(--radius-sm)\" onerror=\"this.parentElement.innerHTML=\\'<div class=\\\"placeholder\\\"><span class=\\\"icon\\\">📸</span><span>等待摄像头画面</span></div>\\'\">';
            }
        }

        // 更新姿态标签
        const tag = $('#postureTag'); if(tag) tag.textContent = pose;
        const scenes = $('#postureScenarios'); if(!scenes) return;

        const hasIssue = pose !== '站姿端正' && pose !== '坐姿端正';
        scenes.innerHTML =
            '<div class=\"posture-scenario\"><span class=\"dot\"></span> AI 姿态：'+pose+'</div>'+
            '<div class=\"posture-scenario\"><span class=\"dot\"></span> 人体存在：'+(data.human_presence===1?'有人':'无人')+'</div>'+
            '<div class=\"posture-scenario\"><span class=\"dot\"></span> 上次更新：'+(data.time||'—')+'</div>';

        // 姿态异常提醒（去重）
        if(hasIssue && lastPose !== pose){
            lastPose = pose;
            addNotification('warn','姿态提醒','AI 检测到：'+pose+'，请注意调整！');
        }
        if(!hasIssue) lastPose = null;
    }

    /** 上传图片进行姿态检测 */
    async function uploadPoseImage(file){
        const formData = new FormData();
        formData.append('file', file);
        try {
            const res = await fetch(SERVER_URL + '/api/detect_pose', {method:'POST',body:formData});
            const result = await res.json();
            if(result.status === 'success'){
                addNotification('info','姿态检测完成','结果：'+result.pose);
                setTimeout(fetchLatestData, 500);
            } else {
                addNotification('warn','姿态检测',result.message||'未检测到人体');
            }
        } catch(e){
            addNotification('danger','上传失败','无法连接服务器，请检查网络。');
        }
    }"""

content = content.replace(old_sim, new_sim, 1)
print("2. Env data section replaced OK")

# ===== 3. Replace simulatePosture =====
old_posture = """    /* ========== AI 姿态模拟 ========== */
    /**
     * 模拟 AI 摄像头人体姿态检测
     * 随机触发三种场景的提醒
     */
    function simulatePosture(){
        const scenarios = ['normal','sedentary','head_down','no_person'];
        // 加权随机：大部分时间正常
        const weights = [0.55,0.20,0.15,0.10];
        const r = Math.random();
        let acc = 0, selected = 'normal';
        for(let i=0;i<scenarios.length;i++){acc+=weights[i];if(r<=acc){selected=scenarios[i];break}}

        postureState = selected;
        updatePostureUI();

        // 根据状态触发提醒（防抖：同状态 2 分钟内不重复）
        const nowTs = Date.now();
        if(!postureTimers[selected] || nowTs - postureTimers[selected] > 120000){
            postureTimers[selected] = nowTs;
            switch(selected){
                case 'sedentary':
                    addNotification('warn','久坐提醒',
                        '检测到长时间久坐不动，建议起身活动 5 分钟，放松腰背。');
                    break;
                case 'head_down':
                    addNotification('danger','姿态预警',
                        '检测到长期低头趴桌姿势，请调整坐姿，保护颈椎健康！');
                    break;
                case 'no_person':
                    addNotification('info','无人提醒',
                        '检测不到人体存在，请记得关闭灯光、关好窗户。');
                    break;
                default: break;
            }
        }
    }

    function updatePostureUI(){
        const tag = $('#postureTag'); if(!tag) return;
        const scenes = $('#postureScenarios'); if(!scenes) return;

        const labels = {
            normal:    '坐姿正常',
            sedentary: '⚠ 久坐不动',
            head_down: '⚠ 低头趴桌',
            no_person: '⊗ 无人'
        };
        tag.textContent = labels[postureState]||'—';

        scenes.innerHTML = `
            <div class="posture-scenario"><span class="dot"></span> 坐姿监测：${postureState==='sedentary'?'⚠ 久坐中':'正常'}</div>
            <div class="posture-scenario"><span class="dot"></span> 低头趴桌检测：${postureState==='head_down'?'⚠ 检测到低头':'正常'}</div>
            <div class="posture-scenario"><span class="dot"></span> 人体存在检测：${postureState==='no_person'?'⊗ 无人':'有人'}</div>
        `;
    }"""

new_posture = """    /* ========== AI 姿态（由后端 API 提供） ========== */
    // 姿态数据从 /api/latest 的 pose / image_url 字段获取
    // 在 fetchLatestData() 中调用 updatePoseFromData() 处理

    /** 点击摄像头区域触发图片上传（手动检测姿态） */
    function triggerPoseUpload(){
        const input = document.createElement('input');
        input.type = 'file';
        input.accept = 'image/jpeg,image/png,image/webp';
        input.onchange = function(e){
            const file = e.target.files[0];
            if(file) uploadPoseImage(file);
        };
        input.click();
    }"""

if old_posture in content:
    content = content.replace(old_posture, new_posture, 1)
    print("3. Posture section replaced OK")
else:
    print("WARNING: old_posture not found, trying partial match...")
    # Try to find it
    idx = content.find("AI 姿态模拟")
    if idx >= 0:
        print("  Found at index", idx)
    else:
        print("  Not found at all")

# ===== 4. Replace start/stop simulation =====
old_start = """    /* ========== 模拟数据定时器管理 ========== */
    function startSimulation(){
        stopSimulation(); // 防止重复启动
        // 环境数据每 3 秒刷新
        intervalHandles.push(setInterval(simulateEnvData,3000));
        // 姿态检测每 15 秒模拟一次
        intervalHandles.push(setInterval(simulatePosture,15000));
        // 窗户提醒每分钟检查一次
        intervalHandles.push(setInterval(updateWindowStatus,60000));
        // 立即执行首轮
        simulateEnvData();
        simulatePosture();
    }

    function stopSimulation(){
        intervalHandles.forEach(clearInterval);
        intervalHandles = [];
    }"""

new_start = """    /* ========== 定时器管理：轮询后端 API ========== */
    function startSimulation(){
        stopSimulation(); // 防止重复启动
        // 每 3 秒拉取最新传感器数据（含姿态）
        intervalHandles.push(setInterval(fetchLatestData, 3000));
        // 窗户提醒每分钟检查一次
        intervalHandles.push(setInterval(updateWindowStatus, 60000));
        // 立即执行首轮
        fetchLatestData();
    }

    function stopSimulation(){
        intervalHandles.forEach(clearInterval);
        intervalHandles = [];
    }"""

if old_start in content:
    content = content.replace(old_start, new_start, 1)
    print("4. Start/stop simulation replaced OK")
else:
    print("WARNING: old_start not found!")

# ===== 5. Remove rand/randInt utility functions =====
old_utils = "    function now(){const d=new Date();return d.toLocaleTimeString('zh-CN',{hour12:false})}\n    function rand(min,max){return Math.round((Math.random()*(max-min)+min)*10)/10}\n    function randInt(min,max){return Math.floor(Math.random()*(max-min+1))+min}"
new_utils = "    function now(){const d=new Date();return d.toLocaleTimeString('zh-CN',{hour12:false})}"
if old_utils in content:
    content = content.replace(old_utils, new_utils, 1)
    print("5. Rand utils removed OK")

# ===== 6. Add click handler to camera preview =====
content = content.replace(
    'camera-preview" id="cameraPreview"',
    'camera-preview" id="cameraPreview" onclick="triggerPoseUpload()" style="cursor:pointer" title="点击上传图片进行姿态检测"'
)
print("6. Camera click handler added OK")

# ===== 7. Update console log message =====
content = content.replace(
    "console.log('📋 所有数据均为前端模拟，后期可替换为后端 API 接入。');",
    "console.log('🔗 后端 API: '+SERVER_URL);\n    console.log('📡 实时数据已接入后端，每3秒自动刷新。');"
)
print("7. Console log updated OK")

# ===== Write back =====
with open(r"d:\Study\ESP\suzhiyun_new.html", "w", encoding="utf-8") as f:
    f.write(content)

print("\n=== All done! Frontend now connected to backend at", "http://172.27.100.155:8000", "===")
