# -*- coding: utf-8 -*-
"""
地铁5号线运营风险监测预警平台（模拟项目）

后端：Python 标准库（http.server + sqlite3），零第三方依赖
前端：static/ 目录下的 HTML + JS + 手写 SVG 图表

启动：python app.py      然后浏览器打开 http://127.0.0.1:8000
"""
import csv
import hashlib
import hmac
import io
import json
import os
import random
import secrets
import sqlite3
import sys
import threading
import time
import urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from datetime import datetime, timedelta

# 嵌入式 Python（免安装版）默认不把脚本所在目录加进 sys.path，这里补上，保证 import db 可用
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import db

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RES_DIR = BASE_DIR
if getattr(sys, "frozen", False):
    # 打包后：静态资源在运行时解压目录，数据不能写进程序包
    RES_DIR = getattr(sys, "_MEIPASS", BASE_DIR)
    if sys.platform == "darwin":
        # macOS：App 包只读且可能被系统隔离，数据库放用户目录，卸载重装不丢
        BASE_DIR = os.path.join(os.path.expanduser("~"), "Library",
                                "Application Support", "MetroRisk")
    else:
        # Windows：绿色版，数据放在 exe 旁边（换电脑拷走整个文件夹即可）
        BASE_DIR = os.path.dirname(sys.executable)
STATIC_DIR = os.path.join(RES_DIR, "static")
DB_PATH = os.path.join(BASE_DIR, "data", "metro.db")
db.DATA_DIR = os.path.join(BASE_DIR, "data")
db.DB_PATH = DB_PATH
# 本机双击运行时监听 127.0.0.1；放到云上时用环境变量覆盖（云平台会注入 PORT，并要求监听 0.0.0.0）
HOST = os.environ.get("METRO_HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT") or os.environ.get("METRO_PORT") or 8000)

LEVEL_NAME = {3: "严重", 2: "较重", 1: "一般"}


# ---------------------------------------------------------------- 数据库访问
def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def rows(conn, sql, params=()):
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def one(conn, sql, params=()):
    r = conn.execute(sql, params).fetchone()
    return dict(r) if r else None


