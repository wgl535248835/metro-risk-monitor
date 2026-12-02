# -*- coding: utf-8 -*-
"""
数据库初始化与模拟数据生成

项目：地铁5号线运营风险监测预警平台（模拟项目）
说明：站点信息为成都地铁5号线真实站点；监测数据、告警及工单均为程序生成的模拟数据。

运行：python db.py   （生成/重建 data/metro.db）
"""
import os
import random
import sqlite3
from datetime import datetime, timedelta

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "metro.db")

# ---------------- 线路与站点（成都地铁5号线，共41站） ----------------
STATIONS = [
    ("华桂路", []), ("柏水场", []), ("廖家湾", []), ("北部商贸城", []),
    ("幸福桥", []), ("九道堰", []), ("杜家碾", ["S11"]), ("大丰", []),
    ("石犀公园", []), ("皇花园", []), ("陆家桥", []), ("泉水路", []),
    ("洞子口", ["27"]), ("福宁路", []), ("五块石", []), ("赛云台", []),
    ("北站西二路", ["7"]), ("西北桥", ["6"]), ("花牌坊", []), ("抚琴", []),
    ("中医大·省医院", ["2", "4"]), ("青羊宫", ["13"]), ("省骨科医院", ["17"]),
    ("高升桥", ["3", "10"]), ("科园", []), ("九兴大道", ["8"]), ("神仙树", ["7"]),
    ("石羊立交", []), ("市一医院", ["30"]), ("交子大道", []), ("锦城大道", ["9"]),
    ("锦城湖", []), ("大源", []), ("民乐", []), ("骑龙", []), ("警官学院", []),
    ("二江寺", []), ("南湖立交", []), ("怡心湖", ["19"]), ("龙马路", []),
    ("回龙", ["6"]),
]

# 重点站：客流量大或换乘，监测点更密
KEY_STATIONS = {
    "北部商贸城", "大丰", "五块石", "中医大·省医院", "高升桥",
    "神仙树", "市一医院", "锦城大道", "大源", "回龙", "北站西二路",
}

# 监测点类型模板：类型、命名、单位、预警阈值、报警阈值、权重
POINT_TYPES = [
    ("积水", "出入口积水水位", "mm", 30, 60),
    ("客流", "站台客流密度", "人/㎡", 3.5, 5.0),
    ("温度", "变电所设备温度", "℃", 45, 60),
    ("异物", "区间异物入侵", "次/班", 10, 15),
    ("结构", "隧道结构位移", "mm", 5, 10),
]

# 预警等级：3=严重(红) 2=较重(橙) 1=一般(黄)
LEVEL_NAME = {3: "严重", 2: "较重", 1: "一般"}

# 处置责任部门
DEPTS = ["车站值班室", "工务车间", "机电车间", "通号车间", "客运部", "安保部"]
# 处置时限（小时）
DEADLINE_HOURS = {3: 2, 2: 8, 1: 24}

# 显示设置：只放“看得多看得少”这类参数，业务规则（阈值、时限）不开放修改
SETTINGS_DEFAULTS = [
    ("trend_days", "14"),      # 总览趋势图统计天数
    ("latest_count", "8"),     # 总览“最新告警”显示条数
    ("page_size", "10"),       # 告警/工单/日志列表每页条数
    ("sim_interval", "30"),    # 实时模拟器生成间隔（秒）
]
SETTINGS_OPTIONS = {
    "trend_days": [7, 14, 30],
    "latest_count": [5, 8, 15],
    "page_size": [10, 20, 50],
    "sim_interval": [10, 30, 60],
}
SETTINGS_LABELS = {
    "trend_days": "趋势图天数",
    "latest_count": "最新告警条数",
    "page_size": "列表每页条数",
    "sim_interval": "模拟生成间隔",
}

