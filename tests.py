# -*- coding: utf-8 -*-
"""
自检脚本（标准库 unittest，零依赖）

跑在临时数据库上，不会动 data/metro.db 里的正式数据。

    python tests.py            # 42 条用例
    python tests.py -v         # 看每条用例名字

覆盖：数据建模 → 人工上报增删改 → 派单/处置/结案状态机 → 实时模拟器 → 操作留痕与导出 → 显示设置 → 登录与权限
"""
import os
import re
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

TMP = tempfile.mkdtemp(prefix="metro_test_")

import db                                     # noqa: E402

import app                                    # noqa: E402

# 注意：app.py 在导入时会把 db 的路径改回 data/metro.db，所以必须在 import 之后再覆盖
# 这里做二次保护：一旦发现还指向正式库，直接退出，绝不删改真实数据
REAL_DB = os.path.join(HERE, "data", "metro.db")
TEST_DB = os.path.join(TMP, "test.db")
if os.path.abspath(TEST_DB) == os.path.abspath(REAL_DB):
    raise SystemExit("测试路径与正式数据库相同，已中止")

db.DATA_DIR = TMP
db.DB_PATH = TEST_DB
app.DB_PATH = TEST_DB
app.ADMIN_FILE = os.path.join(TMP, "管理员账号.txt")   # 测试绝不覆盖项目里那份真账号文件


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()

    def setUp(self):
        self.conn = app.get_conn()

    def tearDown(self):
        self.conn.close()

    # ---- 小工具
    def point(self, station, ptype):
        p = app.one(self.conn, """
            SELECT p.* FROM monitor_point p JOIN station s ON s.id=p.station_id
            WHERE s.name=? AND p.type=? LIMIT 1""", (station, ptype))
        self.assertIsNotNone(p, "测试数据缺少 %s 的 %s 监测点" % (station, ptype))
        return p

    def create(self, **kw):
        p = self.point("五块石", "积水")
        body = {"point_id": p["id"], "level": 3, "value": 80.0,
                "reporter": "张伟", "reporter_post": "站务员",
                "message": "出入口积水，需现场处置"}
        body.update(kw)
        return app.op_alarm_create(self.conn, body)


class T1_DataModel(Base):
    def test_01_站点与监测点数量(self):
        self.assertEqual(app.one(self.conn, "SELECT COUNT(*) c FROM station")["c"], 41)
        self.assertEqual(app.one(self.conn, "SELECT COUNT(*) c FROM monitor_point")["c"], 125)

    def test_02_换乘站信息完整(self):
        s = app.one(self.conn, "SELECT * FROM station WHERE name='中医大·省医院'")
        self.assertEqual(s["is_transfer"], 1)
        self.assertEqual(s["transfer_lines"], "2,4")

    def test_03_初始终端数据可查询(self):
        n = app.one(self.conn, "SELECT COUNT(*) c FROM alarm")["c"]
        self.assertGreater(n, 200)