def log_audit(conn, actor, act, target, detail=""):
    """写一条操作留痕：谁、什么时候、对哪条记录、做了什么。

    政务类系统真正被审计的是“谁改了数据”，不是改得好不好看，
    所以每个写操作都必须落一条，和业务数据同一个事务提交。
    """
    conn.execute(
        "INSERT INTO audit_log(actor,act,target,detail,created_at) VALUES (?,?,?,?,?)",
        ((actor or "调度中心")[:20], act, (target or "")[:40], (detail or "")[:200],
         datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )


def api_audit(conn, q):
    """操作日志：按动作、关键字筛选，倒序分页"""
    page = max(1, int(q.get("page") or 1))
    size = max(1, min(60, int(q.get("size") or get_settings(conn)["page_size"])))
    where, p = [], []
    if q.get("act"):
        where.append("act=?"); p.append(q["act"])
    if q.get("kw"):
        kw = "%" + q["kw"].strip() + "%"
        where.append("(actor LIKE ? OR target LIKE ? OR detail LIKE ?)"); p += [kw] * 3
    sql_where = (" WHERE " + " AND ".join(where)) if where else ""
    total = one(conn, "SELECT COUNT(*) c FROM audit_log" + sql_where, p)["c"]
    items = rows(conn, "SELECT * FROM audit_log" + sql_where +
                 " ORDER BY id DESC LIMIT ? OFFSET ?", p + [size, (page - 1) * size])
    acts = [r["act"] for r in conn.execute(
        "SELECT DISTINCT act FROM audit_log ORDER BY act").fetchall()]
    return {"total": total, "page": page, "size": size, "items": items, "acts": acts}


def api_export_csv(conn, kind):
    """导出 CSV：告警台账 / 工单台账（带 BOM，Excel 双击不乱码）"""
    if kind == "orders":
        rs = rows(conn, """
            SELECT o.order_no, a.alarm_no, s.name AS station, o.dept, o.priority,
                   o.status, o.created_at, o.deadline, o.closed_at
            FROM work_order o
            JOIN alarm a ON a.id=o.alarm_id
            JOIN monitor_point p ON p.id=a.point_id
            JOIN station s ON s.id=p.station_id
            ORDER BY o.id DESC""")
        head = ["工单编号", "关联告警", "车站", "责任部门", "优先级",
                "状态", "创建时间", "处置时限", "结案时间"]
        body = [[r["order_no"], r["alarm_no"], r["station"], r["dept"], r["priority"],
                 r["status"], r["created_at"], r["deadline"], r["closed_at"] or "-"] for r in rs]
        name = "工单台账"
    else:
        rs = rows(conn, """
            SELECT a.alarm_no, a.created_at, s.name AS station, p.name AS point,
                   p.type, a.value, p.unit, a.level, a.status, a.source,
                   a.reporter, a.reporter_post
            FROM alarm a
            JOIN monitor_point p ON p.id=a.point_id
            JOIN station s ON s.id=p.station_id
            ORDER BY a.id DESC""")
        head = ["告警编号", "发生时间", "车站", "监测点", "类型",
                "实测值", "单位", "等级", "状态", "来源", "上报人", "岗位"]
        body = [[r["alarm_no"], r["created_at"], r["station"], r["point"], r["type"],
                 r["value"], r["unit"], ("%d级" % r["level"]), r["status"],
                 "人工上报" if r["source"] == "manual" else "自动告警",
                 r["reporter"] or "-", r["reporter_post"] or "-"] for r in rs]
        name = "告警台账"

    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(head)
    w.writerows(body)
    ts = datetime.now().strftime("%Y%m%d%H%M")
    return "%s_%s.csv" % (name, ts), "\ufeff" + buf.getvalue()


# ---------------------------------------------------------------- 业务接口
def api_meta(conn):
    stations = rows(conn, "SELECT id,name,seq,is_transfer,transfer_lines,is_key FROM station ORDER BY seq")
    line = one(conn, "SELECT * FROM line WHERE id=1")
    types = rows(conn, "SELECT type, COUNT(*) AS cnt FROM monitor_point GROUP BY type")
    return {"line": line, "stations": stations, "point_types": types}


def api_points(conn):
    """全部监测点，供“人工上报”表单按车站筛选后选择"""
    pts = rows(conn, """
        SELECT p.id, p.station_id, p.type, p.name, p.unit,
               p.warn_threshold, p.alarm_threshold, p.status, s.name AS station, s.seq
        FROM monitor_point p JOIN station s ON s.id=p.station_id
        ORDER BY s.seq, p.id""")
    return {"points": pts}


# ---------------------------------------------------------------- 显示设置（存库，全站共用）
# 只开放“看得多看得少”这类展示参数；定级阈值、处置时限属于运营规程，不给前端改，
# 否则昨天按 3.5 定的级、今天改成 4.0，翻旧账就全对不上。
SETTING_UNITS = {"trend_days": "天", "latest_count": "条",
                 "page_size": "条/页", "sim_interval": "秒"}
SET_DEFAULT_AS_DICT = {k: int(v) for k, v in db.SETTINGS_DEFAULTS}
SETTING_READONLY_NOTE = ("告警定级阈值（预警值/报警值）、处置时限（2/8/24 小时）"
                         "由运营规程统一管理，系统内只读，不随显示设置调整。")


def get_settings(conn):
    """读设置：表缺失、键缺失或值不合法时，一律回落到默认值，页面不会因为脏数据崩掉"""
    out = {k: int(v) for k, v in db.SETTINGS_DEFAULTS}
    try:
        cur = conn.execute("SELECT key,value FROM settings").fetchall()
    except sqlite3.OperationalError:
        return out
    for row in cur:
        key, val = row[0], row[1]
        if key not in out:
            continue
        try:
            n = int(val)
        except (TypeError, ValueError):
            continue
        if n in db.SETTINGS_OPTIONS[key]:
            out[key] = n
    return out


def api_settings(conn):
    return {"current": get_settings(conn),
            "options": db.SETTINGS_OPTIONS,
            "labels": db.SETTINGS_LABELS,
            "units": SETTING_UNITS,
            "readonly_note": SETTING_READONLY_NOTE}


def op_settings_save(conn, body, actor="调度中心"):
    """保存设置：键和值都要在允许清单里，存库后立即生效；reset=true 时四项一起回默认"""
    if body.get("reset"):
        for k, v in db.SETTINGS_DEFAULTS:
            conn.execute("INSERT INTO settings(key,value) VALUES (?,?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))
        SIM["interval"] = int(dict(db.SETTINGS_DEFAULTS)["sim_interval"])
        log_audit(conn, actor, "修改设置", "全部设置", "恢复默认值")
        conn.commit()
        return {"ok": True, "current": get_settings(conn)}

    key = (body.get("key") or "").strip()
    if key not in db.SETTINGS_OPTIONS:
        return {"error": "不支持这个设置项"}
    try:
        val = int(body.get("value"))
    except (TypeError, ValueError):
        return {"error": "设置值必须是数字"}
    if val not in db.SETTINGS_OPTIONS[key]:
        return {"error": "取值只能是 %s" % "、".join(str(x) for x in db.SETTINGS_OPTIONS[key])}

    old = get_settings(conn)[key]
    if val == old:
        return {"ok": True, "current": get_settings(conn)}
    conn.execute("INSERT INTO settings(key,value) VALUES (?,?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(val)))
    if key == "sim_interval":
        SIM["interval"] = val            # 立即改节奏，不用重启
    log_audit(conn, actor, "修改设置", db.SETTINGS_LABELS[key],
              "%s%s → %s%s" % (old, SETTING_UNITS[key], val, SETTING_UNITS[key]))
    conn.commit()
    return {"ok": True, "current": get_settings(conn)}


# ---------------------------------------------------------------- 账号与会话
# 公网演示口径：GET 全部公开（谁都能看），POST 一律要登录（删改必须有账号）。
# 密码不存明文：PBKDF2-SHA256 + 随机盐，20 万次迭代；登录失败按 IP 计数、锁 5 分钟。
SESSION_HOURS = 8
SESSIONS = {}                 # sid -> {user, role, expire, ip}
LOGIN_FAIL = {}               # ip -> [失败次数, 首次失败时间戳]
LOGIN_MAX_FAIL = 5
LOGIN_LOCK_SEC = 300
PWD_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789"
ADMIN_FILE = os.path.join(BASE_DIR, "管理员账号.txt")


def pwd_digest(pwd, salt):
    return hashlib.pbkdf2_hmac("sha256", (pwd or "").encode("utf-8"),
                               bytes.fromhex(salt), 200000).hex()


def hash_password(pwd):
    salt = secrets.token_hex(16)
    return salt, pwd_digest(pwd, salt)


def _write_admin_file(username, pwd):
    text = """管理员账号（请不要外传，也不要传到公开仓库）

登录名：%s
密  码：%s
本地地址：http://127.0.0.1:8000

说明：页面和查询接口公开，任何人都能看；
      上报事件、派单、处置、结案、改设置、开关模拟 必须登录后才能做。
忘记密码：运行 重置管理员密码.py，会在本文件里写入新密码。
""" % (username, pwd)
    try:
        with open(ADMIN_FILE, "w", encoding="utf-8-sig") as f:
            f.write(text)
    except OSError:
        pass


def ensure_admin(conn, verbose=True):
    """首次运行生成一个管理员账号，密码随机 12 位，写进 管理员账号.txt"""
    if one(conn, "SELECT id FROM users LIMIT 1"):
        return None
    pwd = "".join(secrets.choice(PWD_ALPHABET) for _ in range(12))
    salt, h = hash_password(pwd)
    conn.execute("INSERT INTO users(username,salt,pwd_hash,role,created_at) VALUES (?,?,?,?,?)",
                 ("admin", salt, h, "admin", datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    conn.commit()
    _write_admin_file("admin", pwd)
    if verbose:
        print("已创建管理员账号：admin / %s（同时写入 管理员账号.txt）" % pwd)
    return pwd


def session_of(sid):
    """按会话 id 取登录态；过期的直接清掉"""
    if not sid:
        return None
    s = SESSIONS.get(sid)
    if not s:
        return None
    if s["expire"] < datetime.now():
        SESSIONS.pop(sid, None)
        return None
    return s


def api_me(sid):
    s = session_of(sid)
    if not s:
        return {"logged_in": False}
    return {"logged_in": True, "user": s["user"], "role": s["role"],
            "expire_at": s["expire"].strftime("%Y-%m-%d %H:%M:%S")}


def login_user(conn, body, ip):
    """登录：失败按 IP 限流，成功发一个随机 sid"""
    now = datetime.now()
    rec = LOGIN_FAIL.get(ip)
    if rec and rec[0] >= LOGIN_MAX_FAIL and now.timestamp() - rec[1] < LOGIN_LOCK_SEC:
        left = int(LOGIN_LOCK_SEC - (now.timestamp() - rec[1]))
        return {"error": "登录失败次数过多，请 %d 秒后再试" % max(1, left), "locked": True}

    username = (body.get("username") or "").strip()
    pwd = body.get("password") or ""
    u = one(conn, "SELECT * FROM users WHERE username=?", (username,))
    ok = bool(u) and hmac.compare_digest(pwd_digest(pwd, u["salt"]), u["pwd_hash"])

    if not ok:
        if rec and now.timestamp() - rec[1] < LOGIN_LOCK_SEC:
            rec[0] += 1
        else:
            LOGIN_FAIL[ip] = [1, now.timestamp()]
        log_audit(conn, (username or "—")[:20], "登录失败", "账号", "IP %s" % ip)
        conn.commit()
        return {"error": "账号或密码不正确"}

    LOGIN_FAIL.pop(ip, None)
    sid = secrets.token_urlsafe(32)
    SESSIONS[sid] = {"user": u["username"], "role": u["role"],
                     "expire": now + timedelta(hours=SESSION_HOURS), "ip": ip}
    conn.execute("UPDATE users SET last_login=? WHERE id=?",
                 (now.strftime("%Y-%m-%d %H:%M:%S"), u["id"]))
    log_audit(conn, u["username"], "登录成功", "账号", "IP %s" % ip)
    conn.commit()
    return {"ok": True, "sid": sid, "user": u["username"], "role": u["role"],
            "expire_hours": SESSION_HOURS}


def logout_user(conn, sid, actor):
    s = SESSIONS.pop(sid, None)
    if s:
        log_audit(conn, actor, "退出登录", "账号", "")
        conn.commit()
    return {"ok": True}


def change_password(conn, sid, body, actor):
    """改密码：只允许改自己这个账号；改完后把该账号的其他会话全部踢掉"""
    new = (body.get("new") or "").strip()
    old = body.get("old") or ""
    if len(new) < 8:
        return {"error": "新密码至少 8 位"}
    u = one(conn, "SELECT * FROM users WHERE username=?", (actor,))
    if not u or not hmac.compare_digest(pwd_digest(old, u["salt"]), u["pwd_hash"]):
        return {"error": "原密码不正确"}
    salt, h = hash_password(new)
    conn.execute("UPDATE users SET salt=?, pwd_hash=? WHERE id=?", (salt, h, u["id"]))
    for k, v in list(SESSIONS.items()):
        if v["user"] == actor and k != sid:
            SESSIONS.pop(k, None)
    log_audit(conn, actor, "修改密码", "账号", "密码已更新")
    conn.commit()
    _write_admin_file(u["username"], new)
    return {"ok": True}


# ---------------------------------------------------------------- 实时数据模拟器
# 后台线程按间隔造一条“传感器实时告警”，让页面上的数据是活的（演示时数字会自己跳）
# 只统计“模拟器产生的未派发告警”，避免历史积压把新数据卡死
SIM = {"on": False, "interval": 30, "max_open": 80, "last": None}   # 默认关，手动点“开始生成”才跑


def sim_generate_one(conn):
    """按阈值规则生成一条自动告警，返回生成结果；没有可用监测点时返回 None"""
    pts = rows(conn, """
        SELECT p.id, p.type, p.warn_threshold, p.alarm_threshold, s.name AS station
        FROM monitor_point p JOIN station s ON s.id=p.station_id
        WHERE p.status='在线'""")
    if not pts:
        return None
    p = random.choice(pts)
    warn, alarm_th = p["warn_threshold"], p["alarm_threshold"]
    # 模拟器只生成“真的越线”的告警：30% 三级（超报警值），70% 二级（超预警值、未到报警值）
    if random.random() < 0.3:
        level = 3
        value = alarm_th * random.uniform(1.02, 1.5)
    else:
        level = 2
        ratio = max(1.03, alarm_th / max(warn, 0.1) - 0.02)
        value = warn * random.uniform(1.02, ratio)
        if value >= alarm_th:
            value = alarm_th - 0.1
    value = round(value) if p["type"] == "异物" else round(value, 1)
    if p["type"] == "异物" and level == 2 and value >= alarm_th:
        value = int(alarm_th) - 1

    now = datetime.now().replace(microsecond=0)
    day = now.strftime("%Y%m%d")
    n = one(conn, "SELECT COUNT(*) c FROM alarm WHERE alarm_no LIKE ?", ("AL" + day + "%",))["c"] + 1
    no = "AL%s%04d" % (day, n)
    while one(conn, "SELECT id FROM alarm WHERE alarm_no=?", (no,)):
        n += 1
        no = "AL%s%04d" % (day, n)

    msg = random.choice(db.ALARM_MSG.get(p["type"], ["监测数据异常，需现场核查"]))
    conn.execute("""INSERT INTO alarm(alarm_no,point_id,level,value,message,created_at,status,source)
                    VALUES (?,?,?,?,?,?,'待派发','auto')""",
                 (no, p["id"], level, value, msg, now.strftime("%Y-%m-%d %H:%M:%S")))
    conn.commit()
    SIM["last"] = now.strftime("%H:%M:%S")
    return {"alarm_no": no, "station": p["station"], "type": p["type"],
            "level": level, "value": value}


def sim_loop():
    """守护线程：每隔 interval 秒生成一条；模拟告警积压太多时跳过本轮"""
    while True:
        time.sleep(SIM["interval"])
        if not SIM["on"]:
            continue
        try:
            conn = get_conn()
            try:
                backlog = one(conn, """SELECT COUNT(*) c FROM alarm
                                       WHERE source='auto' AND status='待派发'""")["c"]
                if backlog >= SIM["max_open"]:
                    continue
                r = sim_generate_one(conn)
                if r:
                    print("[模拟] 新增 %s %s %s %d级 %s" % (
                        r["alarm_no"], r["station"], r["type"], r["level"], r["value"]))
            finally:
                conn.close()
        except Exception as e:
            print("[模拟] 生成失败：%s" % e)


def api_sim(conn):
    backlog = one(conn, """SELECT COUNT(*) c FROM alarm
                          WHERE source='auto' AND status='待派发'""")["c"]
    waiting = one(conn, "SELECT COUNT(*) c FROM alarm WHERE status='待派发'")["c"]
    return {"on": SIM["on"], "interval": SIM["interval"], "max_open": SIM["max_open"],
            "auto_backlog": backlog, "wait_dispatch": waiting, "last": SIM["last"]}


def op_sim_toggle(conn, actor="调度中心"):
    SIM["on"] = not SIM["on"]
    log_audit(conn, actor, "开关模拟", "实时模拟器",
              "已%s（每 %d 秒一条）" % ("开启" if SIM["on"] else "暂停", SIM["interval"]))
    conn.commit()
    return {"ok": True, "on": SIM["on"]}


def api_overview(conn):
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    st = get_settings(conn)

    kpi = {
        "today_alarm": one(conn, "SELECT COUNT(*) c FROM alarm WHERE substr(created_at,1,10)=?", (today,))["c"],
        "open_order": one(conn, "SELECT COUNT(*) c FROM work_order WHERE status<>'已结案'")["c"],
        "wait_dispatch": one(conn, "SELECT COUNT(*) c FROM alarm WHERE status='待派发'")["c"],
        "overdue_order": one(conn, "SELECT COUNT(*) c FROM work_order WHERE status<>'已结案' AND deadline<?",
                             (now.strftime("%Y-%m-%d %H:%M:%S"),))["c"],
        "point_total": one(conn, "SELECT COUNT(*) c FROM monitor_point")["c"],
        "point_online": one(conn, "SELECT COUNT(*) c FROM monitor_point WHERE status='在线'")["c"],
        "alarm_7d": one(conn, "SELECT COUNT(*) c FROM alarm WHERE created_at>=?",
                        ((now - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S"),))["c"],
    }
    avg = one(conn, """
        SELECT AVG((julianday(closed_at)-julianday(created_at))*24) h
        FROM work_order
        WHERE status='已结案' AND closed_at IS NOT NULL AND created_at>=?""",
              ((now - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S"),))
    kpi["avg_close_hours"] = round(avg["h"], 1) if avg and avg["h"] else 0

    # 近 N 天趋势（N 由设置决定，默认 14）：每天新增多少条、其中已经结案多少条
    # 结案数按“当天新增的这一批”来算，所以永远不会超过当天新增（不会出现“结案比新增还多”的怪图）
    win = st["trend_days"]
    days = [(now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(win - 1, -1, -1)]
    cnt_map = {}
    for r in rows(conn, """
            SELECT substr(created_at,1,10) d,
                   COUNT(*) c,
                   SUM(CASE WHEN status='已结案' THEN 1 ELSE 0 END) k
            FROM alarm WHERE created_at>=? GROUP BY d""",
            ((now - timedelta(days=win)).strftime("%Y-%m-%d %H:%M:%S"),)):
        cnt_map[r["d"]] = (r["c"], r["k"] or 0)
    trend = [{"date": d, "alarm": cnt_map.get(d, (0, 0))[0], "closed": cnt_map.get(d, (0, 0))[1]}
             for d in days]

    # 等级分布（近30天）
    level_dist = rows(conn, """
        SELECT level, COUNT(*) cnt FROM alarm
        WHERE created_at>=? GROUP BY level ORDER BY level DESC""",
        ((now - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S"),))
    for x in level_dist:
        x["level_name"] = LEVEL_NAME[x["level"]]

    # 类型分布（近30天）
    type_dist = rows(conn, """
        SELECT p.type, COUNT(*) cnt FROM alarm a JOIN monitor_point p ON p.id=a.point_id
        WHERE a.created_at>=? GROUP BY p.type ORDER BY cnt DESC""",
        ((now - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S"),))

    # 站点态势（近7天告警数 + 当前未结案最高等级）
    station_status = rows(conn, """
        SELECT s.id, s.name, s.seq, s.is_transfer, s.transfer_lines,
               (SELECT COUNT(*) FROM alarm a JOIN monitor_point p ON p.id=a.point_id
                 WHERE p.station_id=s.id AND a.created_at>=?) AS alarm_7d,
               (SELECT MAX(a.level) FROM alarm a JOIN monitor_point p ON p.id=a.point_id
                 WHERE p.station_id=s.id AND a.status<>'已结案') AS open_level
        FROM station s ORDER BY s.seq""",
        ((now - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S"),))

    latest = rows(conn, """
        SELECT a.id, a.alarm_no, a.level, a.value, a.message, a.created_at, a.status,
               p.type, p.unit, s.name AS station
        FROM alarm a
        JOIN monitor_point p ON p.id=a.point_id
        JOIN station s ON s.id=p.station_id
        ORDER BY a.created_at DESC LIMIT ?""", (st["latest_count"],))

    return {"kpi": kpi, "trend": trend, "trend_days": win, "level_dist": level_dist,
            "type_dist": type_dist, "station_status": station_status, "latest_alarms": latest}


def api_alarms(conn, q):
    where, params = ["1=1"], []
    if q.get("level"):
        where.append("a.level=?"); params.append(int(q["level"]))
    if q.get("status"):
        where.append("a.status=?"); params.append(q["status"])
    if q.get("type"):
        where.append("p.type=?"); params.append(q["type"])
    if q.get("station"):
        where.append("s.name LIKE ?"); params.append("%" + q["station"] + "%")
    if q.get("source"):
        where.append("a.source=?"); params.append(q["source"])
    if q.get("keyword"):
        where.append("(a.alarm_no LIKE ? OR a.message LIKE ? OR a.reporter LIKE ?)")
        params += ["%" + q["keyword"] + "%"] * 3

    page = max(1, int(q.get("page", 1)))
    size = min(50, int(q.get("size") or get_settings(conn)["page_size"]))
    cond = " AND ".join(where)

    total = one(conn, f"""SELECT COUNT(*) c FROM alarm a
        JOIN monitor_point p ON p.id=a.point_id JOIN station s ON s.id=p.station_id
        WHERE {cond}""", params)["c"]

    items = rows(conn, f"""
        SELECT a.id, a.alarm_no, a.level, a.value, a.message, a.created_at, a.status,
               a.source, a.reporter, a.reporter_post,
               p.type, p.unit, p.name AS point_name, s.name AS station, s.seq,
               w.order_no, w.status AS order_status, w.id AS order_id
        FROM alarm a
        JOIN monitor_point p ON p.id=a.point_id
        JOIN station s ON s.id=p.station_id
        LEFT JOIN work_order w ON w.alarm_id=a.id
        WHERE {cond}
        ORDER BY a.created_at DESC LIMIT ? OFFSET ?""", params + [size, (page - 1) * size])

    for x in items:
        x["level_name"] = LEVEL_NAME[x["level"]]
    return {"total": total, "page": page, "size": size, "items": items}


def api_alarm_detail(conn, alarm_id):
    a = one(conn, """
        SELECT a.*, p.type, p.unit, p.name AS point_name, p.code AS point_code,
               p.warn_threshold, p.alarm_threshold, s.name AS station, s.seq,
               s.transfer_lines
        FROM alarm a JOIN monitor_point p ON p.id=a.point_id
        JOIN station s ON s.id=p.station_id WHERE a.id=?""", (alarm_id,))
    if not a:
        return None
    a["level_name"] = LEVEL_NAME[a["level"]]
    order = one(conn, "SELECT * FROM work_order WHERE alarm_id=?", (alarm_id,))
    logs = []
    if order:
        logs = rows(conn, "SELECT action, operator, note, created_at FROM disposal_log WHERE work_order_id=? ORDER BY created_at", (order["id"],))
        end = order["closed_at"] or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        start = order["created_at"]
        order["is_overdue"] = 1 if (order["status"] != "已结案" and order["deadline"] < datetime.now().strftime("%Y-%m-%d %H:%M:%S")) else 0
        if order["closed_at"]:
            dur = datetime.strptime(order["closed_at"], "%Y-%m-%d %H:%M:%S") - datetime.strptime(order["created_at"], "%Y-%m-%d %H:%M:%S")
            order["cost_hours"] = round(dur.total_seconds() / 3600, 1)
            order["cost_min"] = int(round(dur.total_seconds() / 60))
    return {"alarm": a, "order": order, "logs": logs}


def api_orders(conn, q):
    where, params = ["1=1"], []
    if q.get("status"):
        where.append("w.status=?"); params.append(q["status"])
    if q.get("dept"):
        where.append("w.dept=?"); params.append(q["dept"])
    if q.get("overdue") == "1":
        where.append("w.status<>'已结案' AND w.deadline<?")
        params.append(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    size = min(50, int(q.get("size") or get_settings(conn)["page_size"]))
    page = max(1, int(q.get("page", 1)))
    cond = " AND ".join(where)
    total = one(conn, f"SELECT COUNT(*) c FROM work_order w WHERE {cond}", params)["c"]
    items = rows(conn, f"""
        SELECT w.*, a.alarm_no, a.level,
               (SELECT p.type FROM alarm al JOIN monitor_point p ON p.id=al.point_id WHERE al.id=w.alarm_id) AS type
        FROM work_order w JOIN alarm a ON a.id=w.alarm_id
        WHERE {cond} ORDER BY w.created_at DESC LIMIT ? OFFSET ?""",
        params + [size, (page - 1) * size])
    n = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for x in items:
        x["is_overdue"] = 1 if (x["status"] != "已结案" and x["deadline"] < n) else 0
        x["level_name"] = LEVEL_NAME.get(x["level"], "")
        if x["closed_at"]:
            d = datetime.strptime(x["closed_at"], "%Y-%m-%d %H:%M:%S") - datetime.strptime(x["created_at"], "%Y-%m-%d %H:%M:%S")
            x["cost_hours"] = round(d.total_seconds() / 3600, 1)
            x["cost_min"] = int(round(d.total_seconds() / 60))
        else:
            x["cost_hours"] = None
            x["cost_min"] = None
    return {"total": total, "page": page, "size": size, "items": items}


def api_stats(conn):
    now = datetime.now()
    since = (now - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
    top_station = rows(conn, """
        SELECT s.name, COUNT(*) cnt FROM alarm a
        JOIN monitor_point p ON p.id=a.point_id JOIN station s ON s.id=p.station_id
        WHERE a.created_at>=? GROUP BY s.id ORDER BY cnt DESC LIMIT 10""", (since,))
    level_dist = rows(conn, "SELECT level, COUNT(*) cnt FROM alarm WHERE created_at>=? GROUP BY level ORDER BY level DESC", (since,))
    type_dist = rows(conn, """
        SELECT p.type, COUNT(*) cnt FROM alarm a JOIN monitor_point p ON p.id=a.point_id
        WHERE a.created_at>=? GROUP BY p.type ORDER BY cnt DESC""", (since,))
    dept = rows(conn, "SELECT dept, COUNT(*) cnt FROM work_order WHERE created_at>=? GROUP BY dept ORDER BY cnt DESC", (since,))
    status = rows(conn, "SELECT status, COUNT(*) cnt FROM alarm WHERE created_at>=? GROUP BY status", (since,))
    close_by_level = rows(conn, """
        SELECT a.level AS level, ROUND(AVG((julianday(w.closed_at)-julianday(w.created_at))*24),1) hours, COUNT(*) cnt
        FROM work_order w JOIN alarm a ON a.id=w.alarm_id
        WHERE w.status='已结案' AND w.closed_at>=? GROUP BY a.level ORDER BY a.level DESC""", (since,))
    overdue = one(conn, """
        SELECT SUM(CASE WHEN status<>'已结案' AND deadline<? THEN 1 ELSE 0 END) overdue, COUNT(*) total
        FROM work_order WHERE created_at>=?""",
                  (now.strftime("%Y-%m-%d %H:%M:%S"), since))
    for x in level_dist:
        x["level_name"] = LEVEL_NAME[x["level"]]
    for x in close_by_level:
        x["level_name"] = LEVEL_NAME[x["level"]]
    return {
        "top_station": top_station, "level_dist": level_dist, "type_dist": type_dist,
        "dept": dept, "status": status, "close_by_level": close_by_level,
        "overdue_rate": round((overdue["overdue"] or 0) / max(1, overdue["total"]) * 100, 1),
    }


# ---------------------------------------------------------------- 工单操作（写库）
def _parse_ts(s):
    """允许 2026-12-01 20:30 / 2026-12-01T20:30 / 2026-12-01 20:30:00 三种写法"""
    s = (s or "").strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def op_alarm_create(conn, body, actor="调度中心"):
    """人工上报：站务员发现异常 -> 车控室在系统里登记一条事件（待派发）"""
    try:
        pid = int(body.get("point_id") or 0)
        lv = int(body.get("level") or 0)
        value = float(body.get("value"))
    except (TypeError, ValueError):
        return {"error": "监测点、等级、实测值必须填写，且实测值要是数字"}

    p = one(conn, """SELECT p.*, s.name AS station FROM monitor_point p
                     JOIN station s ON s.id=p.station_id WHERE p.id=?""", (pid,))
    if not p:
        return {"error": "监测点不存在"}
    if lv not in (1, 2, 3):
        return {"error": "等级只能是 1、2、3"}

    reporter = (body.get("reporter") or "").strip()
    if not reporter:
        return {"error": "请填写上报人"}
    post = (body.get("reporter_post") or "站务员").strip()
    if len(reporter) > 20 or len(post) > 20:
        return {"error": "上报人 / 岗位名称过长"}

    now = datetime.now().replace(microsecond=0)
    t = _parse_ts(body.get("created_at")) or now
    if t > now:
        return {"error": "发生时间不能晚于当前时间"}
    if t < now - timedelta(days=60):
        return {"error": "发生时间不能早于 60 天前"}

    msg = (body.get("message") or "").strip()
    if len(msg) > 200:
        return {"error": "情况描述请控制在 200 字以内"}
    if not msg:
        msg = db.ALARM_MSG.get(p["type"], ["人工上报事件"])[0]

    # 人工上报用 RB 前缀，和自动告警（AL）一眼区分开
    day = t.strftime("%Y%m%d")
    n = one(conn, "SELECT COUNT(*) c FROM alarm WHERE alarm_no LIKE ?", ("RB" + day + "%",))["c"] + 1
    no = "RB%s%03d" % (day, n)
    while one(conn, "SELECT id FROM alarm WHERE alarm_no=?", (no,)):
        n += 1
        no = "RB%s%03d" % (day, n)

    conn.execute("""INSERT INTO alarm(alarm_no,point_id,level,value,message,created_at,status,source,reporter,reporter_post)
                    VALUES (?,?,?,?,?,?,'待派发','manual',?,?)""",
                 (no, pid, lv, value, msg, t.strftime("%Y-%m-%d %H:%M:%S"), reporter, post))
    conn.commit()
    new_id = one(conn, "SELECT id FROM alarm WHERE alarm_no=?", (no,))["id"]
    log_audit(conn, actor, "新增事件", no,
              "%s %s，%d级，实测 %s%s，上报人 %s（%s）"
              % (p["station"], p["type"], lv, value, p["unit"], reporter, post))
    conn.commit()
    return {"ok": True, "id": new_id, "alarm_no": no,
            "station": p["station"], "type": p["type"]}


def op_alarm_update(conn, alarm_id, body, actor="调度中心"):
    """修改人工/自动告警：只允许在“待派发”阶段改，已派单的改了会影响工单时限"""
    a = one(conn, "SELECT * FROM alarm WHERE id=?", (alarm_id,))
    if not a:
        return {"error": "告警不存在"}
    if a["status"] != "待派发":
        return {"error": "只有“待派发”的告警可以修改，已派单的请先处理工单"}

    sets, params = [], []
    if "point_id" in body and body["point_id"]:
        pid = int(body["point_id"])
        if not one(conn, "SELECT id FROM monitor_point WHERE id=?", (pid,)):
            return {"error": "监测点不存在"}
        sets.append("point_id=?"); params.append(pid)
    if "level" in body and body["level"]:
        lv = int(body["level"])
        if lv not in (1, 2, 3):
            return {"error": "等级只能是 1、2、3"}
        sets.append("level=?"); params.append(lv)
    if "value" in body and body["value"] not in (None, ""):
        sets.append("value=?"); params.append(float(body["value"]))
    if "message" in body:
        msg = (body["message"] or "").strip()
        if len(msg) > 200:
            return {"error": "情况描述请控制在 200 字以内"}
        sets.append("message=?"); params.append(msg or a["message"])
    if "reporter" in body:
        sets.append("reporter=?"); params.append((body["reporter"] or "").strip())
    if "reporter_post" in body:
        sets.append("reporter_post=?"); params.append((body["reporter_post"] or "").strip())
    if "created_at" in body and body["created_at"]:
        t = _parse_ts(body["created_at"])
        if not t:
            return {"error": "发生时间格式不正确"}
        if t > datetime.now():
            return {"error": "发生时间不能晚于当前时间"}
        sets.append("created_at=?"); params.append(t.strftime("%Y-%m-%d %H:%M:%S"))

    if not sets:
        return {"error": "没有需要修改的内容"}
    params.append(alarm_id)
    conn.execute("UPDATE alarm SET %s WHERE id=?" % ", ".join(sets), params)
    log_audit(conn, actor, "修改事件", a["alarm_no"],
              "改动字段：%s" % "、".join(s.split("=")[0] for s in sets))
    conn.commit()
    return {"ok": True}


def op_alarm_delete(conn, alarm_id, body, actor="调度中心"):
    """撤销误报：只允许删“待派发”且没有工单的记录"""
    a = one(conn, "SELECT * FROM alarm WHERE id=?", (alarm_id,))
    if not a:
        return {"error": "告警不存在"}
    if a["status"] != "待派发":
        return {"error": "只有“待派发”的告警可以撤销，已派单的请走工单流程"}
    if one(conn, "SELECT id FROM work_order WHERE alarm_id=?", (alarm_id,)):
        return {"error": "该告警已有关联工单，不能直接撤销"}
    conn.execute("DELETE FROM alarm WHERE id=?", (alarm_id,))
    log_audit(conn, actor, "撤销事件", a["alarm_no"],
              "撤销原因：%s" % (body.get("reason") or a["message"] or "误报"))
    conn.commit()
    return {"ok": True, "alarm_no": a["alarm_no"]}


def op_alarm_dispatch(conn, alarm_id, body, actor="调度中心"):
    """待派发告警 -> 创建工单"""
    a = one(conn, "SELECT * FROM alarm WHERE id=?", (alarm_id,))
    if not a:
        return {"error": "告警不存在"}
    if a["status"] != "待派发":
        return {"error": "该告警已派发或已处置，不能重复派单"}
    if one(conn, "SELECT id FROM work_order WHERE alarm_id=?", (alarm_id,)):
        return {"error": "该告警已存在关联工单"}
    dept = (body.get("dept") or "车站值班室").strip()
    lv = a["level"]
    now = datetime.now()
    deadline = now + timedelta(hours=db.DEADLINE_HOURS[lv])
    # 工单号按“日期 + 当日流水号”生成：同一秒内连续派单也不会撞号
    day = now.strftime("%Y%m%d")
    n = one(conn, "SELECT COUNT(*) c FROM work_order WHERE order_no LIKE ?", ("WO" + day + "%",))["c"] + 1
    ono = "WO%s%04d" % (day, n)
    while one(conn, "SELECT id FROM work_order WHERE order_no=?", (ono,)):
        n += 1
        ono = "WO%s%04d" % (day, n)
    oid = conn.execute(
        "INSERT INTO work_order(order_no,alarm_id,dept,priority,status,created_at,deadline) VALUES (?,?,?,?,?,?,?)",
        (ono, alarm_id, dept, {3: "紧急", 2: "高", 1: "中"}[lv],
         "处置中", now.strftime("%Y-%m-%d %H:%M:%S"), deadline.strftime("%Y-%m-%d %H:%M:%S"),
        ),
    ).lastrowid
    conn.execute("UPDATE alarm SET status='处置中' WHERE id=?", (alarm_id,))
    if a.get("source") == "manual":
        src = "事件来源：%s（%s）人工上报，经车控室受理" % (a.get("reporter") or "—", a.get("reporter_post") or "—")
    else:
        src = "告警确认后自动生成工单"
    conn.execute("INSERT INTO disposal_log(work_order_id,action,operator,note,created_at) VALUES (?,?,?,?,?)",
                 (oid, "系统派单", "调度中心",
                  "%s，按责任分工派发至%s，要求%s内完成处置"
                  % (src, dept, deadline.strftime("%m-%d %H:%M")), now.strftime("%Y-%m-%d %H:%M:%S")))
    log_audit(conn, actor, "派单", ono, "告警 %s → %s，限 %s 前完成"
              % (a["alarm_no"], dept, deadline.strftime("%m-%d %H:%M")))
    conn.commit()
    return {"ok": True, "order_id": oid}


def op_dispatch(conn, order_id, body, actor="调度中心"):
    o = one(conn, "SELECT * FROM work_order WHERE id=?", (order_id,))
    if not o or o["status"] != "处置中":
        return {"error": "工单状态不允许派发"}
    dept = (body.get("dept") or o["dept"]).strip()
    note = body.get("note") or "调度中心重新指派"
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn.execute("UPDATE work_order SET dept=? WHERE id=?", (dept, order_id))
    conn.execute("INSERT INTO disposal_log(work_order_id,action,operator,note,created_at) VALUES (?,?,?,?,?)",
                 (order_id, "派发", "调度中心", "%s（%s）" % (note, dept), ts))
    log_audit(conn, actor, "改派", o["order_no"], "%s → %s" % (note, dept))
    conn.commit()
    return {"ok": True}


def op_dispose(conn, order_id, body, actor="调度中心"):
    o = one(conn, "SELECT * FROM work_order WHERE id=?", (order_id,))
    if not o or o["status"] != "处置中":
        return {"error": "工单状态不允许提交处置结果"}
    note = (body.get("note") or "").strip()
    if not note:
        return {"error": "处置说明不能为空"}
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn.execute("UPDATE work_order SET status='待复核' WHERE id=?", (order_id,))
    conn.execute("UPDATE alarm SET status='待复核' WHERE id=?", (o["alarm_id"],))
    conn.execute("INSERT INTO disposal_log(work_order_id,action,operator,note,created_at) VALUES (?,?,?,?,?)",
                 (order_id, "处置反馈", body.get("operator") or "现场检修班", note, ts))
    log_audit(conn, actor, "提交处置", o["order_no"], note[:80])
    conn.commit()
    return {"ok": True}


def op_review(conn, order_id, body, actor="调度中心"):
    o = one(conn, "SELECT * FROM work_order WHERE id=?", (order_id,))
    if not o or o["status"] != "待复核":
        return {"error": "只有待复核工单可以结案"}
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn.execute("UPDATE work_order SET status='已结案', closed_at=?, close_result=? WHERE id=?",
                 (ts, body.get("result") or "复核通过，隐患消除", order_id))
    conn.execute("UPDATE alarm SET status='已结案' WHERE id=?", (o["alarm_id"],))
    conn.execute("INSERT INTO disposal_log(work_order_id,action,operator,note,created_at) VALUES (?,?,?,?,?)",
                 (order_id, "复核结案", "调度中心", body.get("result") or "复核通过，隐患消除", ts))
    log_audit(conn, actor, "复核结案", o["order_no"], body.get("result") or "复核通过，隐患消除")
    conn.commit()
    return {"ok": True}


def safe_static_path(rel):
    """把请求路径映射到 static 目录内的真实文件；越界（../）一律返回 None"""
    full = os.path.normpath(os.path.join(STATIC_DIR, rel))
    root = os.path.abspath(STATIC_DIR) + os.sep
    if not os.path.abspath(full).startswith(root):
        return None
    return full


# ---------------------------------------------------------------- HTTP 层
class Handler(BaseHTTPRequestHandler):
    server_version = "MetroRiskSim/1.0"

    def version_string(self):
        return "MetroRisk"          # 不暴露 Python 版本，公网上少给一点信息

    def log_message(self, fmt, *args):
        pass  # 保持控制台干净

    # ---- 工具
    def _sec_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")

    def _json(self, obj, code=200, cookie=None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._sec_headers()
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path):
        if not os.path.isfile(path):
            self._json({"error": "not found"}, 404)
            return
        ctype = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml",
                 ".png": "image/png", ".ico": "image/x-icon"}.get(os.path.splitext(path)[1], "application/octet-stream")
        with open(path, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self._sec_headers()
        self.end_headers()
        self.wfile.write(body)

    # ---- 会话（Cookie 里的随机 sid -> 内存里的登录态）
    def _sid(self):
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            k, _, v = part.strip().partition("=")
            if k == "m5_sid":
                return v
        return ""

    def _client_ip(self):
        # 只认真实连接地址，不信 X-Forwarded-For（否则限流可以被伪造头绕过）
        return (self.client_address[0] if self.client_address else "unknown") or "unknown"

    def _cookie(self, sid, max_age):
        # 走隧道（https）时才加 Secure，本地 http 调试才不会被浏览器丢掉
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
        return "m5_sid=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=%d%s" % (sid, max_age, secure)

    def _csv(self, filename, text):
        """导出 CSV：中文文件名走 RFC 5987，避免浏览器存成乱码"""
        body = text.encode("utf-8")
        quoted = urllib.parse.quote(filename)
        self.send_response(200)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Disposition",
                         "attachment; filename=export.csv; filename*=UTF-8''%s" % quoted)
        self.send_header("Content-Length", str(len(body)))
        self._sec_headers()
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            return {}

    # ---- GET
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(parsed.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}

        if path.startswith("/api/"):
            conn = get_conn()
            try:
                if path == "/api/meta":
                    return self._json(api_meta(conn))
                if path == "/api/overview":
                    return self._json(api_overview(conn))
                if path == "/api/alarms":
                    return self._json(api_alarms(conn, q))
                if path.startswith("/api/alarms/"):
                    d = api_alarm_detail(conn, int(path.rsplit("/", 1)[1]))
                    return self._json(d, 200 if d else 404)
                if path == "/api/orders":
                    return self._json(api_orders(conn, q))
                if path == "/api/stats":
                    return self._json(api_stats(conn))
                if path == "/api/points":
                    return self._json(api_points(conn))
                if path == "/api/sim":
                    return self._json(api_sim(conn))
                if path == "/api/settings":
                    return self._json(api_settings(conn))
                if path == "/api/me":
                    return self._json(api_me(self._sid()))
                if path == "/api/audit":
                    return self._json(api_audit(conn, q))
                if path == "/api/export":
                    name, text = api_export_csv(conn, q.get("type") or "alarms")
                    return self._csv(name, text)
                if path == "/api/health":
                    return self._json({"ok": True, "db": os.path.basename(DB_PATH)})
                return self._json({"error": "unknown api"}, 404)
            except Exception as e:
                return self._json({"error": "server error", "detail": str(e)}, 500)
            finally:
                conn.close()

        # 静态文件（只允许 static 目录内的文件，挡住 ../../ 之类的路径穿越）
        if path in ("/", "/index.html"):
            return self._file(os.path.join(STATIC_DIR, "index.html"))
        full = safe_static_path(path.lstrip("/"))
        if not full:
            return self._json({"error": "not found"}, 404)
        return self._file(full)

    # ---- POST
    def do_POST(self):
        path = urllib.parse.unquote(urllib.parse.urlparse(self.path).path)
        parts = [p for p in path.strip("/").split("/") if p]
        if len(parts) < 2 or parts[0] != "api":
            return self._json({"error": "unknown api"}, 404)

        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length > 1_000_000:
            return self._json({"error": "请求体过大"}, 413)
        body = self._read_body()

        conn = get_conn()
        try:
            # ---- 登录 / 退出：不需要已登录
            if len(parts) == 3 and parts[1] == "auth":
                if parts[2] == "login":
                    res = login_user(conn, body, self._client_ip())
                    if res.get("ok"):
                        return self._json(res, 200,
                                          cookie=self._cookie(res["sid"], SESSION_HOURS * 3600))
                    return self._json(res, 429 if res.get("locked") else 400)
                if parts[2] == "logout":
                    sid = self._sid()
                    s = session_of(sid)
                    logout_user(conn, sid, s["user"] if s else "—")
                    return self._json({"ok": True}, 200, cookie=self._cookie("", 0))
                return self._json({"error": "unknown action"}, 404)

            # ---- 以下全部要登录：浏览不需要，删改必须
            sess = session_of(self._sid())
            if not sess:
                return self._json(
                    {"error": "删改操作需要管理员登录（浏览不用登录）", "need_login": True}, 401)
            actor = sess["user"]

            # POST /api/password —— 改自己的密码
            if len(parts) == 2 and parts[1] == "password":
                res = change_password(conn, self._sid(), body, actor)
                return self._json(res, 400 if res.get("error") else 200)

            # POST /api/alarms  —— 新增：人工上报登记事件
            if len(parts) == 2 and parts[1] == "alarms":
                res = op_alarm_create(conn, body, actor)
                return self._json(res, 400 if res.get("error") else 200)

            # POST /api/sim/toggle —— 开关实时模拟器
            if len(parts) == 3 and parts[1] == "sim":
                if parts[2] != "toggle":
                    return self._json({"error": "unknown action"}, 404)
                return self._json(op_sim_toggle(conn, actor))

            # POST /api/settings/save —— 保存一项显示设置
            if len(parts) == 3 and parts[1] == "settings":
                if parts[2] != "save":
                    return self._json({"error": "unknown action"}, 404)
                res = op_settings_save(conn, body, actor)
                return self._json(res, 400 if res.get("error") else 200)

            if len(parts) != 4:
                return self._json({"error": "unknown api"}, 404)
            resource, action = parts[1], parts[3]
            try:
                rid = int(parts[2])
            except ValueError:
                return self._json({"error": "编号必须是数字"}, 400)

            if resource == "alarms":
                fn = {"dispatch": op_alarm_dispatch,
                      "update": op_alarm_update,
                      "delete": op_alarm_delete}.get(action)
                if not fn:
                    return self._json({"error": "unknown action"}, 404)
                res = fn(conn, rid, body, actor)
                return self._json(res, 400 if res.get("error") else 200)

            if resource == "orders":
                fn = {"dispatch": op_dispatch, "dispose": op_dispose, "review": op_review}.get(action)
                if not fn:
                    return self._json({"error": "unknown action"}, 404)
                res = fn(conn, rid, body, actor)
                return self._json(res, 400 if res.get("error") else 200)

            return self._json({"error": "unknown api"}, 404)
        finally:
            conn.close()


class HttpServer(ThreadingHTTPServer):
    """Windows 默认的 SO_REUSEADDR 允许第二个进程绑同一端口，
    会出现"两个服务同时跑、各写一份库"的怪事。这里关掉，保证只允许一个实例。"""
    allow_reuse_address = False
    daemon_threads = True


def main():
    # 先占端口：占不到就说明已经有一个服务在跑，直接退出，绝不开第二个实例
    try:
        httpd = HttpServer((HOST, PORT), Handler)
    except OSError as e:
        print("\n启动失败：%s" % e)
        print("端口 %d 已经被占用——很可能已经有一个服务在跑（看看任务栏/之前的窗口）。" % PORT)
        print("要重启请先关掉旧窗口，或双击 停止.bat 后再启动。")
        sys.exit(1)

    if not os.path.isfile(DB_PATH):
        print("未检测到数据库，正在初始化……")
        db.init_db()
    else:
        conn = get_conn()
        has_alarm = None
        try:
            has_alarm = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='alarm'").fetchone()
            if has_alarm:
                db.migrate(conn)          # 补新增字段，不动已有数据
        finally:
            conn.close()
        if not has_alarm:
            print("数据库结构缺失，正在重新初始化……")
            db.init_db()

    # 首次启动生成管理员账号（公网演示时，删改都靠它）
    conn = get_conn()
    try:
        ensure_admin(conn)
    finally:
        conn.close()

    # 启动后自动打开浏览器（可用命令行参数 --no-browser 或环境变量 METRO_NO_BROWSER=1 关闭）
    if "--no-browser" not in sys.argv and os.environ.get("METRO_NO_BROWSER") != "1":
        import webbrowser

        def _open():
            try:
                url_host = "127.0.0.1" if HOST in ("0.0.0.0", "::") else HOST
                webbrowser.open("http://%s:%d" % (url_host, PORT))
            except Exception:
                pass

        threading.Timer(1.2, _open).start()

    # 后台实时模拟器（--no-sim 可关闭）
    if "--no-sim" not in sys.argv:
        threading.Thread(target=sim_loop, daemon=True).start()
        print("实时数据模拟器已启动：每 %d 秒生成一条告警（未派发模拟告警超过 %d 条时暂停）"
              % (SIM["interval"], SIM["max_open"]))

    print("服务已启动：http://%s:%d" % (HOST, PORT))
    print("关闭本窗口即可停止服务")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止")


if __name__ == "__main__":
    main()