# 告警文案模板
ALARM_MSG = {
    "积水": [
        "水位持续上涨，已超过预警值，需现场核查排水设施",
        "短时强降雨导致出入口积水，存在乘客滑倒风险",
        "排水泵组启动后水位未回落，疑似泵组故障",
    ],
    "客流": [
        "站台客流密度超阈值，上下客对冲明显，需启动限流",
        "早高峰进站客流激增，站厅排队已溢出出入口",
        "大客流叠加设备故障，站台滞留人数持续上升",
    ],
    "温度": [
        "设备运行温度异常升高，疑似散热风扇失效",
        "机房环境温度持续偏高，需核查空调运行状态",
        "温度越限且持续，存在设备保护动作风险",
    ],
    "异物": [
        "区间检测到异物入侵，需立即派员现场确认",
        "隧道内出现飘浮物，影响行车安全",
        "区间结构上方有外部坠物，需封锁核查",
    ],
    "结构": [
        "结构位移监测值超预警，需加密观测",
        "沉降速率异常，建议开展专项检测",
        "位移累计值接近报警线，需组织专家研判",
    ],
}

DISPOSE_NOTE = {
    "积水": ["已启动排水泵组，清理排水沟杂物，水位回落至预警线以下", "现场增设防滑垫与警示标识，安排人员值守"],
    "客流": ["已启动站厅限流，加派站务人员疏导，客流恢复正常", "开启备用出入口分流，广播引导乘客错峰出行"],
    "温度": ["已更换散热风扇并清理滤网，温度恢复正常区间", "临时加开备用空调，设备运行温度回落"],
    "异物": ["已现场清除异物并复核区间，确认无遗留物", "已封锁区间完成排查，异物清除，恢复行车"],
    "结构": ["已加密观测频次，位移值趋于稳定，转入日常监测", "组织专项检测，确认位移由季节性因素引起"],
}