class T2_AlarmCRUD(Base):
    def test_04_人工上报成功生成RB编号(self):
        r = self.create()
        self.assertTrue(r.get("ok"))
        self.assertTrue(r["alarm_no"].startswith("RB"))
        a = app.one(self.conn, "SELECT * FROM alarm WHERE id=?", (r["id"],))
        self.assertEqual(a["status"], "待派发")
        self.assertEqual(a["source"], "manual")
        self.assertEqual(a["reporter"], "张伟")

    def test_05_缺少上报人被拒绝(self):
        r = self.create(reporter="")
        self.assertEqual(r["error"], "请填写上报人")

    def test_06_非法等级被拒绝(self):
        self.assertEqual(self.create(level=5)["error"], "等级只能是 1、2、3")

    def test_07_缺少实测值被拒绝(self):
        r = self.create(value="")
        self.assertIn("实测值", r["error"])

    def test_08_未来时间被拒绝(self):
        future = (datetime.now() + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M")
        self.assertEqual(self.create(created_at=future)["error"], "发生时间不能晚于当前时间")

    def test_09_不存在的监测点被拒绝(self):
        self.assertEqual(self.create(point_id=99999)["error"], "监测点不存在")

    def test_10_待派发事件可修改(self):
        r = self.create()
        u = app.op_alarm_update(self.conn, r["id"], {"level": 2, "value": 45, "message": "积水消退中"})
        self.assertTrue(u.get("ok"))
        a = app.one(self.conn, "SELECT * FROM alarm WHERE id=?", (r["id"],))
        self.assertEqual((a["level"], a["value"], a["message"]), (2, 45.0, "积水消退中"))

    def test_11_待派发事件可撤销(self):
        r = self.create()
        self.assertTrue(app.op_alarm_delete(self.conn, r["id"], {})["ok"])
        self.assertIsNone(app.one(self.conn, "SELECT * FROM alarm WHERE id=?", (r["id"],)))

    def test_12_空修改被拒绝(self):
        r = self.create()
        self.assertEqual(app.op_alarm_update(self.conn, r["id"], {})["error"], "没有需要修改的内容")


class T3_Flow(Base):
    def _dispatch(self):
        r = self.create()
        app.op_alarm_dispatch(self.conn, r["id"], {"dept": "机电车间"})
        o = app.one(self.conn, "SELECT * FROM work_order WHERE alarm_id=?", (r["id"],))
        return r, o

    def test_13_派单生成工单且按等级算时限(self):
        r, o = self._dispatch()
        self.assertEqual(o["dept"], "机电车间")
        self.assertEqual(o["priority"], "紧急")
        self.assertEqual(o["status"], "处置中")
        gap = (datetime.strptime(o["deadline"], "%Y-%m-%d %H:%M:%S")
               - datetime.strptime(o["created_at"], "%Y-%m-%d %H:%M:%S"))
        self.assertEqual(gap, timedelta(hours=db.DEADLINE_HOURS[3]))

    def test_14_派单后告警状态变处置中(self):
        r, _ = self._dispatch()
        self.assertEqual(app.one(self.conn, "SELECT status FROM alarm WHERE id=?", (r["id"],))["status"], "处置中")

    def test_15_重复派单被拒绝(self):
        r, _ = self._dispatch()
        self.assertEqual(app.op_alarm_dispatch(self.conn, r["id"], {})["error"],
                         "该告警已派发或已处置，不能重复派单")

    def test_16_派单后不允许修改和撤销(self):
        r, _ = self._dispatch()
        self.assertIn("只有“待派发”的告警可以修改", app.op_alarm_update(self.conn, r["id"], {"level": 1})["error"])
        self.assertIn("只有“待派发”的告警可以撤销", app.op_alarm_delete(self.conn, r["id"], {})["error"])

    def test_17_派单流水记录人工来源(self):
        r, o = self._dispatch()
        note = app.one(self.conn, "SELECT note FROM disposal_log WHERE work_order_id=? ORDER BY id", (o["id"],))["note"]
        self.assertIn("人工上报", note)
        self.assertIn("张伟", note)

    def test_18_处置说明为空被拒绝(self):
        r, o = self._dispatch()
        self.assertEqual(app.op_dispose(self.conn, o["id"], {"note": "  "})["error"], "处置说明不能为空")

    def test_19_处置后转待复核(self):
        r, o = self._dispatch()
        app.op_dispose(self.conn, o["id"], {"note": "已清理排水沟，水位回落"})
        self.assertEqual(app.one(self.conn, "SELECT status FROM work_order WHERE id=?", (o["id"],))["status"], "待复核")
        self.assertEqual(app.one(self.conn, "SELECT status FROM alarm WHERE id=?", (r["id"],))["status"], "待复核")

    def test_20_结案后双状态同步(self):
        r, o = self._dispatch()
        app.op_dispose(self.conn, o["id"], {"note": "已处置"})
        app.op_review(self.conn, o["id"], {"result": "复核通过"})
        row = app.one(self.conn, "SELECT * FROM work_order WHERE id=?", (o["id"],))
        self.assertEqual(row["status"], "已结案")
        self.assertIsNotNone(row["closed_at"])
        self.assertEqual(app.one(self.conn, "SELECT status FROM alarm WHERE id=?", (r["id"],))["status"], "已结案")

    def test_21_跳过处置直接结案被拒绝(self):
        r, o = self._dispatch()
        self.assertEqual(app.op_review(self.conn, o["id"], {})["error"], "只有待复核工单可以结案")


class T4_SimulatorAndStats(Base):
    def test_22_模拟器生成新告警(self):
        before = app.one(self.conn, "SELECT COUNT(*) c FROM alarm")["c"]
        r = app.sim_generate_one(self.conn)
        self.assertIsNotNone(r)
        self.assertTrue(r["alarm_no"].startswith("AL"))
        after = app.one(self.conn, "SELECT COUNT(*) c FROM alarm")["c"]
        self.assertEqual(after, before + 1)
        a = app.one(self.conn, "SELECT * FROM alarm WHERE alarm_no=?", (r["alarm_no"],))
        self.assertEqual((a["status"], a["source"]), ("待派发", "auto"))

    def test_23_模拟器按阈值定级(self):
        """等级必须和实测值对得上：3 级要超报警值，2 级落在预警与报警之间，1 级低于预警值"""
        for _ in range(60):
            r = app.sim_generate_one(self.conn)
            self.assertIsNotNone(r)
            a = app.one(self.conn, "SELECT * FROM alarm WHERE alarm_no=?", (r["alarm_no"],))
            p = app.one(self.conn, "SELECT * FROM monitor_point WHERE id=?", (a["point_id"],))
            if a["level"] == 3:
                self.assertGreaterEqual(a["value"], p["alarm_threshold"],
                                        "%s 判三级但数值没超报警值" % a["alarm_no"])
            elif a["level"] == 2:
                self.assertGreaterEqual(a["value"], p["warn_threshold"], a["alarm_no"])
                self.assertLess(a["value"], p["alarm_threshold"],
                                "%s 判二级但数值已超报警值" % a["alarm_no"])
            else:
                self.assertLess(a["value"], p["warn_threshold"], a["alarm_no"])

    def test_24_统计接口结构完整(self):
        d = app.api_stats(self.conn)
        for k in ("top_station", "level_dist", "dept", "status", "close_by_level", "overdue_rate"):
            self.assertIn(k, d)
        self.assertGreaterEqual(d["overdue_rate"], 0.0)

    def test_25_总览接口可直接渲染(self):
        d = app.api_overview(self.conn)
        self.assertEqual(len(d["trend"]), 14)
        self.assertEqual(len(d["station_status"]), 41)
        self.assertIn("avg_close_hours", d["kpi"])

    def test_26_按来源筛选只出人工记录(self):
        r = self.create()
        d = app.api_alarms(self.conn, {"source": "manual", "size": 50})
        self.assertTrue(all(x["source"] == "manual" for x in d["items"]))
        self.assertGreaterEqual(d["total"], 1)

    def test_27_关键字可查上报人(self):
        self.create(reporter="王小明")
        d = app.api_alarms(self.conn, {"keyword": "王小明", "size": 50})
        self.assertGreaterEqual(d["total"], 1)
        self.assertEqual(d["items"][0]["reporter"], "王小明")


class T5_AuditExport(Base):
    """第三轮新增：操作留痕、CSV 导出"""

    def test_28_新增事件会自动留痕(self):
        r = self.create()
        last = app.one(self.conn, "SELECT * FROM audit_log ORDER BY id DESC")
        self.assertEqual(last["act"], "新增事件")
        self.assertEqual(last["target"], r["alarm_no"])

    def test_29_留痕记录的是真实操作人(self):
        p = self.point("五块石", "积水")
        r = app.op_alarm_create(self.conn, {
            "point_id": p["id"], "level": 2, "value": 60.0,
            "reporter": "李静", "reporter_post": "站务员"}, "车控室值班员")
        row = app.one(self.conn, "SELECT * FROM audit_log WHERE target=? ORDER BY id DESC",
                      (r["alarm_no"],))
        self.assertEqual(row["actor"], "车控室值班员")

    def test_30_派单与结案全链路留痕(self):
        r = self.create()
        d = app.op_alarm_dispatch(self.conn, r["id"], {"dept": "客运部"}, "调度中心")
        self.assertTrue(d.get("ok"))
        acts = [x["act"] for x in app.rows(
            self.conn, "SELECT act FROM audit_log ORDER BY id DESC LIMIT 2")]
        self.assertIn("派单", acts)
        o = app.one(self.conn, "SELECT * FROM work_order WHERE id=?", (d["order_id"],))
        app.op_dispose(self.conn, o["id"], {"note": "已处置"}, "工务车间")
        app.op_review(self.conn, o["id"], {"result": "复核通过"}, "调度中心")
        acts = [x["act"] for x in app.rows(
            self.conn, "SELECT act FROM audit_log ORDER BY id DESC LIMIT 3")]
        self.assertIn("提交处置", acts)
        self.assertIn("复核结案", acts)

    def test_31_操作日志接口可按动作筛选(self):
        self.create()
        d = app.api_audit(self.conn, {"act": "新增事件", "size": "10"})
        self.assertTrue(all(x["act"] == "新增事件" for x in d["items"]))
        self.assertIn("新增事件", d["acts"])

    def test_32_导出CSV带表头与数据行(self):
        name, text = app.api_export_csv(self.conn, "alarms")
        self.assertTrue(name.endswith(".csv"))
        self.assertTrue(text.startswith("\ufeff"), "缺少 BOM，Excel 打开会乱码")
        lines = text.splitlines()
        self.assertIn("告警编号", lines[0])
        self.assertGreaterEqual(len(lines), 2)
        name2, text2 = app.api_export_csv(self.conn, "orders")
        self.assertIn("工单编号", text2.splitlines()[0])


class T6_Settings(Base):
    """第四轮新增：显示设置（存库，全站共用，改完立即生效）"""

    def test_33_设置默认值正确(self):
        s = app.get_settings(self.conn)
        self.assertEqual(s, {"trend_days": 14, "latest_count": 8,
                             "page_size": 10, "sim_interval": 30})
        d = app.api_settings(self.conn)
        self.assertEqual(d["options"]["trend_days"], [7, 14, 30])
        self.assertIn("只读", d["readonly_note"], "阈值与时限不该开放修改，页面要写明只读")

    def test_34_非法设置被拒绝(self):
        cases = [{"key": "trend_days", "value": 99},      # 不在白名单
                 {"key": "page_size", "value": 7},
                 {"key": "trend_days", "value": "abc"},   # 不是数字
                 {"key": "deleted", "value": 1}]          # 不存在的键
        for body in cases:
            self.assertTrue(app.op_settings_save(self.conn, body).get("error"), body)

    def test_35_改趋势天数后总览跟着变(self):
        app.op_settings_save(self.conn, {"key": "trend_days", "value": 7})
        d = app.api_overview(self.conn)
        self.assertEqual(len(d["trend"]), 7)
        self.assertEqual(d["trend_days"], 7)

    def test_36_改条数与每页条数生效(self):
        app.op_settings_save(self.conn, {"key": "latest_count", "value": 5})
        self.assertLessEqual(len(app.api_overview(self.conn)["latest_alarms"]), 5)
        app.op_settings_save(self.conn, {"key": "page_size", "value": 20})
        self.assertEqual(app.api_alarms(self.conn, {"page": 1})["size"], 20)
        self.assertEqual(app.api_orders(self.conn, {"page": 1})["size"], 20)

    def test_37_恢复默认且模拟间隔即时生效(self):
        app.op_settings_save(self.conn, {"key": "sim_interval", "value": 10})
        self.assertEqual(app.SIM["interval"], 10, "设置改完应立即影响模拟器，不用重启")
        app.op_settings_save(self.conn, {"reset": True})
        self.assertEqual(app.get_settings(self.conn), app.SET_DEFAULT_AS_DICT)
        self.assertEqual(app.SIM["interval"], 30)


class T7_Auth(Base):
    """第五轮新增：公网只读 + 登录后才能删改"""

    IP = "10.0.0.9"

    def setUp(self):
        super().setUp()
        app.LOGIN_FAIL.clear()

    def admin_pwd(self):
        with open(app.ADMIN_FILE, encoding="utf-8-sig") as f:
            return re.search(r"密\s*码：(\S+)", f.read()).group(1)

    def test_38_首次启动生成管理员且密码可校验(self):
        app.ensure_admin(self.conn)
        u = app.one(self.conn, "SELECT * FROM users WHERE username='admin'")
        self.assertIsNotNone(u)
        self.assertTrue(os.path.isfile(app.ADMIN_FILE), "账号文件没生成，用户不知道密码")
        self.assertTrue(app.hmac.compare_digest(app.pwd_digest(self.admin_pwd(), u["salt"]),
                                                u["pwd_hash"]))

    def test_39_错误密码被拒且连续五次锁定(self):
        app.ensure_admin(self.conn)
        for i in range(app.LOGIN_MAX_FAIL):
            r = app.login_user(self.conn, {"username": "admin", "password": "wrong%d" % i}, self.IP)
            self.assertEqual(r["error"], "账号或密码不正确")
        r = app.login_user(self.conn, {"username": "admin", "password": "x"}, self.IP)
        self.assertTrue(r.get("locked"))
        self.assertIn("登录失败次数过多", r["error"])

    def test_40_登录成功拿到会话且过期自动失效(self):
        app.ensure_admin(self.conn)
        r = app.login_user(self.conn, {"username": "admin", "password": self.admin_pwd()}, self.IP)
        self.assertTrue(r.get("ok"))
        sid = r["sid"]
        self.assertEqual(app.session_of(sid)["user"], "admin")
        self.assertTrue(app.api_me(sid)["logged_in"])
        app.SESSIONS[sid]["expire"] = datetime.now() - timedelta(seconds=1)
        self.assertIsNone(app.session_of(sid), "过期会话必须失效")
        self.assertFalse(app.api_me(sid)["logged_in"])

    def test_41_改密码要校验原密码并踢掉旧会话(self):
        app.ensure_admin(self.conn)
        sid1 = app.login_user(self.conn, {"username": "admin", "password": self.admin_pwd()}, self.IP)["sid"]
        sid2 = app.login_user(self.conn, {"username": "admin", "password": self.admin_pwd()}, self.IP)["sid"]
        self.assertEqual(app.change_password(self.conn, sid1, {"old": "nope", "new": "abcdefgh"}, "admin")["error"],
                         "原密码不正确")
        self.assertEqual(app.change_password(self.conn, sid1, {"old": self.admin_pwd(), "new": "123"}, "admin")["error"],
                         "新密码至少 8 位")
        self.assertTrue(app.change_password(self.conn, sid1,
                                            {"old": self.admin_pwd(), "new": "NewPass2026"}, "admin").get("ok"))
        self.assertIsNone(app.session_of(sid2), "改密码后其他会话应失效")
        self.assertIsNotNone(app.session_of(sid1), "当前会话应保留")

    def test_42_静态文件不允许路径穿越(self):
        self.assertIsNone(app.safe_static_path("../app.py"))
        self.assertIsNone(app.safe_static_path("../../data/metro.db"))
        p = app.safe_static_path("app.js")
        self.assertTrue(p and p.endswith("app.js"))


def main():
    try:
        unittest.main(verbosity=2 if "-v" in sys.argv else 1, exit=False)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