def _ts(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def create_schema(conn):
    conn.executescript(
        """
        DROP TABLE IF EXISTS audit_log;
        DROP TABLE IF EXISTS users;
        DROP TABLE IF EXISTS settings;
        DROP TABLE IF EXISTS disposal_log;
        DROP TABLE IF EXISTS work_order;
        DROP TABLE IF EXISTS alarm;
        DROP TABLE IF EXISTS monitor_point;
        DROP TABLE IF EXISTS station;
        DROP TABLE IF EXISTS line;

        CREATE TABLE line (
            id INTEGER PRIMARY KEY,
            code TEXT, name TEXT,
            start_station TEXT, end_station TEXT,
            open_time TEXT, close_time TEXT
        );

        CREATE TABLE station (
            id INTEGER PRIMARY KEY,
            line_id INTEGER,
            name TEXT,
            seq INTEGER,
            is_transfer INTEGER,      -- 0/1
            transfer_lines TEXT,      -- 可换乘线路，逗号分隔
            is_key INTEGER             -- 是否重点站
        );

        CREATE TABLE monitor_point (
            id INTEGER PRIMARY KEY,
            code TEXT UNIQUE,
            station_id INTEGER,
            type TEXT,
            name TEXT,
            unit TEXT,
            warn_threshold REAL,
            alarm_threshold REAL,
            status TEXT               -- 在线/离线
        );

        CREATE TABLE alarm (
            id INTEGER PRIMARY KEY,
            alarm_no TEXT UNIQUE,
            point_id INTEGER,
            level INTEGER,            -- 1/2/3
            value REAL,
            message TEXT,
            created_at TEXT,
            status TEXT,              -- 待派发/处置中/待复核/已结案
            source TEXT DEFAULT 'auto',      -- auto=系统监测自动告警  manual=人工上报
            reporter TEXT,                   -- 上报人（人工上报时必填）
            reporter_post TEXT               -- 上报岗位，如“站务员”“值班员”
        );

        CREATE TABLE work_order (
            id INTEGER PRIMARY KEY,
            order_no TEXT UNIQUE,
            alarm_id INTEGER,
            dept TEXT,
            priority TEXT,            -- 紧急/高/中
            status TEXT,              -- 处置中/待复核/已结案
            created_at TEXT,
            deadline TEXT,
            closed_at TEXT,
            close_result TEXT
        );

        CREATE TABLE disposal_log (
            id INTEGER PRIMARY KEY,
            work_order_id INTEGER,
            action TEXT,
            operator TEXT,
            note TEXT,
            created_at TEXT
        );

        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY,
            actor TEXT,             -- 谁做的
            act TEXT,               -- 做了什么（新增/修改/撤销/派单/处置/结案/开关模拟）
            target TEXT,            -- 对哪条记录做的
            detail TEXT,            -- 变更摘要
            created_at TEXT
        );

        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,   -- 设置项，如 trend_days
            value TEXT              -- 取值（存文本，读取时按白名单校验成数字）
        );

        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            username TEXT UNIQUE,      -- 登录名
            salt TEXT,                 -- 盐（十六进制）
            pwd_hash TEXT,             -- PBKDF2-SHA256 派生值（十六进制）
            role TEXT DEFAULT 'admin', -- admin / viewer
            created_at TEXT,
            last_login TEXT
        );

        CREATE INDEX idx_alarm_point ON alarm(point_id);
        CREATE INDEX idx_alarm_time ON alarm(created_at);
        CREATE INDEX idx_order_alarm ON work_order(alarm_id);
        """
    )


def seed(conn):
    rnd = random.Random(20261201)
    now = datetime.now().replace(microsecond=0)

    # 线路
    conn.execute(
        "INSERT INTO line(id,code,name,start_station,end_station,open_time,close_time) VALUES (1,'05','5号线','华桂路','回龙','06:10','22:50')"
    )

    # 显示设置的初始值（与 SETTINGS_DEFAULTS 一致）
    conn.executemany("INSERT INTO settings(key,value) VALUES (?,?)", SETTINGS_DEFAULTS)

    # 站点
    for i, (name, transfers) in enumerate(STATIONS, start=1):
        conn.execute(
            "INSERT INTO station(line_id,name,seq,is_transfer,transfer_lines,is_key) VALUES (1,?,?,?,?,?)",
            (name, i, 1 if transfers else 0, ",".join(transfers), 1 if name in KEY_STATIONS else 0),
        )

    # 监测点
    pid = 1
    for i, (sname, transfers) in enumerate(STATIONS, start=1):
        types = ["积水", "客流"]
        if transfers:
            types += ["温度", "异物"]
        if sname in KEY_STATIONS:
            types += ["温度", "结构"]
        types = list(dict.fromkeys(types))   # 去重，避免重复生成监测点编码
        for t in types:
            tpl = next(p for p in POINT_TYPES if p[0] == t)
            code = "M5-%02d-%s" % (i, {"积水": "PS", "客流": "KL", "温度": "TP", "异物": "WY", "结构": "JG"}[t])
            conn.execute(
                "INSERT INTO monitor_point(code,station_id,type,name,unit,warn_threshold,alarm_threshold,status) VALUES (?,?,?,?,?,?,?,?)",
                (code, i, tpl[0], "%s-%s" % (sname, tpl[1]), tpl[2], tpl[3], tpl[4],
                 "离线" if rnd.random() < 0.04 else "在线"),
            )
            pid += 1

    points = conn.execute("SELECT p.id,p.type,p.station_id,p.warn_threshold,p.alarm_threshold,s.name FROM monitor_point p JOIN station s ON s.id=p.station_id").fetchall()

    # 告警与工单：近60天
    alarm_no = 0
    order_no = 0
    rain_days = {3, 11, 19, 27, 38, 49}   # 降雨日（相对60天前）
    for day in range(59, -1, -1):
        d = now - timedelta(days=day)
        is_rain = (59 - day) in rain_days
        base = 3
        if d.weekday() < 5:
            base += 1
        if is_rain:
            base += 9
        count = max(1, base + rnd.randint(-1, 2))
        if day == 0:                     # 今天截至当前的告警量，别显得一天才两三条
            count += 4

        for _ in range(count):
            # 降雨日偏向积水，重点站权重更高
            pool = points
            if is_rain:
                cand = [p for p in points if p[1] == "积水"]
                pool = cand + [p for p in points if p[1] != "积水"] * 2
            elif rnd.random() < 0.25:
                cand = [p for p in points if p[1] == "客流"]
                pool = cand + cand
            else:
                pool = points
            chosen = rnd.choice(pool)
            ptype = chosen[1]

            # 数值与等级
            warn, alarm_th = chosen[3], chosen[4]
            # 定级规则：≥报警值→严重(3)；≥预警值→较重(2)；达到预警值 90% 但没到预警→一般(1)
            # 一般级是“接近预警”的趋势提示，数值不会低于预警值的九成，避免出现“没超阈值也报警”的怪数据
            r = rnd.random()
            if r < 0.18:
                level, value = 3, alarm_th * rnd.uniform(1.02, 1.6)
            elif r < 0.55:
                level, value = 2, warn * rnd.uniform(1.03, 1.4)
                if value >= alarm_th:      # 别把“超报警值”判成二级
                    value = alarm_th * 0.98
            else:
                level, value = 1, warn * rnd.uniform(0.85, 0.96)
            if ptype == "异物":
                value = round(value)
            else:
                value = round(value, 1)

            if day == 0:      # 今天的告警只落在最近几小时，别出现“凌晨的告警还没人管”
                t = now - timedelta(minutes=rnd.randint(10, 300), seconds=rnd.randint(0, 59))
            else:
                t = d.replace(hour=rnd.randint(5, 22), minute=rnd.randint(0, 59), second=rnd.randint(0, 59))
            # 今天还没到的钟点不能出现“未来告警”，压回几十分钟前
            if t > now:
                t = now - timedelta(minutes=rnd.randint(5, 90))
            alarm_no += 1
            ao = "AL%s%04d" % (t.strftime("%Y%m%d"), alarm_no % 10000)

            age_h = (now - t).total_seconds() / 3600
            if age_h > 120:
                status = "已结案" if rnd.random() < 0.94 else "待复核"
            elif age_h > 48:
                st = rnd.random()
                status = "已结案" if st < 0.62 else ("处置中" if st < 0.88 else "待复核")
            elif age_h > 12:
                st = rnd.random()
                status = "已结案" if st < 0.35 else ("处置中" if st < 0.7 else ("待复核" if st < 0.85 else "待派发"))
            else:
                st = rnd.random()
                status = "已结案" if st < 0.2 else ("处置中" if st < 0.55 else ("待派发" if st < 0.8 else "待复核"))

            # 时限兜底：超过处置时限的告警，绝大多数都应该已经结案，约一成会“真超期”留在办，
            # 否则未结案工单会几乎全部超期（演示数据会显得像系统算错了）
            if status != "已结案" and age_h > DEADLINE_HOURS[level] and rnd.random() > 0.06:
                status = "已结案"

            msg = rnd.choice(ALARM_MSG[ptype])
            conn.execute(
                "INSERT INTO alarm(alarm_no,point_id,level,value,message,created_at,status) VALUES (?,?,?,?,?,?,?)",
                (ao, chosen[0], level, value, msg, _ts(t), status),
            )

            # 工单
            if status != "待派发":
                order_no += 1
                dept = DEPTS[0] if rnd.random() < 0.45 else rnd.choice(DEPTS[1:])
                priority = {3: "紧急", 2: "高", 1: "中"}[level]
                deadline = t + timedelta(hours=DEADLINE_HOURS[level])
                created = t + timedelta(minutes=rnd.randint(1, 20))
                if created > now:
                    created = now
                closed_at, result, dur = None, None, None
                if status == "已结案":
                    dur = rnd.uniform(0.3, 0.95) * DEADLINE_HOURS[level]
                    closed_at = created + timedelta(hours=dur)
                    if closed_at > now:            # 不能结案在未来
                        closed_at = now
                    result = "处置完成"
                ono = "WO%s%04d" % (created.strftime("%Y%m%d"), order_no % 10000)
                conn.execute(
                    "INSERT INTO work_order(order_no,alarm_id,dept,priority,status,created_at,deadline,closed_at,close_result) VALUES (?,?,?,?,?,?,?,?,?)",
                    (ono, alarm_no, dept, priority, "已结案" if status == "已结案" else ("处置中" if status == "处置中" else "待复核"),
                     _ts(created), _ts(deadline), _ts(closed_at) if closed_at else None, result),
                )

                # 处置流水
                logs = [
                    ("系统派单", "系统", "告警自动生成工单，按责任分工派发至%s" % dept, created),
                    ("签收", "值班员%s" % rnd.choice(["张", "李", "王", "陈", "刘"]), "已签收工单，安排人员现场核查", created + timedelta(minutes=rnd.randint(2, 15))),
                ]
                if status in ("待复核", "已结案"):
                    fed = created + timedelta(hours=rnd.uniform(0.5, 1.5) * DEADLINE_HOURS[level])
                    if closed_at and fed > closed_at:
                        fed = closed_at - timedelta(minutes=rnd.randint(2, 15))
                    if fed > now:
                        fed = now
                    logs.append(("处置反馈", "%s-检修班" % dept, rnd.choice(DISPOSE_NOTE[ptype]), fed))
                if status == "已结案":
                    logs.append(("复核结案", "调度中心", "现场复核通过，隐患消除，工单结案", closed_at))

                logs = [(a, o, n, min(ts, now)) for (a, o, n, ts) in logs]   # 流水时间不许超过当前时间
                conn.executemany(
                    "INSERT INTO disposal_log(work_order_id,action,operator,note,created_at) VALUES (?,?,?,?,?)",
                    [(order_no, a, o, n, _ts(ts)) for (a, o, n, ts) in logs],
                )

    conn.commit()


def migrate(conn, verbose=True):
    """给已存在的库补字段，不重建、不丢数据。

    旧版本的表只有自动告警，新增人工上报功能后需要 source / reporter / reporter_post 三列。
    """
    cols = [r[1] for r in conn.execute("PRAGMA table_info(alarm)").fetchall()]
    add = []
    if "source" not in cols:
        add.append(("source", "TEXT DEFAULT 'auto'"))
    if "reporter" not in cols:
        add.append(("reporter", "TEXT"))
    if "reporter_post" not in cols:
        add.append(("reporter_post", "TEXT"))
    for name, ddl in add:
        conn.execute("ALTER TABLE alarm ADD COLUMN %s %s" % (name, ddl))
    if add:
        conn.commit()
        if verbose:
            print("数据库已升级，新增字段：%s" % "、".join(n for n, _ in add))

    # 操作留痕表：老库也要能补上（CREATE IF NOT EXISTS 不影响已有数据）
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY,
            actor TEXT, act TEXT, target TEXT, detail TEXT, created_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_audit_time ON audit_log(created_at);
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY, value TEXT
        );
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            username TEXT UNIQUE, salt TEXT, pwd_hash TEXT,
            role TEXT DEFAULT 'admin', created_at TEXT, last_login TEXT
        );
    """)
    # 老库缺哪项设置就补默认值，已经改过的设置不动
    have = {r[0] for r in conn.execute("SELECT key FROM settings").fetchall()}
    for k, v in SETTINGS_DEFAULTS:
        if k not in have:
            conn.execute("INSERT INTO settings(key,value) VALUES (?,?)", (k, v))
    conn.commit()
    return len(add)


def init_db():
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    create_schema(conn)
    seed(conn)
    n_alarm = conn.execute("SELECT COUNT(*) FROM alarm").fetchone()[0]
    n_point = conn.execute("SELECT COUNT(*) FROM monitor_point").fetchone()[0]
    conn.close()
    print("数据库已生成：%s" % DB_PATH)
    print("监测点 %d 个，告警记录 %d 条" % (n_point, n_alarm))


if __name__ == "__main__":
    init_db()
