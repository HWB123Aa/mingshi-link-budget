# -*- coding: utf-8 -*-
"""
鸣矢无线链路预算软件 V1.0
Mingshi Link Budget Tool

面向通信工程人员与射频爱好者的无线链路预算、传播损耗与降雨可用度估算工具。
计算参考：ITU-R P.525 / P.526 / P.530 / P.676 / P.838、YD/T 2721-2014
运行环境：Windows 优先、兼容其他桌面平台，Python 3.8+，仅使用标准库 tkinter，无第三方依赖。

模块划分：
    1. 计算核心   —— 纯函数，不含界面元素，可单独调用验算
    2. 单位换算与辅助公式 —— 距离单位换算、天线增益、噪声底、菲涅尔区、功率反算
    3. 参数校验   —— 独立的输入解析与合法性判定
    4. 历史存储   —— history.json 读写，原子落盘，损坏容错
    5. CSV 导出   —— utf-8-sig 编码，Excel 直接打开不乱码
    6. 批量计算   —— 读入 CSV 逐行预算，结果另存 CSV
    7. 运行日志   —— mingshi.log 追加写入，记录计算、保存、删除、导出
    8. 图像导出   —— 纯标准库 PNG 编码 + Windows GDI 抓取画布
    9. 界面层     —— tkinter 七标签布局，只负责展示、绘图与交互

版权与来源说明：
    本程序为作者独立编写，未复制、未引入任何第三方源码或运行时库；
    代码中的计算公式均为公开工程标准（ITU-R P.525 / P.838 / P.676、
    YD/T 2721-2014 等）的独立实现，单位换算、校验、绘图与界面逻辑亦为自研。
"""

APP_NAME = "鸣矢无线链路预算软件"
APP_VERSION = "1.0"

# ----------------------------------------------------------------------------
# 一、计算核心
# ----------------------------------------------------------------------------

import math

# 全局下限钳制常量：所有公式入口用它防止 0 / 空 输入让 log10 / 除法产生 Infinity / NaN
EPS = 1e-9


def _finite(value, default=0.0):
    """把任意输入归一化为有限 float；NaN / Inf / None / 非数字一律回退为 default。
    在公式入口处钳制，阻止非有限值沿计算链扩散并污染展示结果（工程计算口径约束）。"""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def free_space_loss(freq_mhz, dist_km):
    """自由空间损耗 FSPL(dB) = 32.45 + 20lg f(MHz) + 20lg d(km)"""
    f = max(_finite(freq_mhz, EPS), EPS)
    d = max(_finite(dist_km, EPS), EPS)
    return 32.45 + 20.0 * math.log10(f) + 20.0 * math.log10(d)


def calc_eirp(pt_dbm, gt_dbi, feed_loss_db):
    """等效全向辐射功率 EIRP(dBm) = 发射功率 + 发射天线有效增益 - 馈线损耗"""
    return pt_dbm + gt_dbi - feed_loss_db


def calc_rx_power(eirp_dbm, gr_dbi, fspl_db):
    """接收功率 Pr(dBm) = EIRP + 接收天线增益 - 自由空间损耗"""
    return eirp_dbm + gr_dbi - fspl_db


def calc_margin(pr_dbm, sensitivity_dbm):
    """链路余量(dB) = 接收功率 - 接收灵敏度"""
    return pr_dbm - sensitivity_dbm


def judge_link(margin_db):
    """链路判定：余量 > 0 充足，余量 <= 0 不足"""
    return "链路余量充足" if margin_db > 0 else "链路余量不足"


def max_distance_km(freq_mhz, pt_dbm, gt_dbi, gr_dbi, loss_db, sens_dbm,
                    extra_loss_db=0.0, path_config=None):
    """反算余量为 0 dB 的最大距离（km）。

    无传播配置时使用 FSPL 闭式解；启用雨衰、绕射或两径反射后，损耗会随距离
    变化且可能出现多个交点，改为对数扫描并取最远的一个 0 dB 交点。
    """
    f = max(_finite(freq_mhz, 0.0), EPS)
    if f <= EPS:
        return None
    if path_config:
        args = (pt_dbm, gt_dbi, gr_dbi, loss_db, sens_dbm)
        lo, hi, samples = 1e-6, 1e6, 180
        previous_d = lo
        previous_m = margin_at_distance(f, lo, *args, extra_loss_db=extra_loss_db,
                                        path_config=path_config)
        bracket = None
        for i in range(1, samples + 1):
            current_d = 10.0 ** (math.log10(lo) + (math.log10(hi) - math.log10(lo)) * i / samples)
            current_m = margin_at_distance(f, current_d, *args,
                                           extra_loss_db=extra_loss_db, path_config=path_config)
            if previous_m == 0.0:
                bracket = (previous_d, previous_d)
            elif previous_m * current_m < 0.0:
                bracket = (previous_d, current_d)
            previous_d, previous_m = current_d, current_m
        if bracket is None:
            return None
        left, right = bracket
        if left == right:
            return left
        left_margin = margin_at_distance(f, left, *args, extra_loss_db=extra_loss_db,
                                         path_config=path_config)
        for _i in range(60):
            middle = math.sqrt(left * right)
            margin = margin_at_distance(f, middle, *args, extra_loss_db=extra_loss_db,
                                        path_config=path_config)
            if left_margin * margin <= 0.0:
                right = middle
            else:
                left = middle
                left_margin = margin
        return math.sqrt(left * right)

    total_loss = _finite(loss_db, 0.0) + _finite(extra_loss_db, 0.0)
    budget = (_finite(pt_dbm, 0.0) + _finite(gt_dbi, 0.0) - total_loss
              + _finite(gr_dbi, 0.0) - _finite(sens_dbm, 0.0))
    exponent = (budget - 32.45 - 20.0 * math.log10(f)) / 20.0
    if not math.isfinite(exponent):
        return None
    try:
        res = 10.0 ** exponent
    except OverflowError:
        return None
    return res if math.isfinite(res) else None


def margin_at_distance(freq_mhz, dist_km, pt_dbm, gt_dbi, gr_dbi, loss_db, sens_dbm,
                       extra_loss_db=0.0, path_config=None):
    """给定距离下的链路余量，供曲线取点使用。"""
    return run_budget(freq_mhz, dist_km, pt_dbm, gt_dbi, gr_dbi, loss_db, sens_dbm,
                      extra_loss_db, path_config=path_config)["margin"]


def run_budget(freq_mhz, dist_km, pt_dbm, gt_dbi, gr_dbi, loss_db, sens_dbm,
               extra_loss_db=0.0, path_config=None):
    """完成链路预算，返回统一的收支与传播分量字典。

    馈线损耗只影响 EIRP；雨衰、大气、绕射与地面反射属于路径损耗，不再误计入
    EIRP。方向图给出相对主轴增益，分别叠加到发、收天线增益上。
    """
    freq_mhz = max(_finite(freq_mhz, EPS), EPS)
    dist_km = max(_finite(dist_km, EPS), EPS)
    pt_dbm = _finite(pt_dbm, 0.0)
    gt_dbi = _finite(gt_dbi, 0.0)
    gr_dbi = _finite(gr_dbi, 0.0)
    loss_db = _finite(loss_db, 0.0)
    sens_dbm = _finite(sens_dbm, 0.0)
    fixed_extra = _finite(extra_loss_db, 0.0)

    path = propagation_losses(freq_mhz, dist_km, path_config)
    tx_pattern = path["tx_pattern_gain_db"]
    rx_pattern = path["rx_pattern_gain_db"]
    fspl = free_space_loss(freq_mhz, dist_km)
    eirp = calc_eirp(pt_dbm, gt_dbi + tx_pattern, loss_db)
    pr = calc_rx_power(eirp, gr_dbi + rx_pattern, fspl + path["path_loss_db"] + fixed_extra)
    margin = calc_margin(pr, sens_dbm)
    equivalent_path_loss = fixed_extra + path["path_loss_db"] - tx_pattern - rx_pattern
    result = {
        "fspl": fspl,
        "eirp": eirp,
        "pr": pr,
        "margin": margin,
        "verdict": judge_link(margin),
        "extra_loss": equivalent_path_loss,
        "total_loss": loss_db + equivalent_path_loss,
    }
    result.update(path)
    return result


# ----------------------------------------------------------------------------
# 二、单位换算与辅助公式
# ----------------------------------------------------------------------------

# 传输距离可选单位：(显示名, 换算到 km 的系数)
DIST_UNITS = [("km", 1.0), ("m", 0.001), ("mi", 1.609344), ("ft", 0.0003048)]
DIST_UNIT_MAP = dict(DIST_UNITS)
SPEED_OF_LIGHT = 299792458.0


def distance_to_km(value, unit):
    """把用户输入的距离换算到 km；未知单位按 km 处理"""
    return value * DIST_UNIT_MAP.get(unit, 1.0)


# 发射功率可选单位：(显示名, 每单位折合多少 mW)；dBm 单独按对数换算
POWER_UNITS = [("dBm", None), ("W", 1000.0), ("mW", 1.0)]
POWER_UNIT_MAP = dict(POWER_UNITS)


def power_to_dbm(value, unit):
    """把用户输入的发射功率换算到 dBm；未知单位按 dBm 处理。
    W / mW 为线性功率，必须大于 0；1 W = 1000 mW = 30 dBm。"""
    factor = POWER_UNIT_MAP.get(unit)
    if factor is None:
        return value
    if value <= 0:
        raise ValueError("功率必须大于 0")
    return 10.0 * math.log10(value * factor)


# 工作频段可选单位：(显示名, 换算到 MHz 的系数)
FREQ_UNITS = [("MHz", 1.0), ("GHz", 1000.0)]
FREQ_UNIT_MAP = dict(FREQ_UNITS)


def freq_to_mhz(value, unit):
    """把用户输入的频率换算到 MHz；未知单位按 MHz 处理"""
    return value * FREQ_UNIT_MAP.get(unit, 1.0)


def wavelength_m(freq_mhz):
    """波长 λ(m) = c / f，频率需大于 0"""
    f = max(_finite(freq_mhz, 0.0), EPS)
    if f <= EPS:
        return None
    return SPEED_OF_LIGHT / (f * 1e6)


def parabolic_gain_dbi(diameter_m, freq_mhz, efficiency=0.55):
    """抛物面天线增益 G(dBi) = 10lg(η(πD/λ)²)，口径、频率需大于 0，效率取 0~1"""
    d = max(_finite(diameter_m, 0.0), EPS)
    f = max(_finite(freq_mhz, 0.0), EPS)
    eff = max(min(_finite(efficiency, 0.55), 1.0), EPS)
    if d <= EPS or f <= EPS:
        return None
    lam = wavelength_m(f)
    if lam is None or lam <= EPS:
        return None
    val = eff * (math.pi * d / lam) ** 2
    if val <= 0 or not math.isfinite(val):
        return None
    return 10.0 * math.log10(val)


K_BOLTZMANN = 1.380649e-23      # 玻尔兹曼常数 J/K
REF_TEMPERATURE_K = 290.0       # 噪声温度参考值


def noise_floor_dbm(bandwidth_hz, noise_figure_db=0.0):
    """热噪声底 N(dBm) = 10lg(kTB) + NF，290 K 下 1 Hz 约为 -173.98 dBm"""
    bw = max(_finite(bandwidth_hz, 0.0), EPS)
    if bw <= EPS:
        return None
    nf = _finite(noise_figure_db, 0.0)
    ktb_mw = K_BOLTZMANN * REF_TEMPERATURE_K * bw * 1000.0
    if ktb_mw <= 0 or not math.isfinite(ktb_mw):
        return None
    return 10.0 * math.log10(ktb_mw) + nf


def sensitivity_dbm(bandwidth_hz, noise_figure_db, snr_db):
    """可解调灵敏度 = 噪声底 + 所需信噪比"""
    floor = noise_floor_dbm(bandwidth_hz, noise_figure_db)
    if floor is None:
        return None
    return floor + snr_db


def fresnel_radius_m(freq_mhz, d1_km, d2_km):
    """第一菲涅尔区半径 F1(m) = sqrt(λ d1 d2 / (d1+d2))，d1、d2 为该点两侧路径长度"""
    f = max(_finite(freq_mhz, 0.0), EPS)
    d1 = max(_finite(d1_km, 0.0), EPS)
    d2 = max(_finite(d2_km, 0.0), EPS)
    if f <= EPS or d1 <= EPS or d2 <= EPS:
        return None
    lam = wavelength_m(f)
    if lam is None:
        return None
    lam_km = lam / 1000.0
    val = lam_km * d1 * d2 / (d1 + d2)
    if val < 0 or not math.isfinite(val):
        return None
    return math.sqrt(val) * 1000.0


def required_tx_power_dbm(target_margin_db, fspl_db, gt_dbi, gr_dbi, loss_db, sens_dbm):
    """反算：在给定距离上要拿到目标余量，发射功率至少需要多少 dBm
    由 M = Pt + Gt - L + Gr - S - FSPL 解出 Pt。"""
    return (_finite(target_margin_db, 0.0) + _finite(fspl_db, 0.0)
            + _finite(sens_dbm, 0.0) - _finite(gr_dbi, 0.0)
            - _finite(gt_dbi, 0.0) + _finite(loss_db, 0.0))


# ----------------------------------------------------------------------------
# 三、参数校验
# ----------------------------------------------------------------------------

import re

_NUMBER_PATTERN = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")

# key, 中文名, 单位, 是否允许负值, 是否必须大于 0, 是否允许为 0
PARAM_SPECS = [
    ("freq", "工作频段", "MHz", True, True, False),
    ("dist", "传输距离", "km", True, True, False),
    ("pt", "发射功率", "dBm", True, False, True),
    ("gt", "发射天线增益", "dBi", True, False, True),
    ("gr", "接收天线增益", "dBi", True, False, True),
    ("loss", "馈线及附加总损耗", "dB", False, False, True),
    ("sens", "接收灵敏度", "dBm", True, False, True),
]

SPEC_MAP = {item[0]: item for item in PARAM_SPECS}

# 常用场景预设：一键填七项参数，减少重复输入
PRESETS = [
    ("2.4G 城区", {"freq": 2400, "dist": 1, "pt": 20, "gt": 18,
                  "gr": 18, "loss": 2, "sens": -95}, "城区 2.4G 视距回传"),
    ("5.8G 桥接", {"freq": 5800, "dist": 10, "pt": 25, "gt": 24,
                  "gr": 20, "loss": 2.5, "sens": -90}, "郊区 5.8G 桥接"),
    ("433M 传感", {"freq": 433, "dist": 2, "pt": 10, "gt": 3,
                  "gr": 2, "loss": 0.5, "sens": -105}, "农田 433M 传感回传"),
    ("28G 毫米波", {"freq": 28000, "dist": 0.5, "pt": 15, "gt": 30,
                   "gr": 28, "loss": 1.5, "sens": -80}, "城区 28G 毫米波短距"),
]

# 理论极端场景参考区间（仅提示，不拦截计算）
EXTREME_RANGES = {
    "freq": (1.0, 100000.0),
    "dist": (0.001, 10000.0),
    "pt": (-100.0, 100.0),
    "gt": (-30.0, 60.0),
    "gr": (-30.0, 60.0),
    "loss": (0.0, 100.0),
    "sens": (-150.0, 10.0),
}


class ParamError(ValueError):
    """参数校验失败，携带字段 key 便于界面定位"""

    def __init__(self, key, message):
        super().__init__(message)
        self.key = key
        self.message = message


def parse_number(key, text):
    """解析单个参数文本，非法输入抛出 ParamError"""
    spec = SPEC_MAP[key]
    label = spec[1]

    if text is None:
        text = ""
    raw = str(text).strip()

    if raw == "":
        raise ParamError(key, _("请输入%s") % _(label))

    # 全角数字与全角负号统一转半角，再判断格式
    normalized = raw.replace("－", "-").replace("＋", "+")
    normalized = normalized.replace("．", ".")
    normalized = normalized.replace("Ｅ", "E").replace("ｅ", "e")
    for ch in "０１２３４５６７８９":
        normalized = normalized.replace(ch, str("０１２３４５６７８９".index(ch)))

    if not _NUMBER_PATTERN.match(normalized):
        raise ParamError(key, _("%s只能填数字") % _(label))

    try:
        value = float(normalized)
    except ValueError:
        raise ParamError(key, _("%s格式不正确") % _(label))

    if math.isinf(value) or math.isnan(value):
        raise ParamError(key, _("%s数值超出可计算范围") % _(label))

    if spec[4] and value <= 0:
        raise ParamError(key, _("%s必须大于 0") % _(label))
    if not spec[3] and value < 0:
        raise ParamError(key, _("%s不能为负数") % _(label))

    return value


def validate_inputs(raw_values):
    """批量校验，返回 (数值字典, 错误字典)"""
    values = {}
    errors = {}
    for key, _label, _unit, _allow_neg, _positive, _allow_zero in PARAM_SPECS:
        try:
            values[key] = parse_number(key, raw_values.get(key, ""))
        except ParamError as exc:
            errors[key] = exc.message
    return values, errors


def check_extreme(values):
    """判断是否落入理论极端区间，返回提示语句或空字符串"""
    hits = []
    for key, (low, high) in EXTREME_RANGES.items():
        if key not in values:
            continue
        value = values[key]
        if value < low or value > high:
            hits.append(SPEC_MAP[key][1])
    if not hits:
        return ""
    return (_("%s 已超出常规工程区间，属于理论极端场景，结果仅供理论参考。")
            % _("、").join(_(h) for h in hits))


# ----------------------------------------------------------------------------
# 四、历史存储
# ----------------------------------------------------------------------------

import json
import os
import sys
import tempfile
from datetime import datetime

HISTORY_FILE = "history.json"
ICON_FILE = "mingshi.ico"
LOG_FILE = "mingshi.log"
LOG_MAX_BYTES = 300 * 1024   # 超过 300KB 自动只保留最近 300 行
LOG_TAIL_LINES = 300


def app_dir():
    """取程序所在目录：打包后为 exe 同级，源码运行时为脚本同级"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def resource_path(name):
    """取只读资源：打包后从解包目录读取，源码运行时从脚本同级读取"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, name)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), name)


_DATA_DIR_CACHE = None


def data_dir():
    """可写的用户数据目录。

    绿色版优先把历史 / 设置 / 日志写在程序同级目录；若该目录不可写
    （例如装在 Program Files 下），自动退回 %APPDATA%\\MingshiLinkBudget
    或用户主目录，避免保存功能整体失效。
    """
    global _DATA_DIR_CACHE
    if _DATA_DIR_CACHE:
        return _DATA_DIR_CACHE
    base = app_dir()
    try:
        probe = os.path.join(base, ".write_probe")
        with open(probe, "w", encoding="utf-8") as fp:
            fp.write("ok")
        os.remove(probe)
        _DATA_DIR_CACHE = base
        return base
    except OSError:
        home = os.environ.get("APPDATA") or os.path.expanduser("~")
        fallback = os.path.join(home, "MingshiLinkBudget")
        try:
            os.makedirs(fallback, exist_ok=True)
            _DATA_DIR_CACHE = fallback
            return fallback
        except OSError:
            _DATA_DIR_CACHE = base
            return base


def history_path():
    return os.path.join(data_dir(), HISTORY_FILE)


def _backup_corrupt(path):
    """检测到历史文件损坏时，先复制一份带时间戳的备份，避免后续保存把原数据覆盖丢失"""
    try:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup = path + ".corrupt_%s" % stamp
        if os.path.exists(path):
            with open(path, "rb") as src, open(backup, "wb") as dst:
                dst.write(src.read())
    except OSError:
        pass


_record_id_counter = 0


def _next_record_id(now):
    """生成带微秒时间戳与自增后缀的唯一 id，避免批量紧密保存时碰撞"""
    global _record_id_counter
    _record_id_counter = (_record_id_counter + 1) % 10000
    return "%s%04d" % (now.strftime("%Y%m%d%H%M%S%f"), _record_id_counter)


import contextlib


@contextlib.contextmanager
def _history_lock():
    """跨进程互斥：多开实例同时写历史时串行化，避免后写覆盖先写。

    以 history.json.lock 作为锁文件；平台不支持加锁时退化为无锁执行。
    """
    lock_path = history_path() + ".lock"
    handle = None
    try:
        handle = open(lock_path, "a+b")
    except OSError:
        yield
        return
    locked = False
    try:
        if sys.platform == "win32":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        locked = True
        yield
    finally:
        try:
            if locked and sys.platform == "win32":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            elif locked:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        handle.close()


def history_update(mutate):
    """加锁读取 → 修改 → 原子写回，返回更新后的完整记录列表。"""
    with _history_lock():
        records = mutate(load_history())[-HISTORY_LIMIT:]
        save_history(records)
    return records


def load_history():
    """读取历史记录；文件缺失、损坏、格式异常均返回空列表，不抛异常打断软件"""
    path = history_path()
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
    except (OSError, ValueError):
        _backup_corrupt(path)
        return []
    if not isinstance(data, list):
        _backup_corrupt(path)
        return []
    records = []
    for item in data:
        if isinstance(item, dict) and "freq" in item and "margin" in item:
            records.append(item)
    return records


def save_history(records):
    """原子写入：先写临时文件再替换，避免写一半断电导致文件损坏。
    超过 HISTORY_LIMIT 时只保留最新的若干条，防止文件无限膨胀。"""
    path = history_path()
    records = records[-HISTORY_LIMIT:]
    directory = os.path.dirname(path)
    tmp_path = None
    try:
        os.makedirs(directory, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".history_", suffix=".tmp", dir=directory)
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            json.dump(records, fp, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    except OSError:
        try:
            if tmp_path and os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise


def make_record(name, values, result, dist_input=None, dist_unit="km",
                pt_input=None, pt_unit="dBm", freq_input=None, freq_unit="MHz",
                env=None, bidir=None, advanced=None):
    """组装一条历史记录；dist、pt、freq 统一存 km / dBm / MHz，另记输入值与单位便于原样回填"""
    if dist_input is None:
        dist_input = values["dist"]
    if pt_input is None:
        pt_input = values["pt"]
    if freq_input is None:
        freq_input = values["freq"]
    now = datetime.now()
    return {
        "id": _next_record_id(now),
        "time": now.strftime("%Y-%m-%d %H:%M:%S"),
        "name": name,
        "freq": round(values["freq"], 6),
        "freq_input": round(freq_input, 6),
        "freq_unit": freq_unit,
        "dist": round(values["dist"], 6),
        "dist_input": round(dist_input, 6),
        "dist_unit": dist_unit,
        "pt": round(values["pt"], 6),
        "pt_input": round(pt_input, 6),
        "pt_unit": pt_unit,
        "gt": round(values["gt"], 6),
        "gr": round(values["gr"], 6),
        "loss": round(values["loss"], 6),
        "sens": round(values["sens"], 6),
        "fspl": round(result["fspl"], 4),
        "eirp": round(result["eirp"], 4),
        "pr": round(result["pr"], 4),
        "margin": round(result["margin"], 4),
        "extra_loss": round(result.get("extra_loss", 0.0), 4),
        "rain_loss": round(result.get("rain_loss", 0.0), 4),
        "gas_loss": round(result.get("gas_loss", 0.0), 4),
        "diffraction_loss": round(result.get("diffraction_loss", 0.0), 4),
        "two_ray_loss": round(result.get("two_ray_loss", 0.0), 4),
        "fade_margin": round(result.get("fade_margin", 0.0), 4),
        "tx_pattern_gain": round(result.get("tx_pattern_gain_db", 0.0), 4),
        "rx_pattern_gain": round(result.get("rx_pattern_gain_db", 0.0), 4),
        "rain_availability": (round(result["rain_availability"], 6)
                              if result.get("rain_availability") is not None else None),
        "env": env or {},
        "bidir": bidir or {},
        "advanced": advanced or {},
        "verdict": result["verdict"],
    }


# ----------------------------------------------------------------------------
# 五、CSV 导出
# ----------------------------------------------------------------------------

import csv

CSV_HEADERS = [
    "记录时间", "场景名称", "工作频段(MHz)", "传输距离(km)", "发射功率(dBm)",
    "发射天线增益(dBi)", "接收天线增益(dBi)", "馈线及附加损耗(dB)", "接收灵敏度(dBm)",
    "自由空间损耗(dB)", "EIRP(dBm)", "接收功率(dBm)", "链路余量(dB)", "链路判定",
    "输入距离", "距离单位", "输入功率", "功率单位", "输入频率", "频率单位",
    "传播等效附加损耗(dB)", "雨衰(dB)", "大气吸收(dB)", "绕射损耗(dB)",
    "两径修正(dB)", "多径裕量(dB)", "发射方向图增益(dB)", "接收方向图增益(dB)",
    "降雨可用度(%)", "A→B 链路余量(dB)", "B→A 链路余量(dB)",
]

CSV_KEYS = ["time", "name", "freq", "dist", "pt", "gt", "gr", "loss", "sens",
            "fspl", "eirp", "pr", "margin", "verdict", "dist_input", "dist_unit",
            "pt_input", "pt_unit", "freq_input", "freq_unit", "extra_loss",
            "rain_loss", "gas_loss", "diffraction_loss", "two_ray_loss", "fade_margin",
            "tx_pattern_gain", "rx_pattern_gain", "rain_availability", "margin_ab", "margin_ba"]


def export_csv(path, records):
    """导出历史记录，utf-8-sig 编码保证 Excel 中文不乱码"""
    with open(path, "w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow([_(h) for h in CSV_HEADERS])
        for rec in records:
            row = [rec.get(key, "") for key in CSV_KEYS]
            # 老记录没有输入距离与单位，按 km 补齐，保证列数一致
            if row[14] == "":
                row[14] = rec.get("dist", "")
            if row[15] == "":
                row[15] = "km"
            # 同理，老记录没有输入功率与单位，按 dBm 补齐
            if row[16] == "":
                row[16] = rec.get("pt", "")
            if row[17] == "":
                row[17] = "dBm"
            if row[18] == "":
                row[18] = rec.get("freq", "")
            if row[19] == "":
                row[19] = "MHz"
            writer.writerow(row)
    return len(records)


# ----------------------------------------------------------------------------
# 六、批量计算
# ----------------------------------------------------------------------------

BATCH_LIMIT = 2000   # 单次最多处理的行数，避免超大文件长时间无响应
HISTORY_LIMIT = 5000  # 归档最多保留的记录条数，超出时丢弃最旧的记录
BATCH_KEYS = [spec[0] for spec in PARAM_SPECS]   # 频段、距离、功率、发增益、收增益、损耗、灵敏度


def _read_batch_rows(path):
    """读入批量 CSV，依次尝试 utf-8-sig 与 GBK；返回二维文本列表"""
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            with open(path, "r", encoding=encoding, newline="") as fp:
                return list(csv.reader(fp))
        except UnicodeDecodeError:
            continue
    raise ValueError(_("文件编码无法识别，请另存为 UTF-8 或 GBK 编码的 CSV"))


def batch_calculate(path, path_config=None):
    """读入 CSV 逐行计算，返回 (记录列表, 错误列表)。

    path_config 为当前界面的传播配置；每一行会按自身距离重新计算传播损耗。

    支持三种列序：
        9 列：场景名称, 频段, 距离, 发射功率, 发射增益, 接收增益, 损耗, 灵敏度, 距离单位
        8 列：省略距离单位（按 km）
        7 列：再省略场景名称
    首行若不是数字则按表头跳过；逐行独立校验，错误不影响其他行。
    """
    rows = _read_batch_rows(path)
    records = []
    errors = []
    header_checked = False

    for idx, row in enumerate(rows):
        line_no = idx + 1
        if len(records) + len(errors) >= BATCH_LIMIT:
            errors.append((line_no, _("已达单次处理上限 %d 行，其余行未计算") % BATCH_LIMIT))
            break

        cells = [cell.strip() for cell in row]
        if not any(cells):
            continue
        if len(cells) >= 9:
            name, params, unit = cells[0], cells[1:8], cells[8]
        elif len(cells) == 8:
            name, params, unit = cells[0], cells[1:8], "km"
        elif len(cells) == 7:
            name, params, unit = "", cells, "km"
        else:
            errors.append((line_no, _("列数不足，需要 7 列、8 列或 9 列")))
            continue

        if unit not in DIST_UNIT_MAP:
            errors.append((line_no, _("距离单位只能是 km / m / mi / ft")))
            continue

        raw = dict(zip(BATCH_KEYS, params))

        # 首行尝试当表头跳过：频段一格解析失败即认定是表头
        if not header_checked and idx == 0:
            header_checked = True
            try:
                parse_number("freq", raw["freq"])
            except ParamError:
                continue

        values, row_errors = validate_inputs(raw)
        if row_errors:
            errors.append((line_no, next(iter(row_errors.values()))))
            continue

        dist_input = values["dist"]
        values["dist"] = distance_to_km(dist_input, unit)

        result = run_budget(values["freq"], values["dist"], values["pt"],
                            values["gt"], values["gr"], values["loss"], values["sens"],
                            path_config=path_config)
        config = path_config if isinstance(path_config, dict) else {}
        records.append(make_record(name or _("批量第 %d 行") % line_no, values, result,
                                   dist_input=dist_input, dist_unit=unit,
                                   env=config.get("env"), advanced=config.get("advanced")))

    return records, errors


# ----------------------------------------------------------------------------
# 七、运行日志
# ----------------------------------------------------------------------------

def log_path():
    return os.path.join(data_dir(), LOG_FILE)


def log_write(action, detail=""):
    """追加一条运行日志：时间 | 操作 | 详情。
    日志只用于本地留痕，任何写入异常都静默跳过，不影响主流程。"""
    line = "%s | %s | %s" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), action, detail)
    path = log_path()
    try:
        _rotate_log(path)
        with open(path, "a", encoding="utf-8") as fp:
            fp.write(line + "\n")
    except OSError:
        pass
    return line


def _rotate_log(path):
    """日志超过上限时截取最近若干行重写，避免文件无限增长"""
    try:
        if os.path.getsize(path) <= LOG_MAX_BYTES:
            return
        lines = read_log_tail(LOG_TAIL_LINES)
        with open(path, "w", encoding="utf-8") as fp:
            fp.write("\n".join(lines) + ("\n" if lines else ""))
    except OSError:
        pass


def read_log_tail(limit=LOG_TAIL_LINES):
    """读取日志末尾若干行；文件不存在或读取失败返回空列表"""
    path = log_path()
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as fp:
            lines = [line.rstrip("\n") for line in fp]
    except (OSError, UnicodeDecodeError):
        return []
    return lines[-limit:]


def clear_log():
    """清空日志文件"""
    path = log_path()
    with open(path, "w", encoding="utf-8") as fp:
        fp.write("")


# ----------------------------------------------------------------------------
# 七·补、环境与路径损耗模型（雨衰 / 大气吸收 / 菲涅尔遮挡 / 线缆损耗 / 双向预算 / 批量总结）
# ----------------------------------------------------------------------------
# 说明：以下模型为面向“方案初筛”的工程简化实现，口径已在说明文档中标注；
# 输入全部做下限钳制，避免 0/空 导致 Infinity / NaN 沿计算链扩散。

# ITU-R 雨区 → 年平均 0.1% 时间超过的降雨率 R0.1（mm/h），仅作默认值，用户可手改
RAIN_ZONES = [
    ("干旱区", 8.0), ("东北/西北", 18.0), ("华北", 28.0), ("华中", 40.0),
    ("华东", 45.0), ("华南", 55.0), ("西南", 50.0), ("赤道/多雨", 65.0),
]
RAIN_ZONE_MAP = dict(RAIN_ZONES)

# 常见线缆：{频率(MHz): 每 100 英尺损耗(dB)}，在对数坐标下插值，线性外推
CABLE_LOSS_TABLE = {
    # 单位：dB / 100 ft（100 ft = 30.48 m）；取厂商典型值，按频率对数插值
    "RG-58C/U":   {100: 4.9, 1000: 21.5, 2400: 32.2, 5800: 51.6},
    "RG-8X":      {100: 3.6, 1000: 13.5, 2400: 23.1, 5800: 40.9},
    "RG-213/U":   {100: 2.2, 1000: 8.3, 2400: 15.2, 5800: 28.6},
    "LMR-240":    {100: 1.9, 1000: 8.2, 2400: 12.9, 5800: 20.4},
    "LMR-400":    {100: 1.2, 1000: 4.2, 2400: 6.8, 5800: 10.8},
    "LMR-600":    {100: 0.75, 1000: 2.7, 2400: 4.4, 5800: 7.3},
    '1/2" 馈管':  {100: 0.66, 1000: 2.23, 2400: 3.7, 5800: 5.9},
    '7/8" 馈管':  {100: 0.36, 1000: 1.25, 2400: 2.1, 5800: 3.3},
    '1-5/8" 馈管': {100: 0.23, 1000: 0.78, 2400: 1.3, 5800: 2.0},
}
_FEET_TO_M = 0.3048         # 100 ft = 30.48 m

EARTH_RADIUS_KM = 6371.0
EARTH_RADIUS_EFF_KM = EARTH_RADIUS_KM * 4.0 / 3.0   # 等效 4/3 地球半径（对流层折射修正）


def _clamp(value, low, high):
    """把数值钳制到 [low, high]，None / 非数按 low 处理"""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return low
    if math.isnan(v) or math.isinf(v):
        return low
    return max(low, min(high, v))


# ITU-R P.838-3 表 1：频率(GHz) → (kH, αH, kV, αV)
RAIN_COEFF_TABLE = [
    (1, 0.0000387, 0.912, 0.0000352, 0.880),
    (2, 0.000154, 0.963, 0.000138, 0.923),
    (4, 0.000650, 1.121, 0.000591, 1.075),
    (6, 0.00175, 1.308, 0.00155, 1.265),
    (7, 0.00301, 1.332, 0.00265, 1.312),
    (8, 0.00454, 1.327, 0.00395, 1.310),
    (10, 0.0128, 1.217, 0.0117, 1.154),
    (12, 0.0184, 1.130, 0.0168, 1.099),
    (15, 0.0335, 1.023, 0.0311, 1.029),
    (20, 0.0691, 0.967, 0.0652, 0.998),
    (30, 0.194, 0.887, 0.187, 0.947),
    (40, 0.370, 0.799, 0.367, 0.915),
    (50, 0.550, 0.729, 0.584, 0.874),
    (60, 0.729, 0.683, 0.811, 0.837),
    (80, 1.04, 0.624, 1.20, 0.799),
    (100, 1.31, 0.586, 1.53, 0.776),
    (150, 1.87, 0.523, 2.01, 0.743),
    (200, 2.28, 0.480, 2.45, 0.717),
    (300, 3.05, 0.427, 3.28, 0.688),
]

# 极化方式 → 极化倾角 τ（水平 0°、圆极化 45°、垂直 90°）
RAIN_TILT_DEG = {"horizontal": 0.0, "circular": 45.0, "vertical": 90.0}


def rain_coefficients(freq_ghz, tilt_deg):
    """按 ITU-R P.838-3 取 k、α：频率在 log(f) 上插值，再按极化倾角合成。

    地面视距链路仰角取 0°，此时 cos²θ = 1，合成式简化为
        k = [kH + kV + (kH − kV)·cos(2τ)] / 2，α 同理。
    """
    table = RAIN_COEFF_TABLE
    f = _clamp(freq_ghz, table[0][0], table[-1][0])
    kh, ah, kv, av = table[-1][1:]
    for i in range(len(table) - 1):
        f1, kh1, ah1, kv1, av1 = table[i]
        f2, kh2, ah2, kv2, av2 = table[i + 1]
        if f <= f2:
            t = (math.log(f) - math.log(f1)) / (math.log(f2) - math.log(f1))
            kh = math.exp(math.log(kh1) + t * (math.log(kh2) - math.log(kh1)))
            kv = math.exp(math.log(kv1) + t * (math.log(kv2) - math.log(kv1)))
            ah = ah1 + t * (ah2 - ah1)
            av = av1 + t * (av2 - av1)
            break
    cos2_tau = math.cos(math.radians(2.0 * tilt_deg))
    k = (kh + kv + (kh - kv) * cos2_tau) / 2.0
    a = (ah + av + (ah - av) * cos2_tau) / 2.0
    return k, a


def rain_attenuation_db(freq_mhz, path_km, rain_rate_mm_h, polarization="circular"):
    """雨衰（ITU-R P.838-3 比衰减 + P.530 有效路径），返回附加损耗 dB。

    比衰减 γ_R(dB/km) = k·R^α，k、α 查 P.838-3 表 1 并按频率对数插值、
    按极化倾角合成；有效路径 d_eff = d/(1 + d/d0)，d0 = 35·e^(−0.015R)。
    频率低于 100 MHz 时雨衰可忽略，直接返回 0。
    """
    f_ghz = _clamp(freq_mhz, 0.0, 1e6) / 1000.0
    if f_ghz < 0.1:
        return 0.0
    r = _clamp(rain_rate_mm_h, 0.0, 300.0)
    if r <= 0:
        return 0.0
    d = max(_clamp(path_km, 0.0, 1e6), EPS)
    tilt = RAIN_TILT_DEG.get(polarization, 45.0)
    k, a = rain_coefficients(f_ghz, tilt)
    gamma = k * (r ** a)
    d0 = 35.0 * math.exp(-0.015 * min(r, 100.0))
    d_eff = d / (1.0 + d / d0)
    return gamma * d_eff


def rain_time_percentage_factor(percentage, latitude_deg=40.0):
    """ITU-R P.530 的时间百分比换算系数，基准为 0.01% 时间雨衰。

    percentage 以百分数填写（0.001~1，单位为 %）。纬度绝对值不小于 30° 与
    小于 30° 分别使用 P.530 推荐系数；0.1% 与 0.01% 不应混为一谈。
    """
    p = _clamp(percentage, 0.001, 1.0)
    if abs(_finite(latitude_deg, 40.0)) >= 30.0:
        c1, c2, c3 = 0.12, 0.546, 0.043
    else:
        c1, c2, c3 = 0.07, 0.855, 0.139
    return c1 * p ** (-(c2 + c3 * math.log10(p)))


def rain_attenuation_for_percentage(freq_mhz, path_km, rain_rate_r01_mm_h,
                                    polarization="circular", percentage=0.1,
                                    latitude_deg=40.0):
    """由 R0.1（0.1% 时间降雨率）估算指定时间百分比的雨衰。

    先由 P.838/P.530 得到有效路径上的 A0.1，再用 P.530 时间百分比系数换算。
    0.001%~1% 之外的输入在核心内钳制，界面会提前提示，不做区间外外推。
    """
    a01 = rain_attenuation_db(freq_mhz, path_km, rain_rate_r01_mm_h, polarization)
    if a01 == 0.0:
        return 0.0
    reference = rain_time_percentage_factor(0.1, latitude_deg)
    return a01 / reference * rain_time_percentage_factor(percentage, latitude_deg)


def atmospheric_gas_loss_db(freq_mhz, path_km, temperature_c=15.0,
                            pressure_hpa=1013.0, water_vapor_density=7.5):
    """大气气体吸收（简化 ITU-R P.676）：氧气 + 水汽，返回附加损耗 dB。

    用经验曲线拟合主要吸收峰（60 GHz 氧气、22 GHz 水汽），温压湿用线性修正。
    """
    f_ghz = _clamp(freq_mhz, 0.0, 1e6) / 1000.0
    d = max(_clamp(path_km, 0.0, 1e6), EPS)
    if f_ghz < 0.05:
        return 0.0
    t = _clamp(temperature_c, -60.0, 60.0)
    p = _clamp(pressure_hpa, 200.0, 1100.0)
    wvd = max(_clamp(water_vapor_density, 0.0, 30.0), EPS)
    gamma_o2 = 0.00018 * f_ghz ** 1.75 + 15.0 * math.exp(-((f_ghz - 60.0) / 1.75) ** 2)
    gamma_h2o = (0.000022 * f_ghz ** 2.2 + 0.22 * math.exp(-((f_ghz - 22.3) / 2.6) ** 2)) \
        * (wvd / 7.5)
    factor = (p / 1013.0) * (288.0 / (273.0 + t))
    return (gamma_o2 + gamma_h2o) * factor * d


def fresnel_clearance(freq_mhz, dist_km, ha_m, hb_m,
                      obstacle_height_m=None, obstacle_pos=0.5):
    """第一菲涅尔区遮挡判定。

    返回 dict：
        f1_m            该点第一菲涅尔区半径
        clearance_m     净空（LOS 弦高 - 障碍顶含地球凸起）；未知障碍时为 None
        need_60_m       60% 净空要求
        blocked_60      是否侵入 60% 菲涅尔区
        blocked_full    是否完全阻挡（净空 < 0）
        blocking_threshold_m  未知障碍时，超过该高度即会侵入 60% 区
        extra_tower_m   为达到 60% 净空，两端合计至少再升的高度（米）
    """
    f = max(_clamp(freq_mhz, 0.0, 1e6), EPS)
    d = max(_clamp(dist_km, 0.0, 1e6), EPS)
    pos = _clamp(obstacle_pos, 0.001, 0.999)
    ha = _clamp(ha_m, 0.0, 5000.0)
    hb = _clamp(hb_m, 0.0, 5000.0)
    d1 = pos * d
    d2 = d - d1
    f1 = fresnel_radius_m(f, d1, d2) or 0.0
    # 地球凸起（4/3 等效地球半径）：弦高修正 bulge = d1·d2 / (2·R_eff)，距离按 km、结果转 m
    bulge_m = (pos * (1.0 - pos) * d * d / (2.0 * EARTH_RADIUS_EFF_KM)) * 1000.0
    los_chord = ha + (hb - ha) * pos          # 该点 LOS 弦高（m）
    need_60 = 0.6 * f1
    result = {"f1_m": f1, "need_60_m": need_60, "bulge_m": bulge_m,
              "los_chord_m": los_chord, "obstacle_pos": pos}
    if obstacle_height_m is None:
        result["clearance_m"] = None
        result["blocking_threshold_m"] = los_chord + bulge_m - need_60
        result["blocked_60"] = False
        result["blocked_full"] = False
        result["extra_tower_m"] = 0.0
        return result
    h_obs = _clamp(obstacle_height_m, 0.0, 9000.0)
    clearance = los_chord - (h_obs + bulge_m)
    result["clearance_m"] = clearance
    result["blocked_60"] = clearance < need_60
    result["blocked_full"] = clearance < 0.0
    result["extra_tower_m"] = max(0.0, need_60 - clearance)
    return result


def cable_loss_per_100ft(cable_type, freq_mhz):
    """由线缆型号与频率查每 100 ft 损耗（dB），对数坐标插值，端点外线性外推"""
    table = CABLE_LOSS_TABLE.get(cable_type)
    if not table:
        return None
    f = max(_clamp(freq_mhz, 1.0, 1e6), EPS)
    pts = sorted(table.items())
    if f <= pts[0][0]:
        return pts[0][1]
    if f >= pts[-1][0]:
        f0, a0 = pts[-2]
        f1, a1 = pts[-1]
        slope = (math.log10(a1) - math.log10(max(a0, EPS))) / (math.log10(f1) - math.log10(f0))
        return max(a1 * (f / f1) ** slope, 0.0)
    for i in range(len(pts) - 1):
        f0, a0 = pts[i]
        f1, a1 = pts[i + 1]
        if f0 <= f <= f1:
            if a0 <= 0 or a1 <= 0 or f0 == f1:
                return a1
            lf = (math.log10(f) - math.log10(f0)) / (math.log10(f1) - math.log10(f0))
            return 10 ** (math.log10(a0) + lf * (math.log10(a1) - math.log10(a0)))
    return pts[-1][1]


def cable_loss_db(cable_type, length_m, freq_mhz):
    """给定线缆型号、长度(m)、频率(MHz)，返回总损耗 dB；未知型号返回 None"""
    per100ft = cable_loss_per_100ft(cable_type, freq_mhz)
    if per100ft is None:
        return None
    length_m = max(_clamp(length_m, 0.0, 1e6), 0.0)
    return per100ft * (length_m / (100.0 * _FEET_TO_M))


def knife_edge_loss_db(nu):
    """ITU-R P.526 单刃峰绕射损耗 J(ν)，ν≤-0.78 时近似为 0 dB。"""
    v = _finite(nu, 0.0)
    if v <= -0.78:
        return 0.0
    return max(0.0, 6.9 + 20.0 * math.log10(math.sqrt((v - 0.1) ** 2 + 1.0) + v - 0.1))


def knife_edge_diffraction(freq_mhz, dist_km, ha_m, hb_m, obstacle_height_m,
                           obstacle_pos=0.5):
    """计算单个刀刃障碍的绕射损耗及几何量。

    障碍位置为距 A 端的路径比例；障碍顶与两端挂高采用同一地面基准。地球凸起
    使用 4/3 等效地球半径。ν=0 表示障碍顶恰好位于视距线上，对应约 6 dB 损耗。
    """
    geometry = fresnel_clearance(freq_mhz, dist_km, ha_m, hb_m,
                                 obstacle_height_m=obstacle_height_m,
                                 obstacle_pos=obstacle_pos)
    lam = SPEED_OF_LIGHT / (max(_finite(freq_mhz, EPS), EPS) * 1e6)
    d = max(_finite(dist_km, EPS), EPS) * 1000.0
    d1 = d * geometry["obstacle_pos"]
    d2 = d - d1
    clearance = geometry["clearance_m"]
    nu = -clearance * math.sqrt(2.0 * (d1 + d2) / (lam * d1 * d2))
    geometry["nu"] = nu
    geometry["loss_db"] = knife_edge_loss_db(nu)
    return geometry


def two_ray_ground_reflection(freq_mhz, dist_km, ha_m, hb_m,
                              reflection_coefficient=-1.0):
    """平地面两径模型：直射波与一次地面反射波按场强相干叠加。

    返回相对自由空间的修正量；正值为损耗，负值表示相长干涉带来的增益。
    reflection_coefficient 为实数反射系数，0 可关闭反射项，-1 表示理想全反射反相。
    """
    lam = SPEED_OF_LIGHT / (max(_finite(freq_mhz, EPS), EPS) * 1e6)
    d = max(_finite(dist_km, EPS), EPS) * 1000.0
    ha = _clamp(ha_m, 0.0, 5000.0)
    hb = _clamp(hb_m, 0.0, 5000.0)
    gamma = _clamp(reflection_coefficient, -1.0, 1.0)
    direct = math.hypot(d, ha - hb)
    reflected = math.hypot(d, ha + hb)
    delta = max(reflected - direct, 0.0)
    phase = 2.0 * math.pi * delta / lam
    magnitude = math.sqrt(max(0.0, 1.0 + gamma * gamma + 2.0 * gamma * math.cos(phase)))
    loss = -20.0 * math.log10(max(magnitude, EPS))
    return {"loss_db": loss, "path_difference_m": delta,
            "phase_deg": math.degrees(phase) % 360.0, "field_magnitude": magnitude}


def antenna_pattern_gain_db(angle_deg, pattern):
    """按离轴角线性插值方向图相对增益；空方向图或无效数据返回 0 dB。"""
    if not pattern:
        return 0.0
    points = []
    for item in pattern:
        try:
            angle, gain = float(item[0]), float(item[1])
        except (TypeError, ValueError, IndexError):
            continue
        if math.isfinite(angle) and math.isfinite(gain):
            points.append((angle, gain))
    if not points:
        return 0.0
    points.sort()
    angle = _clamp(abs(_finite(angle_deg, 0.0)), 0.0, 180.0)
    if angle <= points[0][0]:
        return points[0][1]
    if angle >= points[-1][0]:
        return points[-1][1]
    for (a0, g0), (a1, g1) in zip(points, points[1:]):
        if a0 <= angle <= a1:
            if a1 == a0:
                return min(g0, g1)
            ratio = (angle - a0) / (a1 - a0)
            return g0 + ratio * (g1 - g0)
    return 0.0


def load_antenna_pattern(path):
    """读取“离轴角(°), 相对增益(dB)”CSV，并按峰值归一化到 0 dB。

    支持 UTF-8/GBK 与文字表头；角度须为 0~180°，至少两个不同角度，最多 721 点。
    """
    points = []
    for idx, row in enumerate(_read_batch_rows(path)):
        if not any(cell.strip() for cell in row):
            continue
        if len(row) < 2:
            raise ValueError(_("方向图第 %d 行不足两列，应为角度和相对增益") % (idx + 1))
        try:
            angle, gain = float(row[0].strip()), float(row[1].strip())
        except ValueError:
            if idx == 0:
                continue
            raise ValueError(_("方向图第 %d 行不是有效数字") % (idx + 1))
        if not (math.isfinite(angle) and math.isfinite(gain)) or not 0.0 <= angle <= 180.0:
            raise ValueError(_("方向图第 %d 行角度须在 0~180°，增益须为有限数值") % (idx + 1))
        points.append((angle, gain))
    if len(points) < 2:
        raise ValueError(_("方向图至少需要两个有效角度点"))
    if len(points) > 721:
        raise ValueError(_("方向图最多支持 721 个点，请先抽稀后导入"))
    points.sort()
    if any(points[i][0] == points[i - 1][0] for i in range(1, len(points))):
        raise ValueError(_("方向图存在重复角度，请先去重"))
    peak = max(gain for _angle, gain in points)
    return [[angle, gain - peak] for angle, gain in points]


def propagation_losses(freq_mhz, dist_km, config=None):
    """统一求取环境、高级传播与天线方向图分量，供预算和曲线共用。"""
    config = config if isinstance(config, dict) else {}
    env = config.get("env", {}) if isinstance(config.get("env", {}), dict) else {}
    advanced = config.get("advanced", {}) if isinstance(config.get("advanced", {}), dict) else {}
    rain = gas = diffraction = two_ray = fade = 0.0
    availability = None
    diffraction_detail = None
    two_ray_detail = None

    if env.get("enable"):
        percentage = _clamp(env.get("time_percentage", 0.1), 0.001, 1.0)
        latitude = _clamp(env.get("latitude", 40.0), -90.0, 90.0)
        rain = rain_attenuation_for_percentage(
            freq_mhz, dist_km, env.get("rain_rate", 0.0), env.get("pol", "circular"),
            percentage, latitude)
        gas = atmospheric_gas_loss_db(freq_mhz, dist_km, env.get("temp", 15.0),
                                      1013.0, env.get("wvd", 7.5))
        availability = 100.0 - percentage

    tx_pattern = rx_pattern = 0.0
    if advanced.get("enable"):
        if advanced.get("diffraction"):
            diffraction_detail = knife_edge_diffraction(
                freq_mhz, dist_km, advanced.get("ha", 0.0), advanced.get("hb", 0.0),
                advanced.get("obstacle_height", 0.0), advanced.get("obstacle_pos", 0.5))
            diffraction = diffraction_detail["loss_db"]
        if advanced.get("ground"):
            two_ray_detail = two_ray_ground_reflection(
                freq_mhz, dist_km, advanced.get("ha", 0.0), advanced.get("hb", 0.0),
                advanced.get("reflection", -1.0))
            two_ray = two_ray_detail["loss_db"]
        fade = _clamp(advanced.get("fade_margin", 0.0), 0.0, 100.0)
        tx_pattern = antenna_pattern_gain_db(advanced.get("tx_angle", 0.0),
                                             advanced.get("tx_pattern"))
        rx_pattern = antenna_pattern_gain_db(advanced.get("rx_angle", 0.0),
                                             advanced.get("rx_pattern"))

    path_loss = rain + gas + diffraction + two_ray + fade
    return {
        "rain_loss": rain, "gas_loss": gas, "diffraction_loss": diffraction,
        "two_ray_loss": two_ray, "fade_margin": fade,
        "tx_pattern_gain_db": tx_pattern, "rx_pattern_gain_db": rx_pattern,
        "path_loss_db": path_loss,
        "equivalent_path_loss_db": path_loss - tx_pattern - rx_pattern,
        "rain_availability": availability,
        "diffraction_detail": diffraction_detail, "two_ray_detail": two_ray_detail,
    }


def reverse_path_config(path_config):
    """交换方向图中的发/收角色；路径与环境分量保持对称。"""
    if not isinstance(path_config, dict) or not isinstance(path_config.get("advanced"), dict):
        return path_config
    advanced = dict(path_config["advanced"])
    advanced["tx_angle"], advanced["rx_angle"] = (
        path_config["advanced"].get("rx_angle", 0.0),
        path_config["advanced"].get("tx_angle", 0.0))
    advanced["tx_pattern"], advanced["rx_pattern"] = (
        path_config["advanced"].get("rx_pattern"), path_config["advanced"].get("tx_pattern"))
    reversed_config = dict(path_config)
    reversed_config["advanced"] = advanced
    return reversed_config


def run_budget_bidir(freq_mhz, dist_km, loss_db, sens_a, pt_a, gt_a, gr_a,
                     pt_b, gt_b, gr_b, sens_b, extra_loss_db=0.0, path_config=None):
    """非对称双向链路预算：A→B 与 B→A 各算一次，取瓶颈方向判定。

    参数 a_* 为 A 站（发端 A→B）的发功率/发增益/收增益/灵敏度；
    b_* 为 B 站参数。同一站点收发通常增益相同、但功率与灵敏度可能不同。
    """
    ab = run_budget(freq_mhz, dist_km, pt_a, gt_a, gr_b, loss_db, sens_b,
                    extra_loss_db, path_config=path_config)
    ba_config = reverse_path_config(path_config)
    ba = run_budget(freq_mhz, dist_km, pt_b, gt_b, gr_a, loss_db, sens_a,
                    extra_loss_db, path_config=ba_config)
    worst = min(ab["margin"], ba["margin"])
    verdict = "双向余量充足" if worst > 0 else "链路余量不足（瓶颈方向）"
    return {"ab": ab, "ba": ba, "worst_margin": worst, "verdict": verdict,
            "extra_loss": extra_loss_db}


def batch_summarize(records, errors=None):
    """批量结果总结：最优/最差、不足清单（按余量升序）、调整建议文本"""
    errors = errors or []
    valid = [r for r in records if r.get("margin") is not None]
    summary = {
        "total": len(valid) + len(errors), "success": len(valid), "failed": len(errors),
        "best": None, "worst": None, "insufficient": [], "recommendation": "",
    }
    if not valid:
        summary["recommendation"] = _("没有可用于总结的成功记录。")
        return summary
    valid_sorted = sorted(valid, key=lambda r: r["margin"], reverse=True)
    summary["best"] = valid_sorted[0]
    summary["worst"] = valid_sorted[-1]
    insufficient = [r for r in valid_sorted if r["margin"] <= 0]
    summary["insufficient"] = list(reversed(insufficient))   # 余量最差的排前面
    if insufficient:
        names = _("、").join((r.get("name") or _("未命名")) for r in summary["insufficient"][:5])
        summary["recommendation"] = (
            _("有 %d 条链路余量不足（最差：%s）。建议优先：① 提升发射功率；"
              "② 换用更高增益天线；③ 降低馈线损耗（更粗线缆/更短距离）；"
              "④ 提高接收灵敏度（更窄带宽/更低噪声系数/更低所需 SNR）。") % (len(insufficient), names))
    else:
        margins = [r["margin"] for r in valid]
        avg = sum(margins) / len(margins)
        summary["recommendation"] = (
            _("全部 %d 条链路余量充足，平均余量 %.2f dB，最小余量 %.2f dB（%s）。"
              "可在此基础上评估雨衰与地形遮挡的工程裕量。")
            % (len(valid), avg, min(margins), valid_sorted[-1].get("name") or _("未命名")))
    return summary


# ----------------------------------------------------------------------------
# 八、图像导出（纯标准库：zlib 压缩 + 结构体打包生成 PNG）
# ----------------------------------------------------------------------------

import struct
import zlib


def write_png(path, width, height, rgb_bytes):
    """把逐行 RGB 字节写为 24 位 PNG；不依赖 Pillow 等第三方库"""
    stride = width * 3
    if width <= 0 or height <= 0 or len(rgb_bytes) != stride * height:
        raise ValueError("图像尺寸与像素数据长度不匹配")

    raw = bytearray()
    for y in range(height):
        raw.append(0)   # 每行滤波方式：None
        raw.extend(rgb_bytes[y * stride:(y + 1) * stride])

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 6))
           + chunk(b"IEND", b""))

    with open(path, "wb") as fp:
        fp.write(png)
    return width, height


def capture_widget_png(widget, path):
    """Windows 下用 GDI 抓取控件自身像素并保存为 PNG。

    走 PrintWindow（PW_RENDERFULLCONTENT），只取控件区域，窗口被遮挡也不影响。
    非 Windows 平台或抓取失败时抛出异常，由界面层提示。
    """
    if sys.platform != "win32":
        raise OSError(_("曲线导出 PNG 目前仅支持 Windows 桌面"))

    width = widget.winfo_width()
    height = widget.winfo_height()
    if width < 8 or height < 8:
        raise OSError(_("画布尺寸过小，请先切换到曲线页再导出"))

    import ctypes
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    hwnd = widget.winfo_id()

    hdc = user32.GetWindowDC(hwnd)
    mem_dc = gdi32.CreateCompatibleDC(hdc)
    bitmap = gdi32.CreateCompatibleBitmap(hdc, width, height)
    gdi32.SelectObject(mem_dc, bitmap)
    user32.PrintWindow(hwnd, mem_dc, 2)

    buf = ctypes.create_string_buffer(width * height * 4)
    header = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
    gdi32.GetDIBits(mem_dc, bitmap, 0, height, buf, header, 0)

    gdi32.DeleteObject(bitmap)
    gdi32.DeleteDC(mem_dc)
    user32.ReleaseDC(hwnd, hdc)

    src = bytes(buf)
    rgb = bytearray(width * height * 3)
    pos = 0
    for idx in range(0, len(src), 4):
        rgb[pos] = src[idx + 2]
        rgb[pos + 1] = src[idx + 1]
        rgb[pos + 2] = src[idx]
        pos += 3

    write_png(path, width, height, bytes(rgb))
    return width, height


def capture_canvas_postscript(widget, path):
    """非 Windows 平台的曲线导出：走 Tk 原生 PostScript。

    生成矢量 .ps，可用 Ghostscript / Inkscape 等转成 PNG 或直接插入文档。
    """
    width = widget.winfo_width()
    height = widget.winfo_height()
    if width < 8 or height < 8:
        raise OSError(_("画布尺寸过小，请先切换到曲线页再导出"))
    widget.postscript(file=path, colormode="color",
                      x=0, y=0, width=width, height=height)
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        raise OSError(_("PostScript 写入失败，请检查目标目录权限"))
    return width, height


# ----------------------------------------------------------------------------
# 九、界面层
# ----------------------------------------------------------------------------

import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog
import tkinter.font as tkfont

# 配色：浅灰基底 + 深青强调，结果用绿 / 橙区分（浅色工程风，长时间看屏幕不压眼）
COLOR_BG = "#EEF1F5"
COLOR_PANEL = "#FFFFFF"
COLOR_FIELD = "#F5F8FA"
COLOR_LINE = "#D6DEE6"
COLOR_TEXT = "#1E2A33"
COLOR_MUTED = "#6C7A87"
COLOR_CYAN = "#0E7C86"
COLOR_CYAN_DIM = "#0A5B63"
COLOR_GREEN = "#1F8A4C"
COLOR_ORANGE = "#B4651A"
COLOR_RED = "#C0392B"
COLOR_WHITE = "#FFFFFF"
COLOR_SEL = "#D6ECEE"       # 表格选中行底色
COLOR_GRID = "#E3E9EF"      # 曲线网格线

def _ui_family():
    """按平台挑选支持中文的界面字体族"""
    if sys.platform == "win32":
        return "Microsoft YaHei UI"
    if sys.platform == "darwin":
        return "PingFang SC"
    return "Noto Sans CJK SC"


def _mono_family():
    """按平台挑选等宽字体族"""
    if sys.platform == "win32":
        return "Consolas"
    if sys.platform == "darwin":
        return "Menlo"
    return "DejaVu Sans Mono"


FONT_UI = _ui_family()
FONT_MONO = _mono_family()


def ui_font(size, *styles):
    """界面字体元组；styles 传 "bold" 等样式"""
    return (FONT_UI, size) + styles


def mono_font(size, *styles):
    """等宽字体元组（数字、日志、公式）"""
    return (FONT_MONO, size) + styles


_UI_SCALE = None


def ui_scale():
    """当前屏幕相对 96 DPI 的缩放比（1.0~2.5），用于高 DPI 下放大固定像素尺寸"""
    global _UI_SCALE
    if _UI_SCALE is None:
        scale = 1.0
        try:
            root = tk._default_root
            if root is not None:
                scale = root.winfo_fpixels("1i") / 96.0
        except Exception:
            scale = 1.0
        _UI_SCALE = min(max(scale, 1.0), 2.5)
    return _UI_SCALE


def px(value):
    """把设计像素按屏幕缩放换算成实际像素，避免高 DPI 下文字被裁"""
    return int(round(value * ui_scale()))


FONT_BODY = ui_font(10)
FONT_TITLE = ui_font(16, "bold")
FONT_LABEL = ui_font(10)
FONT_HINT = ui_font(9)
FONT_NUM = mono_font(11)
FONT_SECTION = ui_font(11, "bold")

# 多方案对比：最多同图 4 条曲线，对比色依次取用（避开当前方案的深青）
MAX_COMPARE = 4
HIST_RENDER_LIMIT = 1000   # 历史列表一次最多渲染的行数，避免上千条时界面卡顿
COMPARE_COLORS = [COLOR_ORANGE, COLOR_GREEN, "#6C5B9B", "#3D6FB4",
                  "#2E8B8B", "#B4506E"]

# 历史筛选：内部值恒为下列中文键，英文模式下拉只显示英文标签，
# 由 hist_filter_key() 做「显示值 → 内部值」映射，过滤逻辑始终按内部值判断。
HIST_FILTERS = ["全部", "仅不足（余量≤0）", "仅充足（余量>0）"]


def hist_filter_key(value):
    """把筛选下拉的显示值（中文或英文）映射回内部中文键"""
    v = (value or "").strip()
    for key in HIST_FILTERS:
        if v == key or v == _(key):
            return key
    return HIST_FILTERS[0]


def rain_zone_key(value):
    """雨区下拉的显示值（中文或英文）→ 内部区名键，用于查默认降雨率"""
    v = (value or "").strip()
    for key, _rate in RAIN_ZONES:
        if v == key or v == _(key):
            return key
    return RAIN_ZONES[0][0]


def cable_type_key(value):
    """线缆型号下拉的显示值（中文或英文）→ 内置损耗表中的型号键"""
    v = (value or "").strip()
    for key in CABLE_LOSS_TABLE:
        if v == key or v == _(key):
            return key
    return "LMR-400"


# 日志动作名与配色（配色取 COLOR_* 键名，切换主题后按新值取用）
LOG_ACTION_KEYS = [("启动", "COLOR_CYAN_DIM"), ("计算", "COLOR_CYAN"), ("保存", "COLOR_GREEN"),
                   ("删除", "COLOR_ORANGE"), ("导出", "COLOR_GREEN"), ("清空", "COLOR_RED")]


# ----------------------------------------------------------------------------
# 九·补、设置 / 国际化 / 主题（基础设施）
# ----------------------------------------------------------------------------

SETTINGS_FILE = "settings.json"

# 参与主题切换的颜色键（其余常量字体等在两套主题中保持一致）
_COLOR_KEYS = ["COLOR_BG", "COLOR_PANEL", "COLOR_FIELD", "COLOR_LINE", "COLOR_TEXT",
               "COLOR_MUTED", "COLOR_CYAN", "COLOR_CYAN_DIM", "COLOR_GREEN",
               "COLOR_ORANGE", "COLOR_RED", "COLOR_WHITE", "COLOR_SEL", "COLOR_GRID"]

_DARK_THEME = {
    "COLOR_BG": "#1E2227", "COLOR_PANEL": "#262B31", "COLOR_FIELD": "#2E343C",
    "COLOR_LINE": "#3A424C", "COLOR_TEXT": "#D7DEE6", "COLOR_MUTED": "#8A96A3",
    "COLOR_CYAN": "#2EC4CE", "COLOR_CYAN_DIM": "#7FDDE2", "COLOR_GREEN": "#3BC47A",
    "COLOR_ORANGE": "#E89B3C", "COLOR_RED": "#E05A4A", "COLOR_WHITE": "#F2F5F8",
    "COLOR_SEL": "#1E4B52", "COLOR_GRID": "#343B44",
}

THEME = "light"
LANG = "zh"


def settings_path():
    return os.path.join(data_dir(), SETTINGS_FILE)


def load_settings():
    try:
        with open(settings_path(), "r", encoding="utf-8") as fp:
            data = json.load(fp)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(data):
    """原子写入设置：先写临时文件再替换，避免崩溃时留下半个 JSON"""
    path = settings_path()
    tmp_path = None
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".settings_", suffix=".tmp",
                                        dir=os.path.dirname(path))
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            json.dump(data, fp, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    except OSError:
        try:
            if tmp_path and os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass


def set_theme(name):
    """切换主题：重写模块级 COLOR_* 常量；调用方随后重建界面以应用新颜色"""
    global THEME, COMPARE_COLORS
    THEME = name
    pal = _DARK_THEME if name == "dark" else {k: globals().get(k) for k in _COLOR_KEYS}
    # 亮色回退需取初始默认值，故首次切到亮色时用保存的原始值
    if name != "dark":
        pal = _LIGHT_THEME
    for key in _COLOR_KEYS:
        globals()[key] = pal[key]
    COMPARE_COLORS = [globals()["COLOR_ORANGE"], globals()["COLOR_GREEN"],
                      "#6C5B9B", "#3D6FB4", "#2E8B8B", "#B4506E"]


# 记录初始亮色板，供“切回亮色”时恢复
_LIGHT_THEME = {k: globals()[k] for k in _COLOR_KEYS}

# 中文→英文 翻译表（覆盖主界面；未命中的字符串原样返回中文）
_TRANSLATIONS = {
    "鸣矢无线链路预算软件": "Mingshi Link Budget",
    "无线链路预算 · 传播与可用度估算工具": "Link budget · propagation & availability estimator",
    "  计算面板  ": "  Calculator  ",
    "  余量曲线  ": "  Margin  ",
    "  历史归档  ": "  History  ",
    "  工程辅助  ": "  Tools  ",
    "  运行日志  ": "  Log  ",
    "  说明文档  ": "  Help  ",
    "参数录入": "Parameters",
    "全部参数为必填，单位按标注填写；也可先套用下方常用预设":
        "All fields required. Or apply a preset below.",
    "预设": "Preset",
    "批量": "Batch",
    "场景名称（可选，用于归档标识）": "Scenario name (optional, for archiving)",
    "计 算": "Calculate",
    "重 置": "Reset",
    "保存记录": "Save",
    "复制结果": "Copy",
    "预算结果": "Result",
    "待计算": "Not calculated",
    "自由空间损耗": "FSPL",
    "EIRP": "EIRP",
    "接收功率": "Rx Power",
    "链路余量": "Link Margin",
    "收支明细": "Budget Breakdown",
    "发射端": "Transmitter",
    "发射功率": "Tx Power",
    "发射天线增益": "Tx Ant Gain",
    "馈线及附加损耗": "Feedline Loss",
    "空间传播": "Propagation",
    "接收端": "Receiver",
    "接收天线增益": "Rx Ant Gain",
    "接收灵敏度": "Rx Sensitivity",
    "判定": "Verdict",
    "链路余量充足": "Link margin sufficient",
    "链路余量不足": "Link margin insufficient",
    "计算后可保存至历史归档": "Calculate then save to history",
    "余量－距离曲线": "Margin–Distance Curve",
    "导出 PNG": "Export PNG",
    "导出曲线图": "Export curve",
    "清空对比": "Clear Compare",
    "加入对比": "Add to Compare",
    "本地归档记录": "Local Archive",
    "导出 CSV": "Export CSV",
    "删除选中": "Delete",
    "刷新": "Refresh",
    "抛物面天线增益估算": "Parabolic Antenna Gain",
    "接收灵敏度估算": "Receiver Sensitivity",
    "第一菲涅尔区半径": "First Fresnel Zone",
    "目标余量反算发射功率": "Reverse-Solve Tx Power",
    "估 算": "Estimate",
    "反 算": "Solve",
    "判 定": "Check",
    "填入发射增益": "→ Tx Gain",
    "填入接收增益": "→ Rx Gain",
    "填入灵敏度": "→ Sensitivity",
    "填入发射功率": "→ Tx Power",
    "填入损耗": "→ Loss",
    "运行日志": "Activity Log",
    "打开日志": "Open Log",
    "清空": "Clear",
    "说明文档": "Help",
    "离线运行 · 数据仅存本机": "Offline · data stays local",
    "就绪：录入参数后点击计算": "Ready: enter parameters then click Calculate",
    "提示": "Notice",
    "程序异常": "Application Error",
    "保存失败": "Save Failed",
    "导出失败": "Export Failed",
    "导出完成": "Export Done",
    "极化": "Polarization",
    "线缆损耗估算": "Cable Loss Estimator",
    "菲涅尔遮挡判定": "Fresnel Obstruction Check",
    "导出 PDF 报告": "Export PDF Report",
    "视图": "View",
    "亮色": "Light",
    "暗色": "Dark",
    "中文": "中文",
    "English": "English",
    "存为预设": "Save Preset",
    "搜索": "Search",
    "筛选": "Filter",
    "全部": "All",
    "0 dB 门限": "0 dB threshold",
    "B 站发射功率": "B-Station Tx Power",
    "G ≈ %.2f dBi　　波长 λ ≈ %.1f mm": "G ≈ %.2f dBi   λ ≈ %.1f mm",
    "dBm  ·  A 站接收灵敏度": "dBm  ·  A-Station Rx Sensitivity",
    "≈ %.6g dBm（按 dBm 参与计算）": "≈ %.6g dBm (used in dBm)",
    "≈ %.6g km（按 km 参与计算）": "≈ %.6g km (used in km)",
    "不足清单（按余量升序，最多 50 条）：": "Insufficient list (ascending by margin, max 50):",
    "以计算面板最近一次计算结果为基准": "Based on the latest result in the Calculator",
    "余量 %+.2f dB": "Margin %+.2f dB",
    "余量 dB": "Margin dB",
    "余量最大：%s（%+.2f dB）": "Best: %s (%+.2f dB)",
    "余量最小：%s（%+.2f dB）": "Worst: %s (%+.2f dB)",
    "保存批量计算结果": "Save batch results",
    "保存项目文件": "Save project file",
    "先在“计算面板”完成一次计算，这里会自动绘出余量曲线": "Run a calculation in the Calculator first; the margin curve appears here.",
    "共 %d 条%s　（双击回填；选中可加入对比；点表头排序）": "%d records%s (double-click to recall; select to compare; click header to sort)",
    "共 %d 条，成功 %d，失败 %d": "%d total, %d succeeded, %d failed",
    "共 %d 行": "%d rows",
    "共 0 条　（双击某行可把参数回填到计算面板）": "0 records (double-click a row to recall parameters to the Calculator)",
    "共 0 行": "0 rows",
    "关闭": "Close",
    "发射功率 Δ": "Tx Power Δ",
    "发射增益 Δ": "Tx Gain Δ",
    "启用": "Enable",
    "噪声底 %.2f dBm　　灵敏度 %.2f dBm": "Noise floor %.2f dBm   Sensitivity %.2f dBm",
    "导出历史记录": "Export history",
    "导出曲线图片": "Export curve image",
    "已保存：%s": "Saved: %s",
    "已计算完成，可保存至历史归档": "Calculated, ready to save to history",
    "归零": "Zero",
    "当前 %g km / %+.2f dB": "Current %g km / %+.2f dB",
    "所需发射功率 %+.2f dBm　　当前 %+.2f dBm（%+.2f dB）": "Required Tx power %+.2f dBm   Current %+.2f dBm (%+.2f dB)",
    "按 %s 填写时须大于 0": "Must be > 0 when entered in %s",
    "敏感性微调（当前方案）": "Sensitivity tuning",
    "暂无归档记录，计算后点击“保存记录”即可留存": "No archived records yet — calculate then click \"Save\"",
    "未启用": "Disabled",
    "横轴为传输距离（对数刻度），纵轴为链路余量；最多可同图对比 4 条方案":
        "X: distance (log), Y: margin; up to 4 schemes",
    "每百米 %.3f dB　　%d m 总损耗 %.2f dB（@ %g MHz）": "Per 100 m %.3f dB   %d m total loss %.2f dB (@ %g MHz)",
    "水汽": "Water vapor",
    "没有符合当前搜索 / 筛选条件的记录": "No records match the current search/filter",
    "环境修正（雨衰/大气）": "Environment (rain/atmosphere)",
    "第一菲涅尔区半径 %.2f m　　60%% 净空 %.2f m": "First Fresnel radius %.2f m   60%% clearance %.2f m",
    "线缆型号": "Cable type",
    "计算完成后，这里显示当前点、0 dB 门限与理论最大距离": "After calculation, the current point, 0 dB threshold and theoretical max distance appear here",
    "记录启动、计算、保存、删除、导出操作，存于 mingshi.log": "Logs startup, calc, save, delete, export to mingshi.log",
    "请先在计算面板完成一次计算": "Please run a calculation in the Calculator first",
    "距离 km": "Distance km",
    "载入项目文件": "Load project file",
    "选择批量参数 CSV": "Select batch parameter CSV",
    "障碍高度留空则按“未知障碍”给出临界遮挡高度": "Leave obstacle height blank to get the critical height for an \"unknown obstacle\"",
    "雨区/降雨率": "Rain zone / rate",
    "非对称双向链路（B→A 另填：B站发射功率 / A站灵敏度）": "Asymmetric bidirectional link (B→A also needs: B-station Tx power / A-station sensitivity)",
    "主题": "Theme",
    "保存项目": "Save Project",
    "保存项目文件 (.msl)": "Save project file (.msl)",
    "关于": "About",
    "写入归档失败": "Failed to write archive",
    "删除失败": "Delete failed",
    "删除预设": "Delete preset",
    "导出 PDF": "Export PDF",
    "导出历史 CSV": "Export history CSV",
    "帮助": "Help",
    "打开失败": "Open failed",
    "批量计算失败": "Batch calculation failed",
    "批量计算完成": "Batch calculation complete",
    "文件": "File",
    "清空失败": "Clear failed",
    "确认删除": "Confirm delete",
    "确认清空": "Confirm clear",
    "确认重置": "Confirm reset",
    "将清空全部参数、环境修正、高级传播与双向设置，确定继续？":
        "All parameters, environment correction, advanced propagation and bidirectional settings will be cleared. Continue?",
    "语言": "Language",
    "载入失败": "Load failed",
    "退出": "Exit",
    "改动本区（环境修正 / 双向链路）后，结果会自动刷新，无需再点计算":
        "Changes here (environment / bidirectional) refresh the result automatically — no need to click Calculate",
    "提示：任一输入框内按 Enter 即可计算；Ctrl+S 保存 / Ctrl+R 重置":
        "Tip: press Enter in any field to calculate; Ctrl+S save / Ctrl+R reset",
    "按口径与频率估算抛物面增益，效率常用 55%~70%。":
        "Estimate parabolic gain from diameter and frequency; efficiency is usually 55%~70%.",
    "按带宽、噪声系数与所需 SNR 估算噪声底与灵敏度。":
        "Estimate noise floor and sensitivity from bandwidth, noise figure and required SNR.",
    "算路径某点的第一菲涅尔区半径，及 60% 净空参考值。":
        "First Fresnel radius at a point on the path, plus the 60% clearance reference.",
    "按计算面板当前参数，反算达到目标余量所需的发射功率。":
        "Back-solve the Tx power needed to reach the target margin, based on the Calculator.",
    "选线缆型号、填长度与频率，自动按对数插值估算馈线损耗，可一键填入计算面板。":
        "Pick a cable type, enter length and frequency to estimate feeder loss by log interpolation; "
        "fill it into the Calculator with one click.",
    "输入两端天线挂高与障碍高度，判定第一菲涅尔区是否被遮挡、需升塔多少。":
        "Enter both antenna heights and the obstacle height to check Fresnel-zone obstruction "
        "and the extra tower height needed.",
    "口径 D": "Diameter D",
    "频率 f": "Frequency f",
    "效率 η": "Efficiency η",
    "带宽 B": "Bandwidth B",
    "噪声系数 NF": "Noise figure NF",
    "所需 SNR": "Required SNR",
    "路径总长": "Path length",
    "取点位置": "Point position",
    "目标余量": "Target margin",
    "线缆长度": "Cable length",
    "A 站挂高": "Site A height",
    "B 站挂高": "Site B height",
    "障碍高度": "Obstacle height",
    "障碍位置": "Obstacle position",

    # —— 雨区 / 线缆型号下拉（显示值译为英文，内部仍用中文键查表）——
    "干旱区": "Arid",
    "东北/西北": "NE/NW",
    "华北": "North",
    "华中": "Central",
    "华东": "East",
    "华南": "South",
    "西南": "Southwest",
    "赤道/多雨": "Equatorial",
    '1/2" 馈管': '1/2" heliax',
    '7/8" 馈管': '7/8" heliax',
    '1-5/8" 馈管': '1-5/8" heliax',
    "双向余量充足": "Bidirectional margin sufficient",
    "链路余量不足（瓶颈方向）": "Link margin insufficient (bottleneck direction)",

    # —— 参数校验 / 极端区间提示 ——
    "请输入%s": "Please enter %s",
    "%s只能填数字": "%s accepts numbers only",
    "%s格式不正确": "%s is not a valid number",
    "%s数值超出可计算范围": "%s is outside the calculable range",
    "%s必须大于 0": "%s must be greater than 0",
    "%s不能为负数": "%s cannot be negative",
    "工作频段": "Frequency",
    "传输距离": "Distance",
    "馈线及附加总损耗": "Total feedline and extra loss",
    "、": ", ",
    "%s 已超出常规工程区间，属于理论极端场景，结果仅供理论参考。":
        "%s is beyond the normal engineering range — a theoretical extreme case; results are for reference only.",

    # —— CSV 导出表头 ——
    "记录时间": "Timestamp",
    "场景名称": "Scenario",
    "工作频段(MHz)": "Frequency (MHz)",
    "传输距离(km)": "Distance (km)",
    "发射功率(dBm)": "Tx power (dBm)",
    "发射天线增益(dBi)": "Tx antenna gain (dBi)",
    "接收天线增益(dBi)": "Rx antenna gain (dBi)",
    "馈线及附加损耗(dB)": "Feedline and extra loss (dB)",
    "接收灵敏度(dBm)": "Rx sensitivity (dBm)",
    "自由空间损耗(dB)": "Free-space loss (dB)",
    "接收功率(dBm)": "Rx power (dBm)",
    "链路余量(dB)": "Link margin (dB)",
    "链路判定": "Link verdict",
    "输入距离": "Distance as entered",
    "距离单位": "Distance unit",
    "输入功率": "Power as entered",
    "功率单位": "Power unit",

    # —— 批量计算 / 批量总结 ——
    "文件编码无法识别，请另存为 UTF-8 或 GBK 编码的 CSV":
        "Unrecognized file encoding — please save the CSV as UTF-8 or GBK",
    "已达单次处理上限 %d 行，其余行未计算":
        "Reached the per-run limit of %d rows; the remaining rows were not calculated",
    "列数不足，需要 7 列、8 列或 9 列": "Not enough columns — 7, 8 or 9 columns are required",
    "距离单位只能是 km / m / mi / ft": "Distance unit must be km / m / mi / ft",
    "批量第 %d 行": "Batch row %d",
    "没有可用于总结的成功记录。": "No successful records available for the summary.",
    "未命名": "Unnamed",
    "有 %d 条链路余量不足（最差：%s）。建议优先：① 提升发射功率；"
    "② 换用更高增益天线；③ 降低馈线损耗（更粗线缆/更短距离）；"
    "④ 提高接收灵敏度（更窄带宽/更低噪声系数/更低所需 SNR）。":
        "%d links have insufficient margin (worst: %s). Preferred actions: (1) raise Tx power; "
        "(2) use a higher-gain antenna; (3) reduce feedline loss (thicker cable / shorter run); "
        "(4) improve Rx sensitivity (narrower bandwidth / lower noise figure / lower required SNR).",
    "全部 %d 条链路余量充足，平均余量 %.2f dB，最小余量 %.2f dB（%s）。"
    "可在此基础上评估雨衰与地形遮挡的工程裕量。":
        "All %d links have sufficient margin; average %.2f dB, minimum %.2f dB (%s). "
        "Rain attenuation and terrain blockage should still be added as engineering allowance.",
    "曲线导出 PNG 目前仅支持 Windows 桌面":
        "PNG export of the curve is currently supported on Windows desktop only",
    "画布尺寸过小，请先切换到曲线页再导出":
        "The canvas is too small — switch to the Curve tab before exporting",
    "第 %d / %d 页  |  %s  |  生成于 %s": "Page %d of %d  |  %s  |  generated %s",

    # —— 计算面板 ——
    "气温 ℃": "Temp ℃",
    "A→B 链路余量": "A→B link margin",
    "B→A 链路余量": "B→A link margin",
    "2.4G 城区": "2.4G Urban",
    "5.8G 桥接": "5.8G Bridge",
    "433M 传感": "433M Sensor",
    "28G 毫米波": "28G mmWave",
    "城区 2.4G 视距回传": "Urban 2.4G LOS backhaul",
    "郊区 5.8G 桥接": "Suburban 5.8G bridge",
    "农田 433M 传感回传": "Farmland 433M sensor backhaul",
    "城区 28G 毫米波短距": "Urban 28G mmWave short link",
    "非对称链路参数无效：B 站发射功率 / A 站灵敏度需为数字":
        "Invalid bidirectional parameters: the B-station Tx power / A-station sensitivity must be numeric",
    "参数校验未通过：%s": "Validation failed: %s",
    "发射功率按 %s 填写时必须大于 0": "Tx power must be > 0 when entered in %s",
    "（输入 %g %s）": " (input %g %s)",
    " [双向 A→B %.2f / B→A %.2f]": " [bidir A→B %.2f / B→A %.2f]",
    "f=%gMHz%s d=%gkm%s Pt=%gdBm%s Gt=%gdBi Gr=%gdBi L=%gdB"
    " S=%gdBm 环境+%.2fdB → 余量%+.2f dB%s，%s":
        "f=%gMHz%s d=%gkm%s Pt=%gdBm%s Gt=%gdBi Gr=%gdBi L=%gdB S=%gdBm "
        "env+%.2fdB → margin %+.2f dB%s, %s",
    "计算完成：%s，余量 %.2f dB": "Calculated: %s, margin %.2f dB",
    "已重置，可重新录入参数": "Reset — parameters cleared",
    "已套用预设“%s”，可直接点击计算": "Preset \"%s\" applied — click Calculate",
    "请先完成一次计算再复制。": "Run a calculation before copying.",
    "未命名场景": "Unnamed scenario",
    "工作频段：%g MHz　　传输距离：%g km": "Frequency: %g MHz    Distance: %g km",
    "工作频段：%g MHz　　传输距离：%g %s（= %g km）":
        "Frequency: %g MHz    Distance: %g %s (= %g km)",
    "【%s V%s】": "[%s V%s]",
    "场景：%s　　%s": "Scenario: %s    %s",
    "发射功率：%g dBm　　发射增益：%g dBi　　接收增益：%g dBi":
        "Tx power: %g dBm    Tx gain: %g dBi    Rx gain: %g dBi",
    "发射功率：%g %s（= %g dBm）　　发射增益：%g dBi　　接收增益：%g dBi":
        "Tx power: %g %s (= %g dBm)    Tx gain: %g dBi    Rx gain: %g dBi",
    "馈线及附加损耗：%g dB　　接收灵敏度：%g dBm":
        "Feedline and extra loss: %g dB    Rx sensitivity: %g dBm",
    "自由空间损耗：%.2f dB　　EIRP：%.2f dBm":
        "Free-space loss: %.2f dB    EIRP: %.2f dBm",
    "接收功率：%.2f dBm　　链路余量：%+.2f dB": "Rx power: %.2f dBm    Link margin: %+.2f dB",
    "判定：%s": "Verdict: %s",
    "结果已复制到剪贴板，可直接粘贴到报告或聊天窗口":
        "Result copied to the clipboard — paste it into a report or chat window",
    "请先完成一次计算再保存。": "Run a calculation before saving.",
    "写入历史文件失败，请检查程序目录是否可写。\n\n%s":
        "Failed to write the history file — check that the program directory is writable.\n\n%s",
    "保存失败：历史文件不可写": "Save failed: the history file is not writable",
    "场景=%s，记录时间=%s，余量%+.2f dB": "scenario=%s, time=%s, margin %+.2f dB",
    "已保存记录“%s”，当前共 %d 条": "Saved \"%s\", %d records in total",
    "已回填记录“%s”，改参数后重新计算":
        "Recalled \"%s\" — adjust the parameters and calculate again",

    # —— 余量曲线 ——
    "当前方案": "Current scheme",
    "B→A 方向": "B→A direction",
    "最大 %s km": "Max %s km",
    "（当前）": " (current)",
    "无法反算": "cannot be solved",
    "超过 10000 km（超出常规工程区间）": "over 10000 km (beyond the normal engineering range)",
    "不足 0.01 km（当前参数无法建链）":
        "less than 0.01 km (no link possible with these parameters)",
    "　·　对比 %d 条（最多 %d 条）": " · %d compared (max %d)",
    "　·　含 B→A 方向": " · includes B→A direction",
    "（仅渲染前 %d 条，可用搜索缩小范围）":
        " (only the first %d rows are rendered; use search to narrow down)",
    "不是有效的鸣矢项目文件": "Not a valid Mingshi project file",
    "最多同时对比 %d 条方案，请先清空或减少对比项。":
        "Up to %d schemes can be compared — clear or remove some first.",
    "该参数已在对比列表中，无需重复加入": "These parameters are already in the comparison list",
    "请先在计算面板完成一次计算，再把该方案加入对比。":
        "Run a calculation in the Calculator first, then add the scheme to the comparison.",
    "方案 %d": "Scheme %d",
    "已加入对比：%s，当前对比 %d 条": "Added to comparison: %s, %d compared now",
    "请先在历史归档中选中要对比的记录（可多选）。":
        "Select the records to compare in History first (multi-select allowed).",
    "归档记录": "Archived record",
    "已从归档加入 %d 条对比方案": "Added %d comparison schemes from the archive",
    "未加入新的对比方案": "No new comparison schemes added",
    "当前没有对比方案": "No comparison schemes yet",
    "已清空 %d 条对比方案": "Cleared %d comparison schemes",
    "请先完成一次计算，再导出曲线图片。":
        "Run a calculation first, then export the curve image.",
    "余量曲线_%s.png": "margin_curve_%s.png",
    "PNG 图片": "PNG images",
    "全部文件": "All files",
    "已取消导出": "Export cancelled",
    "无法生成图片。\n\n%s": "Unable to generate the image.\n\n%s",
    "曲线图片导出失败：%s": "Curve image export failed: %s",
    "曲线图片导出失败": "Curve image export failed",
    "曲线图片 %dx%d → %s": "Curve image %dx%d → %s",
    "已导出曲线图片：%s": "Curve image exported: %s",
    "已保存曲线图片（%d×%d）：\n%s": "Curve image saved (%d×%d):\n%s",
    "余量曲线_%s.ps": "MarginCurve_%s.ps",
    "PostScript 曲线": "PostScript curve",
    "曲线 PostScript %dx%d → %s": "Curve PostScript %dx%d → %s",
    "已导出 PostScript 曲线：%s": "PostScript curve exported: %s",
    "已保存 PostScript 曲线（%d×%d）：\n%s\n\n当前系统不支持 PNG 抓取，可用 Ghostscript / Inkscape 转为 PNG。":
        "PostScript curve saved (%d×%d):\n%s\n\nPNG capture is unavailable on this system; "
        "convert it with Ghostscript / Inkscape.",
    "PostScript 写入失败，请检查目标目录权限":
        "Failed to write PostScript; please check the target folder permissions",

    # —— 历史归档 ——
    "频段MHz": "Freq MHz",
    "距离": "Distance",
    "功率": "Power",
    "发增益": "Tx gain",
    "收增益": "Rx gain",
    "损耗dB": "Loss dB",
    "灵敏度": "Sensitivity",
    "空间损耗": "Path loss",
    "余量dB": "Margin dB",
    "仅不足（余量≤0）": "Insufficient (margin ≤ 0)",
    "仅充足（余量>0）": "Sufficient (margin > 0)",
    "，当前显示 %d 条": ", showing %d",
    "已刷新归档，共 %d 条记录": "Archive refreshed, %d records",
    "请先在列表中选中要删除的记录。": "Select the records to delete first.",
    "确定删除选中的 %d 条记录？删除后不可恢复。":
        "Delete the %d selected records? This cannot be undone.",
    "历史文件写入失败。\n\n%s": "Failed to write the history file.\n\n%s",
    "删除 %d 条记录，剩余 %d 条": "Deleted %d records, %d remaining",
    "已删除 %d 条记录，剩余 %d 条": "Deleted %d records, %d remaining",

    # —— 工程辅助 ——
    "口径": "Diameter",
    "频率": "Frequency",
    "效率": "Efficiency",
    "带宽": "Bandwidth",
    "噪声系数": "Noise figure",
    "%s 只能填数字": "%s accepts numbers only",
    "%s 必须大于 0": "%s must be greater than 0",
    "效率按百分数填写，范围 0~100": "Efficiency is a percentage in the range 0~100",
    "口径增益估算完成：%.2f dBi": "Gain estimated: %.2f dBi",
    "已把 %.2f dBi 填入%s": "Filled %.2f dBi into %s",
    "发射增益": "Tx gain",
    "接收增益": "Rx gain",
    "灵敏度估算完成：%.2f dBm": "Sensitivity estimated: %.2f dBm",
    "已把 %.2f dBm 填入接收灵敏度": "Filled %.2f dBm into Rx sensitivity",
    "取点位置按百分数填写，范围 0~100（不含两端）":
        "Point position is a percentage in 0~100 (both ends excluded)",
    "菲涅尔区半径 %.2f m（%.3g km 处）": "Fresnel radius %.2f m (at %.3g km)",
    "反算需要计算面板最近一次结果，请先计算":
        "Reverse solving needs the latest Calculator result — calculate first",
    "目标余量 %.1f dB 需要发射功率 %.2f dBm": "A %.1f dB target margin needs %.2f dBm Tx power",
    "已把 %.2f dBm 填入发射功率": "Filled %.2f dBm into Tx power",
    "未知线缆型号：%s": "Unknown cable type: %s",
    "线缆损耗 %.2f dB（%s，%g m，%g MHz）": "Cable loss %.2f dB (%s, %g m, %g MHz)",
    "已把 %.2f dB 填入馈线损耗": "Filled %.2f dB into feedline loss",
    "障碍位置按百分数填写，范围 0~100（不含两端）":
        "Obstacle position is a percentage in 0~100 (both ends excluded)",
    "障碍高度只能填数字（留空表示未知障碍）":
        "Obstacle height must be a number (leave blank for an unknown obstacle)",
    "第一菲涅尔区半径 F1 = %.2f m": "First Fresnel radius F1 = %.2f m",
    "60%% 净空要求 = %.2f m": "60%% clearance requirement = %.2f m",
    "该点 LOS 弦高 + 地球凸起 = %.2f m": "LOS chord + earth bulge at this point = %.2f m",
    "临界遮挡高度（超过即侵入 60%% 区）= %.2f m":
        "Critical obstruction height (above it the 60%% zone is intruded) = %.2f m",
    "未给定障碍，按临界高度自行比对": "No obstacle given — compare against the critical height",
    "净空（LOS 弦高 - 障碍顶 - 地球凸起）= %.2f m":
        "Clearance (LOS chord - obstacle top - earth bulge) = %.2f m",
    "完全阻挡（净空 < 0），链路大概率不可用":
        "Fully blocked (clearance < 0) — the link is most likely unusable",
    "侵入 60%% 菲涅尔区，建议两端合计升塔 %.1f m":
        "Intrudes the 60%% Fresnel zone — raise the two ends by %.1f m in total",
    "净空满足 60%% 要求，遮挡风险低":
        "Clearance meets the 60%% requirement — low obstruction risk",
    "\n结论：": "\nVerdict: ",
    "菲涅尔遮挡判定：%s": "Fresnel obstruction check: %s",

    # —— 运行日志 ——
    "启动": "Startup",
    "计算": "Calculate",
    "保存": "Save",
    "删除": "Delete",
    "导出": "Export",
    "异常": "Error",
    "版本 %s，载入历史 %d 条，日志 %s": "Version %s, %d history records loaded, log %s",
    "暂无运行日志，计算或保存后会自动生成":
        "No activity yet — entries appear after calculating or saving",
    "已刷新运行日志": "Activity log refreshed",
    "无法打开日志文件。\n\n%s": "Unable to open the log file.\n\n%s",
    "确定清空运行日志？该操作不可恢复。": "Clear the activity log? This cannot be undone.",
    "日志文件不可写。\n\n%s": "The log file is not writable.\n\n%s",
    "日志已手动清空": "Log cleared manually",
    "运行日志已清空": "Activity log cleared",
    "软件遇到未预期的错误，已记录到运行日志，建议保存当前数据后重启。\n\n%s":
        "An unexpected error occurred and was written to the activity log. "
        "Save your data and restart.\n\n%s",

    # —— 预设 / 关于 / 项目 / 报告 / 批量弹窗 ——
    "请输入预设名称：": "Preset name:",
    "请先填好全部参数再存为预设。": "Fill in all parameters before saving a preset.",
    "已保存预设：%s": "Preset saved: %s",
    "确认删除预设「%s」？": "Delete preset \"%s\"?",
    "预设%d": "Preset %d",
    "%s V%s\n\n%s\n\n纯标准库，离线运行，数据仅存本机。":
        "%s V%s\n\n%s\n\nStandard library only, offline, data stays local.",
    "请先计算一次，再保存项目文件。": "Calculate once before saving a project file.",
    "项目已保存：%s": "Project saved: %s",
    "鸣矢项目": "Mingshi project",
    "已载入项目：%s": "Project loaded: %s",
    "请先计算一次，再导出报告。": "Calculate once before exporting a report.",
    "链路预算报告": "Link budget report",
    "报告已生成：\n%s": "Report generated:\n%s",
    "PDF 报告：%s": "PDF report: %s",
    "场景：%s": "Scenario: %s",
    "频率：%g %s（%g MHz）· 距离：%g %s（%g km）":
        "Frequency: %g %s (%g MHz) · Distance: %g %s (%g km)",
    "发射功率：%g dBm（输入 %g %s）· 馈线损耗：%g dB":
        "Tx power: %g dBm (input %g %s) · Feedline loss: %g dB",
    "天线增益：Gt %g dBi · Gr %g dBi · 接收灵敏度 %g dBm":
        "Antenna gain: Gt %g dBi · Gr %g dBi · Rx sensitivity %g dBm",
    "非对称双向：A→B 余量 %+.2f dB · B→A 余量 %+.2f dB":
        "Bidirectional: A→B margin %+.2f dB · B→A margin %+.2f dB",
    "参数概览": "Parameters",
    "EIRP %+.2f dBm · 自由空间损耗 -%.2f dB · 接收增益 %+.2f dBi":
        "EIRP %+.2f dBm · Free-space loss -%.2f dB · Rx gain %+.2f dBi",
    "结论": "Conclusion",
    "%s · 链路余量 %+.2f dB": "%s · Link margin %+.2f dB",
    "批量结果总结": "Batch summary",
    "CSV / 文本文件": "CSV / text files",
    "已取消批量计算": "Batch calculation cancelled",
    "无法读取文件。\n\n%s": "Unable to read the file.\n\n%s",
    "失败：%s": "failed: %s",
    "批量计算失败：%s": "Batch calculation failed: %s",
    "没有可用的数据行。\n\n%s\n\n列序：场景名称, 频段(MHz), 距离, "
    "发射功率(dBm), 发射增益(dBi), 接收增益(dBi), 损耗(dB), "
    "灵敏度(dBm)，末列可选填距离单位(km/m/mi/ft)，不填按 km":
        "No usable data rows.\n\n%s\n\nColumn order: scenario name, frequency (MHz), distance, "
        "Tx power (dBm), Tx gain (dBi), Rx gain (dBi), loss (dB), sensitivity (dBm), with an "
        "optional distance unit (km/m/mi/ft) in the last column; km is assumed when omitted",
    "失败：%d 行全部无效": "failed: all %d rows are invalid",
    "批量计算失败：没有可用数据行": "Batch calculation failed: no usable data rows",
    "链路预算批量结果_%s.csv": "link_budget_batch_%s.csv",
    "已取消保存，批量结果未写出": "Save cancelled — batch results were not written",
    "目标文件正被占用，请关闭后重试或另选位置。":
        "The target file is in use — close it and retry, or choose another location.",
    "失败：结果文件被占用": "failed: the result file is in use",
    "批量结果保存失败：文件被占用": "Batch results not saved: the file is in use",
    "写入结果文件失败。\n\n%s": "Failed to write the result file.\n\n%s",
    "批量结果保存失败：%s": "Batch results not saved: %s",
    "读入 %d 行，成功 %d 行，失败 %d 行 → %s":
        "Read %d rows, %d succeeded, %d failed → %s",
    "成功 %d 行，失败 %d 行。": "%d rows succeeded, %d failed.",
    "结果已保存：": "Results saved to:",
    "前几条失败原因：": "First failures:",
    "第 %d 行：%s": "Row %d: %s",
    "……其余 %d 条见状态栏与运行日志":
        "…the other %d are listed in the status bar and the activity log",
    "\n\n是否把成功的 %d 条写入历史归档？":
        "\n\nWrite the %d successful rows into the history archive?",
    "历史文件不可写。\n\n%s": "The history file is not writable.\n\n%s",
    "批量结果已存 CSV，但写入归档失败":
        "Batch results were saved to CSV, but writing to the archive failed",
    "批量写入归档 %d 条，当前共 %d 条": "Batch archived %d records, %d in total",
    "批量完成：成功 %d 行，失败 %d 行，结果见 %s":
        "Batch done: %d succeeded, %d failed, results in %s",
    "批量完成：%d 行全部成功，结果见 %s":
        "Batch done: all %d rows succeeded, results in %s",
    "导出 %d 条记录 → %s": "Exported %d records → %s",
    "失败：文件被占用或无写入权限": "failed: file in use or no write permission",
    "导出失败：文件被占用或无写入权限":
        "Export failed: file in use or no write permission",
    "目标文件正被其他程序占用（例如已在 Excel 中打开），"
    "请关闭后重试，或另选保存位置。":
        "The target file is locked by another program (for example an open Excel window). "
        "Close it and retry, or choose another location.",
    "写入文件时出错。\n\n%s": "Error while writing the file.\n\n%s",
    "导出失败：%s": "Export failed: %s",
    "已导出 %d 条记录到 %s": "Exported %d records to %s",
    "已导出 %d 条记录：\n%s": "Exported %d records:\n%s",
    "当前没有可导出的记录。": "There are no records to export.",
    "导出中止：暂无归档记录": "Export stopped: there are no archived records",
    "链路预算记录_%s.csv": "link_budget_records_%s.csv",
    "CSV 文件": "CSV files",

    # —— 高级传播模型 / 方向图 ——
    "  传播模型  ": "  Propagation  ",
    "传播模型与降雨可用度": "Propagation models & rain availability",
    "启用高级传播": "Enable advanced propagation",
    "降雨时间百分比随环境修正启用；高级传播开关控制绕射、地面反射、多径裕量与方向图。":
        "Rain time percentage follows Environment; Advanced controls diffraction, reflection, multipath margin and patterns.",
    "雨衰时间百分比 / 可用度": "Rain time percentage / availability",
    "由雨区 R0.1 和纬度按 P.530 换算；可用度 = 100% − 时间百分比，仅指降雨。":
        "Convert zone R0.1 by P.530 and latitude. Availability = 100% − time percentage; rain only.",
    "随环境修正启用": "Enabled with environment correction",
    "时间百分比": "Time percentage",
    "时间百分比 p": "Time percentage p",
    "站点纬度": "Site latitude",
    "降雨可用度：%.3f%%　·　超出时间：%.3f%%": "Rain availability: %.3f%% · exceeded: %.3f%%",
    "p 范围：0.001%~1%": "Valid p range: 0.001%~1%",
    "ITU-R P.526 单刃峰绕射": "ITU-R P.526 single knife-edge diffraction",
    "障碍顶与两端挂高须使用同一地面基准；位置为距 A 端的路径百分比。":
        "Obstacle and antenna heights must share one ground datum; position is the path percentage from A.",
    "启用单刃峰绕射": "Enable single knife-edge diffraction",
    "采用 4/3 等效地球半径；ν=0 时绕射损耗约 6 dB。":
        "Uses a 4/3 effective Earth radius; loss is about 6 dB at ν=0.",
    "两径地面反射 / 多径": "Two-ray ground reflection / multipath",
    "直射波与一次地面反射波按场强相干叠加；挂高共用单刃峰卡片中的 A/B 站挂高。":
        "Direct and single ground-reflected fields add coherently; antenna heights are shared with the knife-edge card.",
    "启用两径地面反射": "Enable two-ray ground reflection",
    "地面反射系数": "Ground reflection coefficient",
    "地面反射系数 Γ": "Ground reflection coefficient Γ",
    "其他多径衰落裕量": "Additional multipath fade margin",
    "Γ 范围 −1~1；0 表示无反射，−1 表示理想反相全反射。多径裕量不依赖反射开关。":
        "Γ range −1~1: 0 = no reflection, −1 = ideal inverted total reflection. Fade margin is independent of this switch.",
    "实际天线方向图": "Measured antenna patterns",
    "导入 CSV：离轴角(°), 相对增益(dB)。按峰值归一化并线性插值，主增益仍在计算面板填写。":
        "Import CSV: off-axis angle (°), relative gain (dB). Peak-normalized and interpolated; enter boresight gains in Calculator.",
    "发射离轴角": "Tx off-axis angle",
    "接收离轴角": "Rx off-axis angle",
    "导入发射方向图": "Import Tx pattern",
    "导入接收方向图": "Import Rx pattern",
    "清空方向图": "Clear patterns",
    "发射": "Tx",
    "接收": "Rx",
    "%s方向图：未导入（离轴修正 0 dB）": "%s pattern: not imported (0 dB off-axis correction)",
    "%s方向图：%s（%d 点）": "%s pattern: %s (%d points)",
    "已导入": "imported",
    "导入天线方向图": "Import antenna pattern",
    "导入失败": "Import failed",
    "已导入%s方向图，共 %d 点": "Imported %s pattern, %d points",
    "已清空天线方向图": "Antenna patterns cleared",
    "应用并重新计算": "Apply & recalculate",
    "参数修改后自动刷新；曲线会随距离重新计算各传播分量，不使用固定附加损耗。":
        "Changes refresh automatically; curves recompute every propagation component with distance, not as a fixed loss.",
    "%s需为有效数字": "%s must be a valid number",
    "%s超出有效范围": "%s is outside the valid range",
    "降雨率": "Rain rate",
    "气温": "Temperature",
    "水汽密度": "Water-vapour density",
    "障碍位置须大于 0% 且小于 100%": "Obstacle position must be greater than 0% and less than 100%",
    "传播参数无效：%s": "Invalid propagation parameter: %s",
    "雨衰 %.2f + 大气 %.2f dB（p=%.3g%%，降雨可用度 %.3f%%）":
        "Rain %.2f + atmosphere %.2f dB (p=%.3g%%, rain availability %.3f%%)",
    "绕射 %.2f dB（ν=%.2f）": "Diffraction %.2f dB (ν=%.2f)",
    "两径修正 %+.2f dB": "Two-ray correction %+.2f dB",
    "多径裕量 %.2f dB": "Multipath margin %.2f dB",
    "方向图增益：发射 %+.2f / 接收 %+.2f dB": "Pattern gain: Tx %+.2f / Rx %+.2f dB",
    "未启用传播修正": "Propagation correction disabled",
    "；": "; ",
    "传播等效附加损耗": "Equivalent propagation loss",
    "传播修正：%s": "Propagation correction: %s",
    "对比方案 %d 条　·　各曲线使用各自保存的传播配置":
        "%d comparison schemes · each curve uses its saved propagation configuration",
    "（含传播等效修正 %+.2f dB）": " (incl. equivalent propagation correction %+.2f dB)",
    "（未启用传播修正）": " (propagation correction disabled)",
    "当前点：%g km / 余量 %+.2f dB　·　0 dB 处理论最大距离：%s%s　·　曲线%s，按已启用模型随距离计算":
        "Current: %g km / margin %+.2f dB · theoretical max at 0 dB: %s%s · curve%s, recomputed with distance using enabled models",
    "发射功率 %+.2f dBm · 发射增益 %+.2f dBi · 馈线损耗 -%.2f dB":
        "Tx power %+.2f dBm · Tx gain %+.2f dBi · feedline loss -%.2f dB",
    "传播等效附加损耗 %+.2f dB · 接收功率 %+.2f dBm · 灵敏度 %.2f dBm":
        "Equivalent propagation loss %+.2f dB · Rx power %+.2f dBm · sensitivity %.2f dBm",
    "传播分量：雨衰 %.2f · 大气 %.2f · 绕射 %.2f · 两径修正 %+.2f · 多径裕量 %.2f dB":
        "Components: rain %.2f · atmosphere %.2f · diffraction %.2f · two-ray %+.2f · multipath margin %.2f dB",
    "方向图相对增益：发射 %+.2f dB · 接收 %+.2f dB":
        "Relative pattern gain: Tx %+.2f dB · Rx %+.2f dB",
    "（理论估算，仅包含上述已启用模型；复杂地形、多刃峰与非均匀降雨仍须现场复核）":
        "(Theoretical estimate with only the enabled models above; complex terrain, multiple edges and non-uniform rain still require field verification)",
    "方向图第 %d 行不足两列，应为角度和相对增益": "Pattern row %d needs two columns: angle and relative gain",
    "方向图第 %d 行不是有效数字": "Pattern row %d is not numeric",
    "方向图第 %d 行角度须在 0~180°，增益须为有限数值":
        "Pattern row %d needs an angle in 0~180° and a finite gain",
    "方向图至少需要两个有效角度点": "A pattern needs at least two valid angle points",
    "方向图最多支持 721 个点，请先抽稀后导入": "Patterns support at most 721 points; decimate before import",
    "方向图存在重复角度，请先去重": "Duplicate pattern angles found; remove duplicates first",
    "输入频率": "Frequency as entered",
    "频率单位": "Frequency unit",
    "传播等效附加损耗(dB)": "Equivalent propagation loss (dB)",
    "雨衰(dB)": "Rain attenuation (dB)",
    "大气吸收(dB)": "Atmospheric absorption (dB)",
    "绕射损耗(dB)": "Diffraction loss (dB)",
    "两径修正(dB)": "Two-ray correction (dB)",
    "多径裕量(dB)": "Multipath margin (dB)",
    "发射方向图增益(dB)": "Tx pattern gain (dB)",
    "接收方向图增益(dB)": "Rx pattern gain (dB)",
    "降雨可用度(%)": "Rain availability (%)",

    "降雨可用度(%)": "Rain availability (%)",
    "A→B 链路余量(dB)": "A→B link margin (dB)",
    "B→A 链路余量(dB)": "B→A link margin (dB)",
    "A→B：接收功率 %.2f dBm　　链路余量 %+.2f dB": "A→B: Rx power %.2f dBm   link margin %+.2f dB",
    "B→A：接收功率 %.2f dBm　　链路余量 %+.2f dB": "B→A: Rx power %.2f dBm   link margin %+.2f dB",
    "A/B 站挂高不能为负数": "Site A/B antenna heights cannot be negative",
    "障碍高度须为不小于 0 的有限数值": "Obstacle height must be a finite value no less than 0",
    "项目文件版本号无效：%s": "Invalid project version: %s",
    "项目版本 %s 与当前软件不兼容": "Project version %s is incompatible with this software",
    "对比方案": "Comparison scheme",
    "项目已载入，但请修正标红参数后重新计算": "Project loaded; correct the highlighted fields and recalculate",
    "已套用当前环境与高级传播配置。": "Current environment and advanced propagation settings were applied.",
    "　·　两径振荡需检查中间凹陷": " · check intermediate fades in the two-ray curve",

    # —— 说明文档（整篇）——
    "%s V%s · 使用说明": "%s V%s · User Guide",
    "本软件为桌面离线工具（Windows 优先，兼容其他平台），全部计算在本机完成，不联网、不上传任何数据。":
        "This offline desktop tool prioritizes Windows and also supports other desktop platforms. All calculations stay local; no network access or data upload.",
    "一、计算规范来源":
        "1. Sources of the calculation rules",
    "软件内频段统一按 MHz、距离统一按 km 套公式，常数取 32.45，与工程手册常用写法一致；频率可在输入框右侧切换 MHz / GHz，距离可切换 km / m / mi / ft，发射功率可切换 dBm / W / mW，进入计算前都会先换算到基准单位。":
        "Inside the software, frequency is always applied in MHz, distance in km and the constant is 32.45, matching common engineering handbooks. Frequency can be switched between MHz / GHz on the right of the field, distance between km / m / mi / ft, and Tx power between dBm / W / mW; everything is converted to the base unit before calculating.",
    "二、计算公式":
        "2. Formulas",
    "链路余量(dB) = 接收功率 - 接收灵敏度":
        "Link margin(dB) = Rx power - Rx sensitivity",
    "最大距离：20lg d = Pt + Gt - L - Le + Gr - S - 32.45 - 20lg f":
        "Max distance: 20lg d = Pt + Gt - L - Le + Gr - S - 32.45 - 20lg f",
    "判定规则：余量大于 0 判定链路余量充足；余量小于等于 0 判定链路余量不足。":
        "Verdict rule: margin > 0 → link margin sufficient; margin ≤ 0 → link margin insufficient.",
    "三、参数说明":
        "3. Parameters",
    "工作频段：载波中心频率，单位 MHz 或 GHz，必须大于 0；界面会在频段行提示波长 λ。":
        "Operating frequency: carrier centre frequency in MHz or GHz, must be greater than 0; the wavelength λ is shown as a hint on the frequency row.",
    "传输距离：收发天线间视距距离，可选 km / m / mi / ft，软件统一换算成 km 后再套入公式；1 mi = 1.609344 km，1 ft = 0.3048 m。":
        "Link distance: line-of-sight distance between the antennas, selectable in km / m / mi / ft; the value is converted to km before the formula is applied (1 mi = 1.609344 km, 1 ft = 0.3048 m).",
    "发射功率：发射机输出功率，默认 dBm，可正可负；切到 W 或 mW 时按 10lg(P/mW) 折成 dBm，1 W = 1000 mW = 30 dBm。":
        "Tx power: transmitter output power, dBm by default, positive or negative; when switched to W or mW it is converted with 10lg(P/mW), where 1 W = 1000 mW = 30 dBm.",
    "发射天线增益 / 接收天线增益：单位 dBi，可正可负。":
        "Tx antenna gain / Rx antenna gain: in dBi, positive or negative.",
    "馈线及附加总损耗：馈线、接头、避雷器等全部损耗之和，单位 dB，不能为负数；可用“工程辅助”的线缆损耗估算一键填入。":
        "Total feedline and extra loss: sum of all losses from feeder, connectors, surge arresters and so on, in dB, never negative; the cable loss estimator on the Engineering Tools tab can fill it in with one click.",
    "接收灵敏度：接收机可解调的最小功率，单位 dBm，可正可负。":
        "Rx sensitivity: the minimum power the receiver can demodulate, in dBm, positive or negative.",
    "四、操作方式与快捷键（重要）":
        "4. Operation and shortcuts (important)",
    "① 在任一输入框内按 Enter 键，即可直接开始计算；参数区底部也有醒目的“计算”按钮。":
        "(1) Press Enter in any input field to calculate immediately; there is also a prominent “Calculate” button at the bottom of the parameter area.",
    "③ 参数区支持鼠标滚轮上下滚动；在小窗口下按钮固定在底部，不会被挤出可视区。":
        "(3) The parameter area scrolls with the mouse wheel; in a small window the buttons stay pinned to the bottom and are never pushed out of view.",
    "Enter = 计算（在任一输入框内）　　Ctrl+S = 保存记录　　Ctrl+R = 重置":
        "Enter = calculate (in any input field)    Ctrl+S = save record    Ctrl+R = reset",
    "菜单“视图”可切换亮色 / 暗色主题与中文 / English 界面；切换主题或语言不会丢失已填参数。":
        "The View menu switches the light / dark theme and the Chinese / English interface; switching theme or language never loses the values already entered.",
    "五、输入校验":
        "5. Input validation",
    "每个参数单独校验，空输入、字母、中文、多个小数点等非法格式会被拦截，对应输入框显示红色边框并在下方给出具体提示，不会进入计算。":
        "Every parameter is validated on its own: empty input, letters, Chinese characters, multiple decimal points and similar invalid formats are blocked, the field turns red with a specific hint below it, and nothing reaches the calculation.",
    "数值虽合法但明显超出常规工程区间时（例如频率低于 1 MHz、距离超过 1 万 km），软件仍允许计算，但会在状态栏提示该结果属于理论极端场景。":
        "When a value is legal but clearly outside the normal engineering range (for example below 1 MHz or beyond 10000 km), the software still calculates but warns in the status bar that the result is a theoretical extreme case.",
    "六、环境修正（雨衰 / 大气吸收）":
        "6. Environment correction (rain / atmospheric absorption)",
    "勾选“启用”后，按所选雨区（或手填降雨率）、极化方式计算雨衰，按气温与水汽密度计算氧气 / 水汽吸收，附加损耗叠加到链路预算上，结果自动刷新。":
        "With “Enable” ticked, rain attenuation is computed from the selected rain zone (or a manually entered rain rate) and the polarization, oxygen / water-vapour absorption from temperature and water-vapour density; the extra loss is added to the link budget and the result refreshes automatically.",
    "雨衰 γ = k·R^α（k、α 查 ITU-R P.838-3 表 1，频率对数插值、按极化倾角合成）；有效路径 d_eff = d/(1+d/d0)，d0 = 35·e^(−0.015R)":
        "Rain γ = k·R^α (k, α from ITU-R P.838-3 Table 1, log-interpolated in frequency and combined by polarization tilt); effective path d_eff = d/(1+d/d0), d0 = 35·e^(−0.015R)",
    "大气吸收：氧气项 + 水汽项，按温压湿线性修正（60 GHz / 22 GHz 吸收峰）":
        "Atmospheric absorption: oxygen term + water-vapour term, corrected linearly by temperature, pressure and humidity (absorption peaks at 60 GHz / 22 GHz)",
    "七、非对称双向链路":
        "7. Asymmetric bidirectional link",
    "勾选后，A→B 使用面板当前的主参数，B→A 另填 B 站发射功率与 A 站接收灵敏度，两个方向各算一次余量，取较差（瓶颈）方向作为判定，结果区同时显示 A→B 与 B→A 两个余量。":
        "When ticked, A→B uses the main parameters on the panel while B→A uses the separately entered B-station Tx power and A-station Rx sensitivity. Each direction gets its own margin, the worse (bottleneck) direction decides the verdict, and the result area shows both the A→B and the B→A margin.",
    "八、余量－距离曲线与敏感性微调":
        "8. Margin–distance curve and sensitivity tuning",
    "曲线页以当前参数为基准，绘制余量随距离变化的曲线：横轴为距离（对数刻度），纵轴为余量（dB）。橙色虚线为 0 dB 门限，曲线与其交点即理论最大可用距离，界面底部同步给出数值。":
        "The curve page plots margin against distance for the current parameters: distance on a log X axis, margin (dB) on the Y axis. The orange dashed line is the 0 dB threshold; where it crosses the curve is the theoretical maximum usable distance, and the value is repeated at the bottom of the page.",
    "“敏感性微调”滑块可实时增减发射功率 Δ 与发射增益 Δ，曲线与当前点标注即时重绘，用于快速判断“功率再高几 dB 能否覆盖到目标距离”，点“归零”可复位。":
        "The “Sensitivity tuning” sliders change Tx power Δ and Tx gain Δ in real time and redraw the curve and the current-point label immediately, which makes it easy to judge whether a few more dB of power would cover the target distance; click “Reset to zero” to restore.",
    "当前点与最大距离标注会垫底色并偏移到曲线一侧，文字不会被曲线穿过。":
        "The current-point and maximum-distance labels sit on a background patch offset to one side of the curve, so the lines never run through the text.",
    "九、多方案对比与导出（PNG / PDF）":
        "9. Multi-scheme comparison and export (PNG / PDF)",
    "点“加入对比”可把当前方案作为对照曲线留在图上（最多 4 条）；在历史归档选中记录后同样可加入对比，参数完全相同的方案不会重复加入；“清空对比”只清对比项，不影响当前结果。":
        "Click “Add to Compare” to keep the current scheme on the chart as a reference curve (up to 4); records selected in History can be added the same way, schemes with identical parameters are never added twice, and “Clear Compare” removes only the comparison items without touching the current result.",
    "“导出 PNG”把曲线页存成图片（非 Windows 平台导出为 PostScript 矢量图）；“导出 PDF 报告”（菜单“文件”）生成含参数表、收支明细、结论的 A4 报告（超页自动续页，页脚标注页码与生成时间），均使用内置编码，不调用外部程序、不需要第三方库。":
        "“Export PNG” saves the curve page as an image (PostScript on non-Windows systems); “Export PDF Report” in the File menu builds an A4 report with the parameter table, the budget breakdown and the conclusion, continuing onto new pages automatically with page numbers and a timestamp in the footer. Both use built-in encoders, call no external programs and need no third-party libraries.",
    "十、批量计算与自动总结":
        "10. Batch calculation and automatic summary",
    "每行独立校验，某行出错只跳过该行；单次最多 2000 行。完成后会弹出“批量结果总结”：给出成功 / 失败行数、余量最大与最小方案、按余量升序的不足清单，以及提升功率 / 换高增益天线等调整建议。":
        "Each row is validated independently and a bad row is simply skipped; up to 2000 rows per run. When finished, a “Batch summary” window shows the number of successful / failed rows, the best and worst margins, the insufficient list in ascending margin order, and suggestions such as raising the power or using a higher-gain antenna.",
    "十一、工程辅助工具":
        "11. Engineering tools",
    "抛物面天线增益估算：按口径 D、频率 f、效率 η 计算 G(dBi)，结果可一键填入发射 / 接收增益。":
        "Parabolic antenna gain: computes G(dBi) from diameter D, frequency f and efficiency η; the result can be filled into the Tx / Rx gain with one click.",
    "G(dBi) = 10lg( η(πD/λ)² )　　 λ(m) = 299792458 / f(Hz)":
        "G(dBi) = 10lg( η(πD/λ)² )    λ(m) = 299792458 / f(Hz)",
    "接收灵敏度估算：按带宽、噪声系数与所需 SNR 估算噪声底与灵敏度，可一键填入接收灵敏度。":
        "Receiver sensitivity: estimates the noise floor and sensitivity from bandwidth, noise figure and required SNR, and can fill in the Rx sensitivity with one click.",
    "N(dBm) ≈ -174 + 10lg B(Hz) + NF　　 S = N + SNR":
        "N(dBm) ≈ -174 + 10lg B(Hz) + NF    S = N + SNR",
    "第一菲涅尔区半径：按路径总长、频率与取点位置给出 F1 与 60% 净空参考值。":
        "First Fresnel radius: gives F1 and the 60% clearance reference from the total path length, the frequency and the point position.",
    "目标余量反算发射功率：以最近一次计算为基准，反算达到目标余量所需的发射功率，可一键填入。":
        "Reverse-solve Tx power: based on the latest calculation, back-solves the Tx power needed for a target margin and can fill it in with one click.",
    "线缆损耗估算：选线缆型号（RG 系列、LMR 系列、1/2″~1-5/8″ 馈管等）、填长度与频率，按内置对数插值表估算馈线损耗，可一键填入“馈线及附加损耗”。":
        "Cable loss estimator: pick a cable type (RG series, LMR series, 1/2 in to 1-5/8 in heliax, etc.), enter length and frequency to estimate feeder loss from the built-in log-interpolation table, then fill it into “Total feedline and extra loss” with one click.",
    "菲涅尔遮挡判定：输入两端挂高与障碍高度，判定第一菲涅尔区是否被遮挡（60% 净空是否被侵入），并给出为达到 60% 净空所需额外升塔的高度；障碍高度留空时给出临界遮挡高度。":
        "Fresnel obstruction check: enter both antenna heights and the obstacle height to see whether the first Fresnel zone is obstructed (whether the 60% clearance is intruded) and how much extra tower height is needed to reach that clearance; leave the obstacle height blank to get the critical obstruction height.",
    "工程辅助各项均为通用工程近似，用于方案初筛；精确选型仍以厂商数据与现场勘测为准。":
        "All engineering tools are general engineering approximations meant for early screening; final selection still relies on manufacturer data and on-site survey.",
    "十二、历史归档与项目文件":
        "12. History archive and project files",
    "菜单“文件”可把当前参数与对比方案保存为 .msl 项目文件，或载入已有项目，便于一个项目多方案存档与分享；“存为预设”可把常用参数存进预设栏（带★标记，右键删除）。":
        "The File menu saves the current parameters and comparison schemes as an .msl project file, or loads an existing project, which makes multi-scheme archiving and sharing easy; “Save Preset” stores frequently used parameters in the preset bar (marked with ★, right-click to delete).",
    "十三、本地文件与运行日志":
        "13. Local files and activity log",
    "历史记录与运行日志优先保存在程序同目录；目录不可写时自动退回用户数据目录。历史为 history.json，日志为 mingshi.log，按“时间 | 操作 | 详情”追加，可在“运行日志”页查看、清空或直接打开。日志超过 300 KB 时只保留最近 300 行。":
        "History and logs are stored beside the program when writable, otherwise in the user data directory. history.json stores records and mingshi.log appends time | action | detail; the Activity Log page can view, clear or open it. Logs over 300 KB keep only the latest 300 lines.",
    "主题、语言与自定义预设保存在 settings.json，存储位置与历史记录相同；导出的 CSV 使用 utf-8-sig 编码，Excel 直接打开不乱码。":
        "Theme, language and custom presets are stored in settings.json beside the history data; exported CSV uses utf-8-sig so Excel opens it without mojibake.",
    "十四、适用边界与免责":
        "14. Limits and disclaimer",
    "本工具结果仅可作为方案初筛、链路可行性判断的理论参考，不可替代现场实测勘测，也不作为工程验收或设备选型的唯一依据。":
        "Results are a theoretical reference for early screening and link feasibility only. They cannot replace an on-site survey and are not the sole basis for acceptance testing or equipment selection.",

    # 高级传播说明（与中文正文逐条对应）
    "自由空间损耗按 ITU-R P.525-3 计算；链路余量参照 YD/T 2721-2014；雨衰采用 P.838-3 与 P.530 有效路径和时间百分比换算，大气吸收参考 P.676；单刃峰绕射采用 P.526，另提供平地面两径反射与 CSV 实测方向图插值。":
        "FSPL follows ITU-R P.525-3 and margin follows YD/T 2721-2014. Rain uses P.838-3 and P.530 effective-path/time-percentage methods; gas absorption references P.676. Knife-edge diffraction follows P.526, with flat-ground two-ray reflection and measured CSV pattern interpolation.",
    "EIRP(dBm) = 发射功率 + 发射天线增益 + 发射方向图相对增益 - 馈线损耗":
        "EIRP(dBm) = Tx power + Tx antenna gain + Tx relative pattern gain - feedline loss",
    "接收功率(dBm) = EIRP + 接收天线增益 + 接收方向图相对增益 - FSPL - 路径附加损耗":
        "Rx power(dBm) = EIRP + Rx antenna gain + Rx relative pattern gain - FSPL - extra path loss",
    "环境修正与高级传播的附加损耗 Le 作为路径损耗参与预算；馈线损耗只影响 EIRP，方向图相对增益分别叠加到发、收天线增益。":
        "Environment and advanced propagation loss Le is treated as path loss. Feedline loss affects EIRP only; relative pattern gains are added to the respective Tx/Rx antenna gains.",
    "② 环境修正、传播模型与非对称双向链路改动后，结果会自动刷新，无需再点计算；参数区底部也有自动刷新提示。":
        "(2) Environment, propagation-model and asymmetric bidirectional changes refresh results automatically; a reminder is also shown on the parameter panel.",
    "雨区下拉会带出该区默认 0.1% 时间降雨率 R0.1；“传播模型”页可填时间百分比 p（0.001%~1%）与站点纬度，按 P.530 换算 A_p，并显示降雨可用度 100%−p。该可用度只描述降雨，不等于整链路综合可用度。":
        "The rain zone supplies its default R0.1. On Propagation, enter p (0.001%~1%) and latitude to convert A_p by P.530; rain availability is 100%−p. It describes rain only, not end-to-end link availability.",
    "高级传播模型（“传播模型”页）": "Advanced propagation models (Propagation tab)",
    "单刃峰绕射：输入同一地面基准下的两端挂高、障碍顶高度与障碍位置，采用 4/3 等效地球半径计算净空和 ν，再按 ITU-R P.526 的 J(ν) 求绕射损耗；ν=0 时约 6 dB，ν≤−0.78 时近似为 0 dB。":
        "Single knife-edge: enter antenna and obstacle heights on one ground datum and obstacle position. Clearance and ν use a 4/3 effective Earth radius; ITU-R P.526 J(ν) gives loss: about 6 dB at ν=0 and approximately 0 dB for ν≤−0.78.",
    "ν = h·sqrt(2(d1+d2)/(λd1d2))　　J(ν) = 6.9 + 20lg[sqrt((ν−0.1)²+1)+ν−0.1]":
        "ν = h·sqrt(2(d1+d2)/(λd1d2))    J(ν) = 6.9 + 20log10[sqrt((ν−0.1)²+1)+ν−0.1]",
    "两径地面反射：直射波与一次反射波按场强相干叠加，反射系数 Γ 可取 −1~1；正修正表示损耗，负修正表示相长增益。“其他多径衰落裕量”用于额外预留非理想多径损耗，可独立于两径开关使用。":
        "Two-ray reflection adds direct and single-reflected fields coherently, with Γ in −1~1. Positive correction is loss; negative is constructive gain. Additional multipath fade margin reserves extra loss and works independently of the two-ray switch.",
    "实际天线方向图：发射、接收可分别导入 CSV，每行为“离轴角(°), 相对增益(dB)”，至少两点、最多 721 点。软件按峰值归一化并线性插值；计算面板增益仍表示主轴增益，离轴角与方向图共同给出相对增益。":
        "Measured patterns: import separate Tx/Rx CSV files containing off-axis angle (°), relative gain (dB), with 2~721 points. Values are peak-normalized and linearly interpolated. Calculator gains remain boresight gains; angle and pattern determine the relative correction.",
    "高级传播设置会随当前结果进入曲线、历史、CSV、.msl 项目与 PDF 报告；曲线在每个距离点重新计算雨衰、绕射和两径修正。":
        "Advanced settings are carried into curves, history, CSV, .msl projects and PDF reports. Curves recompute rain, diffraction and two-ray correction at every distance point.",
    "点预设行右侧的“批量”，选择 CSV 即可逐行预算。支持 7 / 8 / 9 列：场景名称（可省略）, 频段(MHz), 距离, 发射功率(dBm), 发射增益(dBi), 接收增益(dBi), 损耗(dB), 灵敏度(dBm)，末列可再填距离单位 km / m / mi / ft。首行若是文字表头会自动跳过，编码支持 UTF-8 与 GBK；每行套用当前环境与高级传播配置，并按该行距离重新计算传播分量。":
        "Click Batch and choose a CSV with 7 / 8 / 9 columns: scenario (optional), frequency (MHz), distance, Tx power, Tx/Rx gain, loss and sensitivity, plus an optional distance unit. Text headers are skipped; UTF-8 and GBK are supported. Every row uses the current environment/advanced configuration and recomputes propagation at its own distance.",
    "计算后点“保存记录”写入历史。历史页顶部可输入关键词搜索、按余量筛选（全部 / 仅不足 / 仅充足），点表头可按该列升序 / 降序排列；双击某行可把参数（含输入单位、环境、高级传播与双向设置）回填到计算面板。":
        "Save calculated results to History. Search, filter and column sorting are available. Double-clicking recalls entered units, environment, advanced propagation and bidirectional settings to the Calculator.",
    "雨衰时间百分比采用 P.530 的 0.001%~1% 区间近似换算，未做逐秒降雨统计与雨高修正；大气吸收为经验拟合。绕射仅支持单刃峰，地面反射采用平地面两径模型，未包含复杂地形、多刃峰、粗糙面散射与实测多径时延。":
        "Rain percentages use the P.530 approximation over 0.001%~1%, without second-by-second rain statistics or rain-height correction; gas absorption is empirical. Diffraction supports one knife edge and reflection uses flat-ground two-ray geometry; complex terrain, multiple edges, rough-surface scattering and measured multipath delay are excluded.",
    "方向图精度取决于用户导入的数据；未导入时按主轴方向计算。":
        "Pattern accuracy depends on imported data; without a pattern, boresight gain is used.",
}


def _(text):
    """运行期翻译；中文模式原样返回，英文模式查翻译表"""
    if LANG == "zh" or not text:
        return text
    return _TRANSLATIONS.get(text, text)


def set_lang(lang):
    global LANG
    LANG = lang if lang in ("zh", "en") else "zh"


def enable_dpi_awareness():
    """Windows 高分屏下避免界面发虚：优先 Per-Monitor v2，逐级回退"""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        # Win10 1703+：Per-Monitor DPI Awareness v2（上下文句柄 -4）
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
            return
        except Exception:
            pass
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)   # Per-Monitor v1
            return
        except Exception:
            pass
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)   # System DPI
            return
        except Exception:
            pass
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    except Exception:
        pass


# ----------------------------------------------------------------------------
# 九·补、PDF 报告生成（纯标准库：手写 PDF 结构 + 内置 CID 中文字体，零依赖）
# ----------------------------------------------------------------------------

def _pdf_hex(text):
    """字符串 → UTF-16BE 十六进制，供 UniGB-UCS2-H 编码的 CID 字体使用"""
    return text.encode("utf-16-be").hex().upper()


def _pdf_text_width(text, size):
    """粗估 PDF 文本宽度：CJK/全角按 1 em，ASCII 按 0.5 em"""
    return sum(size * (1.0 if ord(ch) >= 0x2E80 else 0.5) for ch in text)


def _pdf_wrap(text, size, max_width):
    """按可用宽度把一行拆成多行：优先在空格处断行，中文可逐字断开"""
    lines = []
    cur = ""
    for ch in text:
        if cur and _pdf_text_width(cur + ch, size) > max_width:
            cut = cur.rfind(" ")
            # 英文尽量整词换行；词太长或中文则直接断字
            if cut > 0 and ord(ch) < 0x2E80 and len(cur) - cut <= 18:
                lines.append(cur[:cut])
                cur = cur[cut + 1:] + ch
            else:
                lines.append(cur)
                cur = ch
        else:
            cur += ch
    if cur or not lines:
        lines.append(cur)
    return lines


def write_pdf_report(path, title, blocks):
    """生成文本 PDF 报告（A4，自动分页，带页脚）。

    blocks: [(标题, [正文行, ...]), ...]。中文使用内置 CID 字体 STSong-Light，
    无需嵌入字体文件；主流 PDF 阅读器（含 Windows 自带）均可正确显示中文。
    长行按可用宽度自动折行，内容超出一页时自动续页，页脚标注页码与生成时间。
    """
    import zlib

    W, H = 595, 842          # A4 (pt)
    margin_x, top_y = 48, H - 52
    bottom_y = 64            # 正文下边界，给页脚留空间
    max_width = W - 2 * margin_x
    line_h = 13

    pages = []
    state = {"ops": [], "y": top_y}

    def new_page():
        pages.append(state["ops"])
        state["ops"] = []
        state["y"] = top_y

    def emit(text, size=11, bold=False):
        font_size = size + (2 if bold else 0)
        for piece in _pdf_wrap(text, font_size, max_width):
            if state["y"] < bottom_y:
                new_page()
            state["ops"].append("BT /F1 %d Tf 1 0 0 1 %d %d Tm <%s> Tj ET"
                                % (font_size, margin_x, state["y"], _pdf_hex(piece)))
            state["y"] -= line_h

    emit(title, 17, True)
    state["y"] -= 3
    for heading, body in blocks:
        state["y"] -= 2
        emit(heading, 12, True)
        for ln in body:
            emit(ln, 10, False)
        state["y"] -= 2
    pages.append(state["ops"])

    total = len(pages)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    for idx, ops in enumerate(pages, 1):
        foot = _("第 %d / %d 页  |  %s  |  生成于 %s") % (
            idx, total, "%s V%s" % (_(APP_NAME), APP_VERSION), stamp)
        ops.append("0.5 w 0.75 0.75 0.75 RG %d 48 m %d 48 l S" % (margin_x, W - margin_x))
        ops.append("BT /F1 8 Tf 1 0 0 1 %d 34 Tm <%s> Tj ET" % (margin_x, _pdf_hex(foot)))

    bodies = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        # Type0 复合字体 → CIDFont（非嵌入，阅读器用内置 STSong 替代字体）
        3: (b"<< /Type /Font /Subtype /Type0 /BaseFont /STSong-Light "
            b"/Encoding /UniGB-UCS2-H /DescendantFonts [4 0 R] >>"),
        4: (b"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /STSong-Light "
            b"/CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 2 >> "
            b"/FontDescriptor 5 0 R /DW 1000 /W [1 95 500 814 939 500] >>"),
        5: (b"<< /Type /FontDescriptor /FontName /STSong-Light /Flags 4 "
            b"/FontBBox [-25 -254 1000 880] /ItalicAngle 0 /Ascent 880 "
            b"/Descent -120 /CapHeight 880 /StemV 93 >>"),
    }
    kids = []
    for idx, ops in enumerate(pages):
        page_no = 6 + 2 * idx
        content_no = page_no + 1
        kids.append("%d 0 R" % page_no)
        data = zlib.compress("\n".join(ops).encode("ascii"))
        bodies[page_no] = ("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
                           "/Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>"
                           % (W, H, content_no)).encode("ascii")
        bodies[content_no] = (b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(data)
                              + data + b"\nendstream")
    bodies[2] = ("<< /Type /Pages /Kids [%s] /Count %d >>"
                 % (" ".join(kids), len(pages))).encode("ascii")

    count = max(bodies) + 1
    pdf = bytearray()
    pdf += b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"
    offsets = {}
    for number in range(1, count):
        offsets[number] = len(pdf)
        pdf += ("%d 0 obj\n" % number).encode("ascii") + bodies[number] + b"\nendobj\n"

    xref_pos = len(pdf)
    pdf += ("xref\n0 %d\n" % count).encode("ascii")
    pdf += b"0000000000 65535 f \r\n"
    for number in range(1, count):
        pdf += ("%010d 00000 n \r\n" % offsets[number]).encode("ascii")
    pdf += ("trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF"
            % (count, xref_pos)).encode("ascii")

    with open(path, "wb") as fp:
        fp.write(pdf)


class MingshiApp(tk.Tk):
    """主窗口：计算面板 / 余量曲线 / 历史归档 / 运行日志 / 说明文档"""

    def __init__(self):
        super().__init__()
        self.report_callback_exception = self._on_uncaught_exception
        # 窗口尺寸按屏幕自适应：既不过宽过高，也不强制超出可用高度导致底部状态栏被裁掉
        try:
            sw = self.winfo_screenwidth()
            sh = self.winfo_screenheight()
        except Exception:
            sw, sh = 1366, 768
        win_w = max(880, min(1180, sw - 60))
        win_h = max(540, min(820, sh - 90))
        self.geometry("%dx%d" % (win_w, win_h))
        self.minsize(min(900, win_w), min(540, win_h))
        self._load_icon()

        # 状态变量只创建一次：主题/语言切换时重建界面会复用它们，输入值不丢失
        self._init_state_vars()

        # 读取持久化设置（主题 / 语言 / 自定义预设），在构建界面前生效
        self._settings = load_settings()
        set_theme(self._settings.get("theme", "light"))
        set_lang(self._settings.get("lang", "zh"))
        self._custom_presets = list(self._settings.get("custom_presets", []))

        self.title("%s V%s" % (_(APP_NAME), APP_VERSION))
        self.configure(bg=COLOR_BG)
        self._bind_shortcuts()
        self._build_all()

        self._records = load_history()
        self._refresh_history_view()
        log_write(_("启动"), _("版本 %s，载入历史 %d 条，日志 %s")
                  % (APP_VERSION, len(self._records), LOG_FILE))
        self._refresh_log_view()
        self._status(_("就绪：录入参数后点击计算"), COLOR_MUTED)

    def _init_state_vars(self):
        """创建跨界面重建持久的状态变量（输入值由这些变量承载，重建不丢）"""
        self.entries = {}
        self.error_labels = {}
        self._records = []
        self._calculating = False
        self._last_result = None
        self._bidir_result = None          # 非对称双向时的完整双方向结果
        self._compare = []
        self._legend_font = tkfont.Font(family=FONT_UI, size=8)
        self.dist_unit_var = tk.StringVar(value="km")
        self.pt_unit_var = tk.StringVar(value="dBm")
        self.freq_unit_var = tk.StringVar(value="MHz")
        self._dist_hint_shown = False
        self._pt_hint_shown = False
        self._freq_hint_shown = False
        # 环境修正
        self.var_env_enable = tk.BooleanVar(value=False)
        self.var_rain_zone = tk.StringVar(value="华北")
        self.var_rain_rate = tk.StringVar(value="28")
        self.var_pol = tk.StringVar(value="circular")
        self.var_temp = tk.StringVar(value="15")
        self.var_wvd = tk.StringVar(value="7.5")
        self.var_time_percentage = tk.StringVar(value="0.1")
        self.var_latitude = tk.StringVar(value="40")
        # 高级传播：单刃峰、两径地面反射、多径裕量与实测方向图
        self.var_advanced_enable = tk.BooleanVar(value=False)
        self.var_diffraction = tk.BooleanVar(value=False)
        self.var_ground = tk.BooleanVar(value=False)
        self.var_path_ha = tk.StringVar(value="30")
        self.var_path_hb = tk.StringVar(value="30")
        self.var_path_obstacle = tk.StringVar(value="35")
        self.var_path_pos = tk.StringVar(value="50")
        self.var_reflection = tk.StringVar(value="-1")
        self.var_fade_margin = tk.StringVar(value="0")
        self.var_tx_angle = tk.StringVar(value="0")
        self.var_rx_angle = tk.StringVar(value="0")
        self._tx_pattern = []
        self._rx_pattern = []
        self._tx_pattern_name = ""
        self._rx_pattern_name = ""
        self.pattern_status_labels = {}
        # 非对称双向
        self.var_bidir = tk.BooleanVar(value=False)
        self.var_pt_b = tk.StringVar(value="20")
        self.var_sens_a = tk.StringVar(value="-95")
        # 历史筛选 / 排序
        self._hist_search = tk.StringVar()
        self._hist_filter = tk.StringVar(value="全部")
        self._sort_col = "time"
        self._sort_rev = False
        # 曲线敏感性滑块
        self.var_sens_pt = tk.DoubleVar(value=0.0)
        self.var_sens_gt = tk.DoubleVar(value=0.0)
        # 环境修正 / 双向链路改动后自动刷新结果（去抖，避免逐字符输入时反复计算）
        self._ui_ready = False
        self._auto_job = None
        for _var in (self.var_env_enable, self.var_rain_rate, self.var_pol,
                     self.var_temp, self.var_wvd, self.var_time_percentage, self.var_latitude,
                     self.var_bidir, self.var_pt_b, self.var_sens_a,
                     self.var_advanced_enable, self.var_diffraction, self.var_ground,
                     self.var_path_ha, self.var_path_hb, self.var_path_obstacle,
                     self.var_path_pos, self.var_reflection, self.var_fade_margin,
                     self.var_tx_angle, self.var_rx_angle):
            _var.trace_add("write", self._schedule_auto_refresh)
        self._settings = {}
        self._custom_presets = []

    def _build_all(self):
        """构建整棵界面树；主题/语言切换时销毁重建即可"""
        self._init_style()
        self._build_menu()
        self._build_header()
        # 状态栏先于主体布局，确保窗口变矮时优先预留它的高度，文字不会被裁掉
        self._build_statusbar()
        self._build_body()
        self._ui_ready = True

    def _bind_shortcuts(self):
        self.bind("<Control-s>", lambda e: self.on_save())
        self.bind("<Control-r>", lambda e: self.on_reset())

    def _rebuild_ui(self):
        """主题/语言切换：保留输入值与结果，销毁重建界面"""
        snap = self._snapshot_state()
        try:
            tab = self.notebook.index(self.notebook.select())
        except Exception:
            tab = 0
        for w in self.winfo_children():
            w.destroy()
        self.configure(bg=COLOR_BG)
        self._build_all()
        self._restore_state(snap)
        try:
            self.notebook.select(tab)
        except Exception:
            pass
        self._refresh_history_view()
        self._refresh_log_view()
        if self._last_result:
            self._show_result(self._last_result["result"])
        self._draw_chart()

    def _snapshot_state(self):
        snap = {"entries": {}, "name": ""}
        for k, e in self.entries.items():
            try:
                snap["entries"][k] = e.get()
            except Exception:
                snap["entries"][k] = ""
        try:
            snap["name"] = self.name_entry.get()
        except Exception:
            snap["name"] = ""
        return snap

    def _restore_state(self, snap):
        for k, text in snap.get("entries", {}).items():
            if k in self.entries:
                self.entries[k].delete(0, "end")
                self.entries[k].insert(0, text)
        try:
            self.name_entry.delete(0, "end")
            self.name_entry.insert(0, snap.get("name", ""))
        except Exception:
            pass

    # ---------------- 样式 ----------------
    def _load_icon(self):
        """套用「鸣矢」字标图标；图标缺失时退回系统默认图标，不影响使用"""
        try:
            icon = resource_path(ICON_FILE)
            if os.path.exists(icon):
                self.iconbitmap(icon)
        except (tk.TclError, OSError):
            pass

    def _init_style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure("TNotebook", background=COLOR_BG, borderwidth=0, tabmargins=(0, 3, 0, 0))
        style.configure("TNotebook.Tab", background=COLOR_PANEL, foreground=COLOR_MUTED,
                        padding=(20, 9), font=FONT_BODY, borderwidth=0)
        style.map("TNotebook.Tab",
                  background=[("selected", COLOR_PANEL)],
                  foreground=[("selected", COLOR_CYAN)],
                  padding=[("selected", (20, 10, 20, 9))])

        style.configure("Treeview", background=COLOR_PANEL, fieldbackground=COLOR_PANEL,
                        foreground=COLOR_TEXT, rowheight=26, font=mono_font(9),
                        borderwidth=0)
        style.configure("Treeview.Heading", background=COLOR_FIELD, foreground=COLOR_MUTED,
                        font=ui_font(9), relief="flat", padding=(6, 8))
        style.map("Treeview", background=[("selected", COLOR_SEL)],
                  foreground=[("selected", COLOR_TEXT)])
        style.map("Treeview.Heading", background=[("active", COLOR_FIELD)])

        style.configure("Vertical.TScrollbar", background=COLOR_FIELD, troughcolor=COLOR_BG,
                        bordercolor=COLOR_BG, arrowcolor=COLOR_MUTED, relief="flat")

    # ---------------- 菜单栏 ----------------
    def _build_menu(self):
        menubar = tk.Menu(self)

        m_file = tk.Menu(menubar, tearoff=0)
        m_file.add_command(label=_("保存项目文件 (.msl)") + "...", command=self.on_save_project)
        m_file.add_command(label=_("载入项目文件") + "...", command=self.on_load_project)
        m_file.add_separator()
        m_file.add_command(label=_("导出 PDF 报告") + "...", command=self.on_export_pdf)
        m_file.add_command(label=_("导出历史 CSV"), command=self.on_export_csv)
        m_file.add_separator()
        m_file.add_command(label=_("退出"), command=self.destroy)
        menubar.add_cascade(label=_("文件"), menu=m_file)

        m_view = tk.Menu(menubar, tearoff=0)
        m_theme = tk.Menu(m_view, tearoff=0)
        m_theme.add_command(label=_("亮色"), command=lambda: self.on_switch_theme("light"))
        m_theme.add_command(label=_("暗色"), command=lambda: self.on_switch_theme("dark"))
        m_view.add_cascade(label=_("主题"), menu=m_theme)
        m_lang = tk.Menu(m_view, tearoff=0)
        m_lang.add_command(label=_("中文"), command=lambda: self.on_switch_lang("zh"))
        m_lang.add_command(label="English", command=lambda: self.on_switch_lang("en"))
        m_view.add_cascade(label=_("语言"), menu=m_lang)
        menubar.add_cascade(label=_("视图"), menu=m_view)

        m_help = tk.Menu(menubar, tearoff=0)
        m_help.add_command(label=_("说明文档"),
                           command=lambda: self.notebook.select(self.tab_doc))
        m_help.add_command(label=_("关于"), command=self.on_about)
        menubar.add_cascade(label=_("帮助"), menu=m_help)

        self.config(menu=menubar)

    # ---------------- 顶部标题 ----------------
    def _build_header(self):
        header = tk.Frame(self, bg=COLOR_BG)
        header.pack(side="top", fill="x", padx=22, pady=(16, 6))

        left = tk.Frame(header, bg=COLOR_BG)
        left.pack(side="left")
        tk.Label(left, text=_(APP_NAME), bg=COLOR_BG, fg=COLOR_TEXT,
                 font=FONT_TITLE).pack(anchor="w")
        tk.Label(left, text=_("无线链路预算 · 传播与可用度估算工具"),
                 bg=COLOR_BG, fg=COLOR_MUTED, font=FONT_HINT).pack(anchor="w", pady=(2, 0))

        right = tk.Frame(header, bg=COLOR_BG)
        right.pack(side="right")
        tk.Label(right, text="V%s  |  ITU-R P.525 / P.526 / P.530 / P.838" % APP_VERSION,
                 bg=COLOR_BG, fg=COLOR_CYAN_DIM, font=mono_font(9)).pack(anchor="e")

        tk.Frame(self, bg=COLOR_LINE, height=1).pack(fill="x", padx=22, pady=(8, 0))

    # ---------------- 主体 ----------------
    def _build_body(self):
        notebook = ttk.Notebook(self)
        notebook.pack(side="top", fill="both", expand=True, padx=22, pady=(12, 6))
        self.notebook = notebook

        self.tab_calc = tk.Frame(notebook, bg=COLOR_BG)
        self.tab_propagation = tk.Frame(notebook, bg=COLOR_BG)
        self.tab_chart = tk.Frame(notebook, bg=COLOR_BG)
        self.tab_hist = tk.Frame(notebook, bg=COLOR_BG)
        self.tab_tool = tk.Frame(notebook, bg=COLOR_BG)
        self.tab_log = tk.Frame(notebook, bg=COLOR_BG)
        self.tab_doc = tk.Frame(notebook, bg=COLOR_BG)
        notebook.add(self.tab_calc, text=_("  计算面板  "))
        notebook.add(self.tab_propagation, text=_("  传播模型  "))
        notebook.add(self.tab_chart, text=_("  余量曲线  "))
        notebook.add(self.tab_hist, text=_("  历史归档  "))
        notebook.add(self.tab_tool, text=_("  工程辅助  "))
        notebook.add(self.tab_log, text=_("  运行日志  "))
        notebook.add(self.tab_doc, text=_("  说明文档  "))

        self._build_calc_tab(self.tab_calc)
        self._build_propagation_tab(self.tab_propagation)
        self._build_chart_tab(self.tab_chart)
        self._build_history_tab(self.tab_hist)
        self._build_tool_tab(self.tab_tool)
        self._build_log_tab(self.tab_log)
        self._build_doc_tab(self.tab_doc)

        notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

    def _on_tab_changed(self, event=None):
        """切到运行日志页刷新列表，切到曲线页重绘图像"""
        try:
            current = self.notebook.select()
            if current == str(self.tab_log):
                self._refresh_log_view()
            elif current == str(self.tab_chart):
                self._draw_chart()
        except tk.TclError:
            pass

    # ============ 计算面板 ============
    def _make_scroll_area(self, parent):
        """在 parent 内建一个可竖向滚动的区域，返回内部承载 frame。

        - canvas + 竖向滚动条；内部 frame 宽度随 canvas 自适应，高度按内容自然伸展；
        - 内容未超出可视高度时滚轮不生效，避免误滚；
        - 创建完子控件后请调用 _finalize_scroll(inner)，把滚轮事件绑定到全部子控件。
        """
        holder = tk.Frame(parent, bg=COLOR_PANEL)
        holder.grid(row=0, column=0, sticky="nsew")
        holder.rowconfigure(0, weight=1)
        holder.columnconfigure(0, weight=1)

        canvas = tk.Canvas(holder, bg=COLOR_PANEL, highlightthickness=0, bd=0)
        vsb = ttk.Scrollbar(holder, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        canvas.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")

        inner = tk.Frame(canvas, bg=COLOR_PANEL)
        win = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.columnconfigure(0, weight=1)

        def _sync_scrollregion(_event=None):
            canvas.configure(scrollregion=canvas.bbox("all"))

        def _fit_width(event):
            canvas.itemconfigure(win, width=event.width)

        inner.bind("<Configure>", _sync_scrollregion)
        canvas.bind("<Configure>", _fit_width)

        def _on_wheel(event):
            if inner.winfo_reqheight() <= canvas.winfo_height():
                return
            if getattr(event, "num", None) == 4:
                canvas.yview_scroll(-1, "units")
            elif getattr(event, "num", None) == 5:
                canvas.yview_scroll(1, "units")
            else:
                canvas.yview_scroll(int(-event.delta / 120), "units")

        canvas.bind("<MouseWheel>", _on_wheel)
        # 记录滚动上下文，供 _finalize_scroll 在子控件建好后统一绑定滚轮
        inner._wheel_handler = _on_wheel
        return inner

    def _finalize_scroll(self, inner):
        """子控件全部创建后调用：把滚轮事件递归绑定到内部所有控件。"""
        handler = getattr(inner, "_wheel_handler", None)
        if handler is not None:
            self._bind_wheel_recursive(inner, handler)

    def _bind_wheel_recursive(self, widget, handler):
        """把滚轮事件递归绑定到 widget 及其全部子控件，让滚动在任意子控件上都生效。"""
        try:
            widget.bind("<MouseWheel>", handler)
            widget.bind("<Button-4>", handler)
            widget.bind("<Button-5>", handler)
        except tk.TclError:
            return
        for child in widget.winfo_children():
            self._bind_wheel_recursive(child, handler)

    def _build_calc_tab(self, parent):
        parent.columnconfigure(0, weight=0, minsize=470)
        parent.columnconfigure(1, weight=1)
        parent.rowconfigure(0, weight=1)

        # 左：参数录入（上部可滚动，底部按钮固定不动，避免小窗口下按钮被挤出可视区）
        left = tk.Frame(parent, bg=COLOR_PANEL, highlightbackground=COLOR_LINE,
                        highlightthickness=1)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12), pady=6)
        left.columnconfigure(0, weight=1)
        left.rowconfigure(0, weight=1)
        form_root = self._make_scroll_area(left)

        tk.Label(form_root, text=_("参数录入"), bg=COLOR_PANEL, fg=COLOR_CYAN,
                 font=FONT_SECTION).grid(row=0, column=0, sticky="w", padx=18, pady=(10, 2))
        tk.Label(form_root, text=_("全部参数为必填，单位按标注填写；也可先套用下方常用预设"),
                 bg=COLOR_PANEL, fg=COLOR_MUTED, font=FONT_HINT).grid(
            row=1, column=0, sticky="w", padx=18, pady=(0, 6))

        # 常用场景预设：一键填七项参数，省去反复输入（自定义预设动态渲染）
        self.preset_bar = tk.Frame(form_root, bg=COLOR_PANEL)
        self.preset_bar.grid(row=2, column=0, sticky="ew", padx=18, pady=(0, 8))
        self._build_preset_bar_content(self.preset_bar)

        form = tk.Frame(form_root, bg=COLOR_PANEL)
        form.grid(row=3, column=0, sticky="ew", padx=18)
        form.columnconfigure(0, weight=1, uniform="field")
        form.columnconfigure(1, weight=1, uniform="field")

        for idx, spec in enumerate(PARAM_SPECS):
            key, label, unit = spec[0], spec[1], spec[2]
            row = tk.Frame(form, bg=COLOR_PANEL)
            row.grid(row=idx // 2, column=idx % 2, sticky="ew",
                     padx=(0, 7) if idx % 2 == 0 else (7, 0),
                     pady=(0, 7))
            row.columnconfigure(0, weight=1)

            head = tk.Frame(row, bg=COLOR_PANEL)
            head.grid(row=0, column=0, columnspan=2, sticky="ew")
            tk.Label(head, text=_(label), bg=COLOR_PANEL, fg=COLOR_TEXT,
                     font=FONT_LABEL).pack(side="left")
            if key == "dist":
                # 距离单位可切换：m / km / mi(英里) / ft(英尺)，统一换算后参与计算
                unit_box = ttk.Combobox(head, textvariable=self.dist_unit_var,
                                        values=[u for u, _f in DIST_UNITS], width=4,
                                        state="readonly", font=mono_font(9))
                unit_box.pack(side="right")
                unit_box.bind("<<ComboboxSelected>>",
                              lambda e: self._update_dist_hint())
            elif key == "freq":
                # 频率单位可切换 MHz / GHz，统一换算到 MHz 后参与计算
                unit_box = ttk.Combobox(head, textvariable=self.freq_unit_var,
                                        values=[u for u, _f in FREQ_UNITS], width=4,
                                        state="readonly", font=mono_font(9))
                unit_box.pack(side="right")
                unit_box.bind("<<ComboboxSelected>>",
                              lambda e: self._update_freq_hint())
            elif key == "pt":
                # 发射功率可切换 dBm / W / mW，W 类单位先换到 dBm 再计算
                unit_box = ttk.Combobox(head, textvariable=self.pt_unit_var,
                                        values=[u for u, _f in POWER_UNITS], width=4,
                                        state="readonly", font=mono_font(9))
                unit_box.pack(side="right")
                unit_box.bind("<<ComboboxSelected>>",
                              lambda e: self._update_power_hint())
            else:
                tk.Label(head, text=unit, bg=COLOR_PANEL, fg=COLOR_CYAN_DIM,
                         font=mono_font(9)).pack(side="right")

            entry = tk.Entry(row, bg=COLOR_FIELD, fg=COLOR_TEXT, insertbackground=COLOR_CYAN,
                             relief="flat", font=FONT_NUM, justify="right",
                             highlightthickness=1, highlightbackground=COLOR_LINE,
                             highlightcolor=COLOR_CYAN)
            entry.grid(row=1, column=0, sticky="ew", ipady=4, pady=(3, 0))
            entry.bind("<FocusIn>", lambda e, k=key: self._on_focus_in(k))
            entry.bind("<FocusOut>", lambda e, k=key: self._on_focus_out(k))
            entry.bind("<Return>", lambda e: self.on_calculate())

            err = tk.Label(row, text="", bg=COLOR_PANEL, fg=COLOR_RED,
                           font=ui_font(8), anchor="w", wraplength=px(180),
                           justify="left")
            err.grid(row=2, column=0, sticky="ew")

            self.entries[key] = entry
            self.error_labels[key] = err
            self._enable_undo(entry)

        # 环境修正（雨衰 / 大气吸收）+ 非对称双向链路
        env_box = tk.Frame(form_root, bg=COLOR_PANEL)
        env_box.grid(row=4, column=0, sticky="ew", padx=18, pady=(6, 0))
        for c, w in ((1, 1), (2, 1), (4, 1)):
            env_box.columnconfigure(c, weight=w)
        # 标题行单独成一层：避免长标题/复选框把下面各列的列宽挤压到截断
        env_head = tk.Frame(env_box, bg=COLOR_PANEL)
        env_head.grid(row=0, column=0, columnspan=6, sticky="ew")
        env_head.columnconfigure(1, weight=1)
        tk.Label(env_head, text=_("环境修正（雨衰/大气）"), bg=COLOR_PANEL, fg=COLOR_CYAN,
                 font=ui_font(10, "bold")).grid(row=0, column=0, sticky="w")
        self.env_loss_label = tk.Label(env_head, text=_("未启用"), bg=COLOR_PANEL,
                                       fg=COLOR_MUTED, font=mono_font(10, "bold"))
        self.env_loss_label.grid(row=0, column=1, sticky="e", padx=(8, 10))
        tk.Checkbutton(env_head, text=_("启用"), variable=self.var_env_enable, bg=COLOR_PANEL,
                       fg=COLOR_TEXT, selectcolor=COLOR_FIELD, activebackground=COLOR_PANEL,
                       font=FONT_BODY).grid(row=0, column=2, sticky="e")
        tk.Label(env_box, text=_("雨区/降雨率"), bg=COLOR_PANEL, fg=COLOR_MUTED,
                 font=FONT_HINT).grid(row=1, column=0, sticky="w", pady=(4, 0))
        # 雨区下拉：英文模式显示英文区名，内部仍按中文区名查默认降雨率
        self.var_rain_zone.set(_(rain_zone_key(self.var_rain_zone.get())))
        zone_box = ttk.Combobox(env_box, textvariable=self.var_rain_zone,
                                values=[_(n) for n, _r in RAIN_ZONES], width=10,
                                state="readonly", font=mono_font(9))
        zone_box.grid(row=1, column=1, sticky="ew", padx=4, pady=(4, 0))
        zone_box.bind("<<ComboboxSelected>>", self._on_rain_zone)
        tk.Entry(env_box, textvariable=self.var_rain_rate, bg=COLOR_FIELD, fg=COLOR_TEXT,
                 insertbackground=COLOR_CYAN, relief="flat", font=FONT_NUM, width=6,
                 highlightthickness=1, highlightbackground=COLOR_LINE,
                 highlightcolor=COLOR_CYAN).grid(row=1, column=2, sticky="ew", pady=(4, 0))
        tk.Label(env_box, text="mm/h", bg=COLOR_PANEL, fg=COLOR_CYAN_DIM,
                 font=mono_font(9)).grid(row=1, column=3, sticky="w", padx=(2, 6))
        tk.Label(env_box, text=_("气温 ℃"), bg=COLOR_PANEL, fg=COLOR_MUTED,
                 font=FONT_HINT).grid(row=1, column=4, sticky="w", padx=(0, 2))
        tk.Entry(env_box, textvariable=self.var_temp, bg=COLOR_FIELD, fg=COLOR_TEXT,
                 insertbackground=COLOR_CYAN, relief="flat", font=FONT_NUM, width=5,
                 highlightthickness=1, highlightbackground=COLOR_LINE,
                 highlightcolor=COLOR_CYAN).grid(row=1, column=5, sticky="ew")
        # 第二行：极化、水汽单独成行，避免在下拉框被挤压截断
        tk.Label(env_box, text=_("极化"), bg=COLOR_PANEL, fg=COLOR_MUTED,
                 font=FONT_HINT).grid(row=2, column=0, sticky="w", pady=(4, 0))
        ttk.Combobox(env_box, textvariable=self.var_pol,
                     values=["horizontal", "circular", "vertical"], width=12,
                     state="readonly", font=mono_font(9)).grid(
            row=2, column=1, columnspan=2, sticky="ew", padx=4, pady=(4, 0))
        tk.Label(env_box, text=_("水汽"), bg=COLOR_PANEL, fg=COLOR_MUTED,
                 font=FONT_HINT).grid(row=2, column=3, sticky="w", pady=(4, 0))
        tk.Entry(env_box, textvariable=self.var_wvd, bg=COLOR_FIELD, fg=COLOR_TEXT,
                 insertbackground=COLOR_CYAN, relief="flat", font=FONT_NUM, width=5,
                 highlightthickness=1, highlightbackground=COLOR_LINE,
                 highlightcolor=COLOR_CYAN).grid(row=2, column=4, sticky="ew", padx=4, pady=(4, 0))
        tk.Label(env_box, text="g/m³", bg=COLOR_PANEL, fg=COLOR_CYAN_DIM,
                 font=mono_font(9)).grid(row=2, column=5, sticky="w", pady=(4, 0))

        tk.Checkbutton(env_box, text=_("非对称双向链路（B→A 另填：B站发射功率 / A站灵敏度）"),
                       variable=self.var_bidir, bg=COLOR_PANEL, fg=COLOR_TEXT,
                       selectcolor=COLOR_FIELD, activebackground=COLOR_PANEL,
                       font=FONT_BODY, wraplength=px(430), justify="left").grid(
            row=3, column=0, columnspan=6, sticky="w", pady=(6, 0))
        bd_row = tk.Frame(env_box, bg=COLOR_PANEL)
        bd_row.grid(row=4, column=0, columnspan=6, sticky="ew", pady=(2, 0))
        tk.Label(bd_row, text=_("B 站发射功率"), bg=COLOR_PANEL, fg=COLOR_MUTED,
                 font=FONT_HINT).pack(side="left")
        tk.Entry(bd_row, textvariable=self.var_pt_b, bg=COLOR_FIELD, fg=COLOR_TEXT,
                 insertbackground=COLOR_CYAN, relief="flat", font=FONT_NUM, width=8,
                 highlightthickness=1, highlightbackground=COLOR_LINE,
                 highlightcolor=COLOR_CYAN).pack(side="left", padx=(4, 12))
        tk.Label(bd_row, text=_("dBm  ·  A 站接收灵敏度"), bg=COLOR_PANEL, fg=COLOR_MUTED,
                 font=FONT_HINT).pack(side="left")
        tk.Entry(bd_row, textvariable=self.var_sens_a, bg=COLOR_FIELD, fg=COLOR_TEXT,
                 insertbackground=COLOR_CYAN, relief="flat", font=FONT_NUM, width=8,
                 highlightthickness=1, highlightbackground=COLOR_LINE,
                 highlightcolor=COLOR_CYAN).pack(side="left", padx=(4, 0))
        tk.Label(bd_row, text="dBm", bg=COLOR_PANEL, fg=COLOR_CYAN_DIM,
                 font=mono_font(9)).pack(side="left", padx=(2, 0))
        tk.Label(env_box, text=_("改动本区（环境修正 / 双向链路）后，结果会自动刷新，无需再点计算"),
                 bg=COLOR_PANEL, fg=COLOR_CYAN_DIM, font=FONT_HINT, anchor="w",
                 wraplength=px(430), justify="left").grid(
            row=5, column=0, columnspan=6, sticky="w", pady=(4, 0))

        # 场景名称
        name_row = tk.Frame(form_root, bg=COLOR_PANEL)
        name_row.grid(row=5, column=0, sticky="ew", padx=18, pady=(4, 0))
        name_row.columnconfigure(0, weight=1)
        tk.Label(name_row, text=_("场景名称（可选，用于归档标识）"), bg=COLOR_PANEL,
                 fg=COLOR_MUTED, font=FONT_HINT).grid(row=0, column=0, sticky="w")
        self.name_entry = tk.Entry(name_row, bg=COLOR_FIELD, fg=COLOR_TEXT,
                                   insertbackground=COLOR_CYAN, relief="flat",
                                   font=FONT_NUM, highlightthickness=1,
                                   highlightbackground=COLOR_LINE, highlightcolor=COLOR_CYAN)
        self.name_entry.grid(row=1, column=0, sticky="ew", ipady=4, pady=(2, 0))
        self._enable_undo(self.name_entry)

        # 底部留白，滚动到底时最后一行不贴边
        tk.Frame(form_root, bg=COLOR_PANEL, height=8).grid(row=6, column=0, sticky="ew")

        # 按钮：固定在左面板底部，不随参数区滚动，小窗口下也始终可见
        tk.Frame(left, bg=COLOR_LINE, height=1).grid(row=1, column=0, sticky="ew")
        btns = tk.Frame(left, bg=COLOR_PANEL)
        btns.grid(row=2, column=0, sticky="ew", padx=18, pady=(8, 6))
        tk.Label(left, text=_("提示：任一输入框内按 Enter 即可计算；Ctrl+S 保存 / Ctrl+R 重置"),
                 bg=COLOR_PANEL, fg=COLOR_MUTED, font=FONT_HINT, anchor="w").grid(
            row=3, column=0, sticky="ew", padx=18, pady=(0, 12))

        self.calc_btn = tk.Button(btns, text=_("计 算"), command=self.on_calculate,
                                  bg=COLOR_CYAN, fg=COLOR_WHITE, relief="flat",
                                  font=ui_font(10, "bold"),
                                  activebackground=COLOR_CYAN_DIM, activeforeground=COLOR_WHITE,
                                  cursor="hand2", padx=22, pady=8)
        self.calc_btn.pack(side="left")

        self.reset_btn = tk.Button(btns, text=_("重 置"), command=self.on_reset,
                                   bg=COLOR_FIELD, fg=COLOR_TEXT, relief="flat",
                                   font=FONT_BODY, activebackground=COLOR_LINE,
                                   activeforeground=COLOR_TEXT, cursor="hand2",
                                   padx=22, pady=8)
        self.reset_btn.pack(side="left", padx=(10, 0))

        self.preset_save_btn = tk.Button(btns, text=_("存为预设"), command=self.on_save_preset,
                                         bg=COLOR_FIELD, fg=COLOR_TEXT, relief="flat",
                                         font=FONT_BODY, activebackground=COLOR_LINE,
                                         activeforeground=COLOR_TEXT, cursor="hand2",
                                         padx=14, pady=8)
        self.preset_save_btn.pack(side="left", padx=(10, 0))

        self.save_btn = tk.Button(btns, text=_("保存记录"), command=self.on_save,
                                  bg=COLOR_FIELD, fg=COLOR_TEXT, relief="flat",
                                  font=FONT_BODY, activebackground=COLOR_LINE,
                                  activeforeground=COLOR_TEXT, cursor="hand2",
                                  padx=18, pady=8, state="disabled")
        self.save_btn.pack(side="right")

        self.copy_btn = tk.Button(btns, text=_("复制结果"), command=self.on_copy_result,
                                  bg=COLOR_FIELD, fg=COLOR_TEXT, relief="flat",
                                  font=FONT_BODY, activebackground=COLOR_LINE,
                                  activeforeground=COLOR_TEXT, cursor="hand2",
                                  padx=14, pady=8, state="disabled")
        self.copy_btn.pack(side="right", padx=(0, 8))

        self._finalize_scroll(form_root)

        # 右：结果面板
        right = tk.Frame(parent, bg=COLOR_PANEL, highlightbackground=COLOR_LINE,
                         highlightthickness=1)
        right.grid(row=0, column=1, sticky="nsew", pady=6)
        right.columnconfigure(0, weight=1)
        right.rowconfigure(0, weight=1)
        right = self._make_scroll_area(right)
        right.columnconfigure(0, weight=1)
        right.rowconfigure(4, weight=1)

        tk.Label(right, text=_("预算结果"), bg=COLOR_PANEL, fg=COLOR_CYAN,
                 font=FONT_SECTION).grid(row=0, column=0, sticky="w", padx=18, pady=(10, 6))

        verdict_box = tk.Frame(right, bg=COLOR_PANEL)
        verdict_box.grid(row=1, column=0, sticky="ew", padx=18)
        verdict_box.columnconfigure(0, weight=1)
        self.verdict_label = tk.Label(verdict_box, text=_("待计算"), bg=COLOR_PANEL,
                                      fg=COLOR_MUTED, font=ui_font(13, "bold"),
                                      wraplength=px(250), justify="left")
        self.verdict_label.grid(row=0, column=0, columnspan=2, sticky="w")
        self.margin_label = tk.Label(verdict_box, text="", bg=COLOR_PANEL,
                                     fg=COLOR_MUTED, font=mono_font(12))
        self.margin_label.grid(row=1, column=0, sticky="w")
        # 判定、余量、波长与双向余量分行，避免英文长文案互相挤压
        self.wavelength_label = tk.Label(verdict_box, text="", bg=COLOR_PANEL,
                                         fg=COLOR_MUTED, font=mono_font(10))
        self.wavelength_label.grid(row=1, column=1, sticky="e")
        self.bidir_label = tk.Label(verdict_box, text="", bg=COLOR_PANEL,
                                    fg=COLOR_MUTED, font=mono_font(10))
        self.bidir_label.grid(row=2, column=0, columnspan=2, sticky="w")

        tk.Frame(right, bg=COLOR_LINE, height=1).grid(row=2, column=0, sticky="ew",
                                                     padx=18, pady=(10, 6))

        # 指标卡
        cards = tk.Frame(right, bg=COLOR_PANEL)
        cards.grid(row=3, column=0, sticky="ew", padx=18)
        cards.columnconfigure(0, weight=1)
        cards.columnconfigure(1, weight=1)

        self.card_values = {}
        card_defs = [
            ("fspl", _("自由空间损耗"), "dB", 0),
            ("eirp", "EIRP", "dBm", 1),
            ("pr", _("接收功率"), "dBm", 2),
            ("margin", _("链路余量"), "dB", 3),
        ]
        for key, title, unit, pos in card_defs:
            card = tk.Frame(cards, bg=COLOR_FIELD, highlightbackground=COLOR_LINE,
                            highlightthickness=1)
            card.grid(row=pos // 2, column=pos % 2, sticky="nsew",
                      padx=(0, 8) if pos % 2 == 0 else (8, 0),
                      pady=(0, 8))
            head = tk.Frame(card, bg=COLOR_FIELD)
            head.pack(anchor="w", fill="x", padx=14, pady=(6, 0))
            tk.Label(head, text=title, bg=COLOR_FIELD, fg=COLOR_MUTED,
                     font=FONT_HINT).pack(side="left")
            tk.Label(head, text=unit, bg=COLOR_FIELD, fg=COLOR_CYAN_DIM,
                     font=mono_font(9)).pack(side="right")
            value_label = tk.Label(card, text="—", bg=COLOR_FIELD, fg=COLOR_TEXT,
                                   font=mono_font(18, "bold"))
            value_label.pack(anchor="w", padx=14, pady=(1, 6))
            self.card_values[key] = value_label

        # 收支明细：两列网格，数值右对齐，避免字符宽度参差
        detail_wrap = tk.Frame(right, bg=COLOR_PANEL)
        detail_wrap.grid(row=4, column=0, sticky="nsew", padx=18, pady=(0, 2))
        detail_wrap.columnconfigure(0, weight=1)
        detail_wrap.rowconfigure(1, weight=1)

        tk.Label(detail_wrap, text=_("收支明细"), bg=COLOR_PANEL, fg=COLOR_MUTED,
                 font=FONT_HINT).grid(row=0, column=0, sticky="w", pady=(0, 2))

        ledger = tk.Frame(detail_wrap, bg=COLOR_PANEL)
        ledger.grid(row=1, column=0, sticky="new")
        ledger.columnconfigure(0, weight=1)

        self.detail_labels = {}
        self.detail_sign = {}
        row_idx = 0

        def add_section(title, r):
            tk.Label(ledger, text=title, bg=COLOR_PANEL, fg=COLOR_CYAN,
                     font=ui_font(9, "bold")).grid(
                row=r, column=0, columnspan=2, sticky="w", pady=(4, 0))
            return r + 1

        def add_sep(r):
            tk.Frame(ledger, bg=COLOR_LINE, height=1).grid(
                row=r, column=0, columnspan=2, sticky="ew", padx=(14, 0), pady=(2, 2))
            return r + 1

        def add_row(key, text, sign, r):
            tk.Label(ledger, text=text, bg=COLOR_PANEL, fg=COLOR_TEXT,
                     font=ui_font(9)).grid(
                row=r, column=0, sticky="w", padx=(14, 10))
            value_label = tk.Label(ledger, text="—", bg=COLOR_PANEL, fg=COLOR_TEXT,
                                   font=mono_font(10), width=12, anchor="e")
            value_label.grid(row=r, column=1, sticky="e", padx=(0, 4))
            self.detail_labels[key] = value_label
            self.detail_sign[key] = sign
            return r + 1

        row_idx = add_section(_("发射端"), row_idx)
        row_idx = add_row("pt", _("发射功率"), "+", row_idx)
        row_idx = add_row("gt", _("发射天线增益"), "+", row_idx)
        row_idx = add_row("loss", _("馈线及附加损耗"), "-", row_idx)
        row_idx = add_sep(row_idx)
        row_idx = add_row("eirp", "EIRP", "+", row_idx)

        row_idx = add_section(_("空间传播"), row_idx)
        row_idx = add_row("fspl", _("自由空间损耗"), "-", row_idx)
        row_idx = add_row("extra", _("传播等效附加损耗"), "-", row_idx)

        row_idx = add_section(_("接收端"), row_idx)
        row_idx = add_row("gr", _("接收天线增益"), "+", row_idx)
        row_idx = add_row("pr", _("接收功率"), "+", row_idx)
        row_idx = add_sep(row_idx)
        row_idx = add_row("sens", _("接收灵敏度"), "", row_idx)
        row_idx = add_row("margin", _("A→B 链路余量"), "+", row_idx)
        row_idx = add_row("margin_ba", _("B→A 链路余量"), "+", row_idx)

        tk.Label(ledger, text=_("判定"), bg=COLOR_PANEL, fg=COLOR_MUTED,
                 font=ui_font(9)).grid(row=row_idx, column=0,
                                                     sticky="w", padx=(14, 10), pady=(4, 0))
        self.ledger_verdict = tk.Label(ledger, text="—", bg=COLOR_PANEL, fg=COLOR_MUTED,
                                       font=ui_font(9, "bold"), anchor="e")
        self.ledger_verdict.grid(row=row_idx, column=1, sticky="e", padx=(0, 4), pady=(4, 0))

        # 保存区
        save_bar = tk.Frame(right, bg=COLOR_PANEL)
        save_bar.grid(row=5, column=0, sticky="ew", padx=18, pady=(6, 10))
        self.save_hint = tk.Label(save_bar, text=_("计算后可保存至历史归档"), bg=COLOR_PANEL,
                                  fg=COLOR_MUTED, font=FONT_HINT)
        self.save_hint.pack(side="left")
        self._finalize_scroll(right)

    # ============ 高级传播模型 ============
    def _build_propagation_tab(self, parent):
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(0, weight=1)
        root = self._make_scroll_area(parent)
        root.columnconfigure(0, weight=1, uniform="propagation")
        root.columnconfigure(1, weight=1, uniform="propagation")

        head = tk.Frame(root, bg=COLOR_PANEL)
        head.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(6, 4))
        head.columnconfigure(0, weight=1)
        tk.Label(head, text=_("传播模型与降雨可用度"), bg=COLOR_PANEL, fg=COLOR_CYAN,
                 font=FONT_SECTION).grid(row=0, column=0, sticky="w", padx=16)
        tk.Checkbutton(head, text=_("启用高级传播"), variable=self.var_advanced_enable,
                       bg=COLOR_PANEL, fg=COLOR_TEXT, selectcolor=COLOR_FIELD,
                       activebackground=COLOR_PANEL, font=FONT_BODY).grid(
            row=0, column=1, sticky="e", padx=16)
        tk.Label(head, text=_("降雨时间百分比随环境修正启用；高级传播开关控制绕射、地面反射、多径裕量与方向图。"),
                 bg=COLOR_PANEL, fg=COLOR_MUTED, font=FONT_HINT, wraplength=px(900),
                 justify="left").grid(row=1, column=0, columnspan=2, sticky="w", padx=16, pady=(3, 0))

        body = self._tool_card(root, 1, 0, "雨衰时间百分比 / 可用度",
                               "由雨区 R0.1 和纬度按 P.530 换算；可用度 = 100% − 时间百分比，仅指降雨。")
        tk.Checkbutton(body, text=_("随环境修正启用"), variable=self.var_env_enable,
                       bg=COLOR_PANEL, fg=COLOR_TEXT, selectcolor=COLOR_FIELD,
                       activebackground=COLOR_PANEL, font=FONT_BODY).grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 3))
        self._tool_row(body, 1, "时间百分比 p", self.var_time_percentage, "%")
        self._tool_row(body, 2, "站点纬度", self.var_latitude, "°")
        self.rain_availability_label = tk.Label(body, text="—", bg=COLOR_PANEL,
                                                fg=COLOR_GREEN, font=mono_font(10),
                                                anchor="w", justify="left", wraplength=px(420))
        self.rain_availability_label.grid(row=3, column=0, columnspan=3, sticky="w", pady=(5, 8))
        self._update_availability_label()

        body = self._tool_card(root, 1, 1, "ITU-R P.526 单刃峰绕射",
                               "障碍顶与两端挂高须使用同一地面基准；位置为距 A 端的路径百分比。")
        tk.Checkbutton(body, text=_("启用单刃峰绕射"), variable=self.var_diffraction,
                       bg=COLOR_PANEL, fg=COLOR_TEXT, selectcolor=COLOR_FIELD,
                       activebackground=COLOR_PANEL, font=FONT_BODY).grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 3))
        self._tool_row(body, 1, "A 站挂高", self.var_path_ha, "m")
        self._tool_row(body, 2, "B 站挂高", self.var_path_hb, "m")
        self._tool_row(body, 3, "障碍高度", self.var_path_obstacle, "m")
        self._tool_row(body, 4, "障碍位置", self.var_path_pos, "%")
        tk.Label(body, text=_("采用 4/3 等效地球半径；ν=0 时绕射损耗约 6 dB。"),
                 bg=COLOR_PANEL, fg=COLOR_MUTED, font=FONT_HINT,
                 wraplength=px(420), justify="left").grid(
            row=5, column=0, columnspan=3, sticky="w", pady=(5, 8))

        body = self._tool_card(root, 2, 0, "两径地面反射 / 多径",
                               "直射波与一次地面反射波按场强相干叠加；挂高共用单刃峰卡片中的 A/B 站挂高。")
        tk.Checkbutton(body, text=_("启用两径地面反射"), variable=self.var_ground,
                       bg=COLOR_PANEL, fg=COLOR_TEXT, selectcolor=COLOR_FIELD,
                       activebackground=COLOR_PANEL, font=FONT_BODY).grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 3))
        self._tool_row(body, 1, "地面反射系数 Γ", self.var_reflection, "")
        self._tool_row(body, 2, "其他多径衰落裕量", self.var_fade_margin, "dB")
        tk.Label(body, text=_("Γ 范围 −1~1；0 表示无反射，−1 表示理想反相全反射。多径裕量不依赖反射开关。"),
                 bg=COLOR_PANEL, fg=COLOR_MUTED, font=FONT_HINT,
                 wraplength=px(420), justify="left").grid(
            row=3, column=0, columnspan=3, sticky="w", pady=(5, 8))

        body = self._tool_card(root, 2, 1, "实际天线方向图",
                               "导入 CSV：离轴角(°), 相对增益(dB)。按峰值归一化并线性插值，主增益仍在计算面板填写。")
        self._tool_row(body, 0, "发射离轴角", self.var_tx_angle, "°")
        self._tool_row(body, 1, "接收离轴角", self.var_rx_angle, "°")
        pattern_buttons = tk.Frame(body, bg=COLOR_PANEL)
        pattern_buttons.grid(row=2, column=0, columnspan=3, sticky="w", pady=(5, 2))
        self._tool_button(pattern_buttons, _("导入发射方向图"),
                          lambda: self.on_load_pattern("tx")).pack(side="left")
        self._tool_button(pattern_buttons, _("导入接收方向图"),
                          lambda: self.on_load_pattern("rx")).pack(side="left", padx=(6, 0))
        self._tool_button(pattern_buttons, _("清空方向图"),
                          self.on_clear_patterns).pack(side="left", padx=(6, 0))
        self.pattern_status_labels["tx"] = tk.Label(
            body, text=self._pattern_status_text("tx"), bg=COLOR_PANEL, fg=COLOR_MUTED,
            font=FONT_HINT, anchor="w", wraplength=px(420), justify="left")
        self.pattern_status_labels["tx"].grid(row=3, column=0, columnspan=3, sticky="w")
        self.pattern_status_labels["rx"] = tk.Label(
            body, text=self._pattern_status_text("rx"), bg=COLOR_PANEL, fg=COLOR_MUTED,
            font=FONT_HINT, anchor="w", wraplength=px(420), justify="left")
        self.pattern_status_labels["rx"].grid(row=4, column=0, columnspan=3, sticky="w", pady=(0, 8))

        bottom = tk.Frame(root, bg=COLOR_PANEL)
        bottom.grid(row=3, column=0, columnspan=2, sticky="ew", padx=5, pady=(4, 12))
        self._tool_button(bottom, _("应用并重新计算"), self.on_apply_propagation,
                          primary=True).pack(side="left")
        tk.Label(bottom, text=_("参数修改后自动刷新；曲线会随距离重新计算各传播分量，不使用固定附加损耗。"),
                 bg=COLOR_PANEL, fg=COLOR_MUTED, font=FONT_HINT).pack(side="left", padx=(10, 0))
        self._finalize_scroll(root)

    def _pattern_status_text(self, which):
        pattern = self._tx_pattern if which == "tx" else self._rx_pattern
        name = self._tx_pattern_name if which == "tx" else self._rx_pattern_name
        label = _("发射") if which == "tx" else _("接收")
        if not pattern:
            return _("%s方向图：未导入（离轴修正 0 dB）") % label
        return _("%s方向图：%s（%d 点）") % (label, name or _("已导入"), len(pattern))

    def _refresh_pattern_labels(self):
        for which, label in self.pattern_status_labels.items():
            if label.winfo_exists():
                label.configure(text=self._pattern_status_text(which))

    def on_load_pattern(self, which):
        path = filedialog.askopenfilename(
            title=_("导入天线方向图"),
            filetypes=[(_("CSV / 文本文件"), "*.csv *.txt"), (_("全部文件"), "*.*")])
        if not path:
            return
        try:
            pattern = load_antenna_pattern(path)
        except (OSError, ValueError) as exc:
            messagebox.showerror(_("导入失败"), str(exc), parent=self)
            return
        if which == "tx":
            self._tx_pattern, self._tx_pattern_name = pattern, os.path.basename(path)
        else:
            self._rx_pattern, self._rx_pattern_name = pattern, os.path.basename(path)
        self._refresh_pattern_labels()
        self._schedule_auto_refresh()
        self._status(_("已导入%s方向图，共 %d 点")
                     % (_("发射") if which == "tx" else _("接收"), len(pattern)), COLOR_GREEN)

    def on_clear_patterns(self):
        self._tx_pattern, self._rx_pattern = [], []
        self._tx_pattern_name = self._rx_pattern_name = ""
        self._refresh_pattern_labels()
        self._schedule_auto_refresh()
        self._status(_("已清空天线方向图"), COLOR_MUTED)

    def on_apply_propagation(self):
        self.on_calculate()
        if self._last_result:
            self.notebook.select(self.tab_calc)

    def _update_availability_label(self):
        if not hasattr(self, "rain_availability_label"):
            return
        percentage = self._safe_float(self.var_time_percentage.get(), None)
        if percentage is None or not 0.001 <= percentage <= 1.0:
            self.rain_availability_label.configure(text=_("p 范围：0.001%~1%"), fg=COLOR_ORANGE)
            return
        self.rain_availability_label.configure(
            text=_("降雨可用度：%.3f%%　·　超出时间：%.3f%%")
                 % (100.0 - percentage, percentage), fg=COLOR_GREEN)

    # ============ 余量曲线 ============
    def _build_chart_tab(self, parent):
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(2, weight=1)

        bar = tk.Frame(parent, bg=COLOR_BG)
        bar.grid(row=0, column=0, sticky="ew", pady=(6, 8))
        tk.Label(bar, text=_("余量－距离曲线"), bg=COLOR_BG, fg=COLOR_CYAN,
                 font=FONT_SECTION).pack(side="left")
        tk.Label(bar, text=_("横轴为传输距离（对数刻度），纵轴为链路余量；最多可同图对比 4 条方案"),
                 bg=COLOR_BG, fg=COLOR_MUTED, font=FONT_HINT).pack(side="left", padx=(12, 0))

        tk.Button(bar, text=_("导出 PNG") if sys.platform == "win32" else _("导出曲线图"),
                                   command=self.on_export_png, bg=COLOR_FIELD,
                  fg=COLOR_TEXT, relief="flat", font=FONT_BODY, activebackground=COLOR_LINE,
                  activeforeground=COLOR_TEXT, cursor="hand2", padx=14, pady=6).pack(side="right")
        tk.Button(bar, text=_("清空对比"), command=self.on_clear_compare, bg=COLOR_FIELD,
                  fg=COLOR_ORANGE, relief="flat", font=FONT_BODY, activebackground=COLOR_LINE,
                  activeforeground=COLOR_ORANGE, cursor="hand2", padx=14, pady=6).pack(
            side="right", padx=(0, 8))
        tk.Button(bar, text=_("加入对比"), command=self.on_add_compare, bg=COLOR_FIELD,
                  fg=COLOR_CYAN_DIM, relief="flat", font=FONT_BODY,
                  activebackground=COLOR_LINE, activeforeground=COLOR_CYAN_DIM,
                  cursor="hand2", padx=14, pady=6).pack(side="right", padx=(0, 8))

        # 敏感性微调：拖动滑块实时改变当前方案的发射功率 / 发射增益，曲线即时重绘
        sens = tk.Frame(parent, bg=COLOR_BG)
        sens.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        tk.Label(sens, text=_("敏感性微调（当前方案）"), bg=COLOR_BG, fg=COLOR_CYAN_DIM,
                 font=ui_font(9, "bold")).pack(side="left", padx=(2, 10))
        tk.Label(sens, text=_("发射功率 Δ"), bg=COLOR_BG, fg=COLOR_MUTED,
                 font=FONT_HINT).pack(side="left")
        tk.Scale(sens, from_=-20, to=30, resolution=0.5, orient="horizontal",
                 variable=self.var_sens_pt, command=self._on_sens_change,
                 length=180, bg=COLOR_BG, fg=COLOR_TEXT, highlightthickness=0,
                 troughcolor=COLOR_FIELD, activebackground=COLOR_CYAN,
                 font=mono_font(8), showvalue=False).pack(side="left", padx=(4, 4))
        self.lbl_sens_pt = tk.Label(sens, text="+0.0 dB", bg=COLOR_BG, fg=COLOR_CYAN,
                                    font=mono_font(9), width=8, anchor="w")
        self.lbl_sens_pt.pack(side="left", padx=(0, 14))
        tk.Label(sens, text=_("发射增益 Δ"), bg=COLOR_BG, fg=COLOR_MUTED,
                 font=FONT_HINT).pack(side="left")
        tk.Scale(sens, from_=-20, to=30, resolution=0.5, orient="horizontal",
                 variable=self.var_sens_gt, command=self._on_sens_change,
                 length=180, bg=COLOR_BG, fg=COLOR_TEXT, highlightthickness=0,
                 troughcolor=COLOR_FIELD, activebackground=COLOR_CYAN,
                 font=mono_font(8), showvalue=False).pack(side="left", padx=(4, 4))
        self.lbl_sens_gt = tk.Label(sens, text="+0.0 dB", bg=COLOR_BG, fg=COLOR_CYAN,
                                    font=mono_font(9), width=8, anchor="w")
        self.lbl_sens_gt.pack(side="left", padx=(0, 8))
        tk.Button(sens, text=_("归零"), command=self._on_sens_reset, bg=COLOR_FIELD,
                  fg=COLOR_TEXT, relief="flat", font=FONT_BODY, activebackground=COLOR_LINE,
                  activeforeground=COLOR_TEXT, cursor="hand2", padx=8, pady=2).pack(side="left")

        wrap = tk.Frame(parent, bg=COLOR_PANEL, highlightbackground=COLOR_LINE,
                        highlightthickness=1)
        wrap.grid(row=2, column=0, sticky="nsew")
        wrap.columnconfigure(0, weight=1)
        wrap.rowconfigure(0, weight=1)

        self.chart_canvas = tk.Canvas(wrap, bg=COLOR_PANEL, highlightthickness=0)
        self.chart_canvas.grid(row=0, column=0, sticky="nsew")
        self.chart_canvas.bind("<Configure>", lambda e: self._draw_chart())

        self.chart_info = tk.Label(parent, text=_("计算完成后，这里显示当前点、0 dB 门限与理论最大距离"),
                                   bg=COLOR_BG, fg=COLOR_MUTED, font=FONT_HINT, anchor="w",
                                   wraplength=px(940), justify="left")
        self.chart_info.grid(row=3, column=0, sticky="ew", pady=(6, 2))

    def _current_chart_values(self):
        """当前方案绘图参数：保留完整传播配置，并应用敏感性滑块偏移。"""
        if not self._last_result:
            return None
        v = dict(self._last_result["values"])
        v["path_config"] = self._last_result.get("path_config")
        try:
            v["pt"] = float(v.get("pt", 0.0)) + self.var_sens_pt.get()
            v["gt"] = float(v.get("gt", 0.0)) + self.var_sens_gt.get()
        except (TypeError, ValueError, tk.TclError):
            pass
        return v

    def _bidir_chart_values(self, current):
        """双向链路开启时，反方向（B→A）的等效参数：换用 B 站发功率与 A 站灵敏度，
        收发增益互换；环境损耗与滑块偏移沿用当前方向。"""
        if not self.var_bidir.get():
            return None
        pt_b = self._safe_float(self.var_pt_b.get(), None)
        sens_a = self._safe_float(self.var_sens_a.get(), None)
        if pt_b is None or sens_a is None:
            return None
        v = dict(current)
        v["pt"] = pt_b + self.var_sens_pt.get()
        v["gt"], v["gr"] = current["gr"], current["gt"]
        v["sens"] = sens_a
        v["path_config"] = reverse_path_config(current.get("path_config"))
        return v

    def _chart_series(self):
        """返回参与绘制的曲线列表：当前方案在前（含滑块/环境修正），其后是对比方案"""
        series = []
        cv = self._current_chart_values()
        if cv is not None:
            name = self.name_entry.get().strip() or _("当前方案")
            series.append((name, cv, COLOR_CYAN, True))
            ba = self._bidir_chart_values(cv)
            if ba is not None:
                series.append((_("B→A 方向"), ba, COLOR_ORANGE, False))
        for item in self._compare:
            series.append((item["name"], item["values"], item["color"], False))
        return series

    def _chart_geometry(self, series):
        """按全部曲线的距离与 0 dB 交点确定横轴范围（对数刻度）"""
        w = self.chart_canvas.winfo_width()
        h = self.chart_canvas.winfo_height()
        dists = [item[1]["dist"] for item in series]
        x_min = max(min(dists) / 20.0, 0.005)
        x_max = max(dists) * 20.0
        dmax_list = [max_distance_km(v["freq"], v["pt"], v["gt"], v["gr"], v["loss"], v["sens"],
                                      path_config=v.get("path_config"))
                     for _n, v, _c, _cur in series]
        real = [d for d in dmax_list if d]
        if real:
            far = max(real)
            if x_max < far <= max(dists) * 2000:
                x_max = far * 1.25
        return w, h, x_min, x_max

    def _draw_chart(self):
        canvas = getattr(self, "chart_canvas", None)
        if canvas is None:
            return
        canvas.delete("all")
        w = canvas.winfo_width()
        h = canvas.winfo_height()
        if w < 200 or h < 120:
            return

        series = self._chart_series()
        if not series:
            canvas.create_text(w / 2, h / 2,
                               text=_("先在“计算面板”完成一次计算，这里会自动绘出余量曲线"),
                               fill=COLOR_MUTED, font=FONT_HINT)
            self._update_chart_info()
            return

        w, h, x_min, x_max = self._chart_geometry(series)
        pad_l, pad_r, pad_t, pad_b = 66, 24, 20, 38
        x0, x1 = pad_l, w - pad_r
        y0, y1 = pad_t, h - pad_b

        log_min = math.log10(x_min)
        log_span = math.log10(x_max) - log_min
        samples = 220
        sample_distances = [10 ** (log_min + log_span * i / samples)
                            for i in range(samples + 1)]
        plot_series = []
        for name, v, color, is_current in series:
            margin_values = [margin_at_distance(
                v["freq"], dist, v["pt"], v["gt"], v["gr"], v["loss"], v["sens"],
                path_config=v.get("path_config")) for dist in sample_distances]
            plot_series.append((name, v, color, is_current, margin_values))

        # 两径模型会振荡，纵轴必须按所有采样点而非仅两端确定，避免深衰落被裁出画布
        highest = max(max(item[4]) for item in plot_series)
        lowest = min(min(item[4]) for item in plot_series)
        y_top = max(highest + 6.0, 4.0)
        y_bot = min(lowest - 6.0, -4.0)
        if y_top - y_bot < 20:
            y_top += 10
            y_bot -= 10

        def px(dist):
            return x0 + (math.log10(dist) - log_min) / log_span * (x1 - x0)

        def py(margin):
            return y1 - (margin - y_bot) / (y_top - y_bot) * (y1 - y0)

        # 坐标轴
        canvas.create_line(x0, y1, x1, y1, fill=COLOR_LINE)
        canvas.create_line(x0, y0, x0, y1, fill=COLOR_LINE)
        canvas.create_text(x0 - 8, y0 - 10, text=_("余量 dB"), fill=COLOR_MUTED,
                           font=ui_font(8), anchor="w")

        # 横轴刻度：1、2、5 的十进制倍数，落在当前范围内
        exp = math.floor(log_min)
        while 10 ** exp <= x_max * 1.01:
            for base in (1, 2, 5):
                tick = base * 10 ** exp
                if x_min * 0.999 <= tick <= x_max * 1.001:
                    tx = px(tick)
                    canvas.create_line(tx, y0, tx, y1, fill=COLOR_GRID)
                    canvas.create_text(tx, y1 + 10, text="%g" % tick, fill=COLOR_MUTED,
                                       font=mono_font(8))
            exp += 1
        canvas.create_text(x1, y1 + 24, text=_("距离 km"), fill=COLOR_MUTED,
                           font=ui_font(8), anchor="e")

        # 纵轴刻度：10 dB 一档
        tick = math.floor(y_bot / 10.0) * 10
        while tick <= y_top:
            if y_bot <= tick <= y_top:
                ty = py(tick)
                canvas.create_line(x0, ty, x1, ty, fill=COLOR_GRID)
                canvas.create_text(x0 - 8, ty, text="%g" % tick, fill=COLOR_MUTED,
                                   font=mono_font(8), anchor="e")
            tick += 10

        # 0 dB 门限
        if y_bot <= 0 <= y_top:
            zy = py(0)
            canvas.create_line(x0, zy, x1, zy, fill=COLOR_ORANGE, dash=(6, 4))
            self._chart_label(canvas, x0 + 6, zy - 8, _("0 dB 门限"), COLOR_ORANGE,
                              ui_font(8), anchor="w")

        # 各条曲线：使用上面缓存的采样点，避免重复计算传播模型
        cross_marks = []
        current_dmax = None
        for name, v, color, is_current, margin_values in plot_series:
            points = []
            for dist, margin in zip(sample_distances, margin_values):
                points.extend((px(dist), py(margin)))
            canvas.create_line(*points, fill=color, width=2 if is_current else 1.6,
                               smooth=False)
            dmax = max_distance_km(v["freq"], v["pt"], v["gt"], v["gr"], v["loss"], v["sens"],
                                   path_config=v.get("path_config"))
            if is_current:
                current_dmax = dmax
            if dmax and x_min <= dmax <= x_max:
                cross_marks.append((dmax, color, name))

        # 0 dB 交点小刻度
        if y_bot <= 0 <= y_top:
            for dmax, color, _name in cross_marks:
                mx = px(dmax)
                canvas.create_line(mx, py(0) - 4, mx, py(0) + 4, fill=color, width=2)

        # 当前方案：最大距离竖线与当前点（含环境损耗与敏感性滑块偏移）
        if self._last_result:
            v = self._current_chart_values() or self._last_result["values"]
            dmax = current_dmax
            if dmax and x_min <= dmax <= x_max:
                dx = px(dmax)
                canvas.create_line(dx, y0, dx, y1, fill=COLOR_CYAN_DIM, dash=(4, 4))
                label = _("最大 %s km") % ("%.1f" % dmax if dmax < 100 else "%.0f" % dmax)
                if dx > x1 - 90:
                    self._chart_label(canvas, dx - 6, y1 - 8, label, COLOR_CYAN_DIM,
                                      ui_font(8), anchor="se")
                else:
                    self._chart_label(canvas, dx + 6, y1 - 8, label, COLOR_CYAN_DIM,
                                      ui_font(8), anchor="sw")

            margins = margin_at_distance(v["freq"], v["dist"], v["pt"], v["gt"],
                                         v["gr"], v["loss"], v["sens"],
                                         path_config=v.get("path_config"))
            cx, cy = px(v["dist"]), py(margins)
            color = COLOR_GREEN if margins > 0 else COLOR_ORANGE
            canvas.create_oval(cx - 5, cy - 5, cx + 5, cy + 5, fill=color,
                               outline=COLOR_WHITE, width=1)
            # 标注放在点的侧上方并垫底色，避免被曲线穿过
            label = _("当前 %g km / %+.2f dB") % (v["dist"], margins)
            if cx > x1 - 120:
                self._chart_label(canvas, cx - 10, cy - 12, label, color,
                                  ui_font(8, "bold"), anchor="e")
            else:
                self._chart_label(canvas, cx + 10, cy - 12, label, color,
                                  ui_font(8, "bold"), anchor="w")

        # 图例：右上角，右对齐，避免遮挡左侧曲线
        for idx, (name, _v, color, is_current) in enumerate(series):
            ty = y0 + 10 + idx * 16
            text = _(name)
            tail = text.rsplit(" ", 1)
            if len(tail) == 2 and len(tail[1]) == 5 and tail[1][2:3] == ":":
                text = tail[0]
            if len(text) > 18:
                text = text[:17] + "…"
            if is_current and _("（当前）") not in text:
                text += _("（当前）")
            tw = self._legend_font.measure(text)
            canvas.create_line(x1 - tw - 30, ty, x1 - tw - 14, ty, fill=color, width=2)
            canvas.create_text(x1 - 8, ty, text=text, fill=COLOR_MUTED,
                               font=ui_font(8), anchor="e")

        self._update_chart_info()

    def _chart_label(self, canvas, x, y, text, fill, font, anchor="center"):
        """在画布上写文字，并在文字下方垫一块与背景同色的底块，
        这样曲线不会从文字中间穿过，标注始终清晰可读。"""
        tid = canvas.create_text(x, y, text=text, fill=fill, font=font, anchor=anchor)
        try:
            bx0, by0, bx1, by1 = canvas.bbox(tid)
        except (TypeError, ValueError):
            return tid
        if bx1 <= bx0 or by1 <= by0:
            return tid
        rid = canvas.create_rectangle(bx0 - 3, by0 - 1, bx1 + 3, by1 + 1,
                                      fill=COLOR_PANEL, outline="")
        canvas.tag_lower(rid, tid)
        return tid

    def _update_chart_info(self):
        if not self._last_result:
            if self._compare:
                self.chart_info.configure(
                    text=_("对比方案 %d 条　·　各曲线使用各自保存的传播配置") % len(self._compare))
            else:
                self.chart_info.configure(text=_("计算完成后，这里显示当前点、0 dB 门限与理论最大距离"))
            return
        v = self._current_chart_values() or self._last_result["values"]
        dmax = max_distance_km(v["freq"], v["pt"], v["gt"], v["gr"], v["loss"], v["sens"],
                             path_config=v.get("path_config"))
        margins = margin_at_distance(v["freq"], v["dist"], v["pt"], v["gt"],
                                     v["gr"], v["loss"], v["sens"],
                                     path_config=v.get("path_config"))
        if dmax is None:
            dmax_text = _("无法反算")
        elif dmax > 10000:
            dmax_text = _("超过 10000 km（超出常规工程区间）")
        elif dmax < 0.01:
            dmax_text = _("不足 0.01 km（当前参数无法建链）")
        else:
            dmax_text = ("%.2f km" % dmax) if dmax < 10 else ("%.1f km" % dmax)
        config = v.get("path_config") or {}
        compare_text = _("　·　对比 %d 条（最多 %d 条）") % (len(self._compare), MAX_COMPARE) \
            if self._compare else ""
        if self.var_bidir.get():
            compare_text += _("　·　含 B→A 方向")
        if config.get("advanced", {}).get("ground"):
            compare_text += _("　·　两径振荡需检查中间凹陷")
        extra = self._last_result.get("extra_loss", 0.0) or 0.0
        path_enabled = (config.get("env", {}).get("enable")
                        or config.get("advanced", {}).get("enable"))
        env_note = (_("（含传播等效修正 %+.2f dB）") % extra if path_enabled
                    else _("（未启用传播修正）"))
        self.chart_info.configure(
            text=_("当前点：%g km / 余量 %+.2f dB　·　0 dB 处理论最大距离：%s%s　·　曲线%s，按已启用模型随距离计算")
                 % (v["dist"], margins, dmax_text, compare_text, env_note))

    def _on_sens_change(self, _val=None):
        """敏感性滑块变动：刷新数值标签并重绘曲线（实时）"""
        if hasattr(self, "lbl_sens_pt"):
            self.lbl_sens_pt.configure(text="%+.1f dB" % self.var_sens_pt.get())
        if hasattr(self, "lbl_sens_gt"):
            self.lbl_sens_gt.configure(text="%+.1f dB" % self.var_sens_gt.get())
        self._draw_chart()

    def _on_sens_reset(self):
        self.var_sens_pt.set(0.0)
        self.var_sens_gt.set(0.0)
        self._on_sens_change()

    # ---------------- 对比方案 ----------------
    def _compare_signature(self, values):
        base = tuple(round(float(values[k]), 4) for k in BATCH_KEYS)
        config = json.dumps(values.get("path_config") or {}, ensure_ascii=False,
                            sort_keys=True, separators=(",", ":"))
        return base + (config,)

    def _add_compare_item(self, name, values):
        """把一组参数加入对比；重复参数或数量超限时给出提示并返回 False"""
        if len(self._compare) >= MAX_COMPARE:
            messagebox.showinfo(_("提示"),
                                _("最多同时对比 %d 条方案，请先清空或减少对比项。") % MAX_COMPARE)
            return False
        signature = self._compare_signature(values)
        for item in self._compare:
            if self._compare_signature(item["values"]) == signature:
                self._status(_("该参数已在对比列表中，无需重复加入"), COLOR_ORANGE)
                return False
        used = {item["color"] for item in self._compare}
        color = next((c for c in COMPARE_COLORS if c not in used), COMPARE_COLORS[0])
        self._compare.append({"name": name, "values": dict(values), "color": color})
        return True

    def on_add_compare(self):
        """把当前计算结果加入对比曲线"""
        if not self._last_result:
            messagebox.showinfo(_("提示"), _("请先在计算面板完成一次计算，再把该方案加入对比。"))
            return
        name = self.name_entry.get().strip() or _("方案 %d") % (len(self._compare) + 1)
        if self._add_compare_item(name, self._current_chart_values()):
            self.notebook.select(self.tab_chart)
            self._draw_chart()
            self._status(_("已加入对比：%s，当前对比 %d 条") % (name, len(self._compare)),
                         COLOR_CYAN_DIM)

    def on_add_compare_history(self):
        """把归档表格中选中的记录加入对比曲线"""
        selection = self.tree.selection()
        if not selection:
            messagebox.showinfo(_("提示"), _("请先在历史归档中选中要对比的记录（可多选）。"))
            return
        added = 0
        for iid in selection:
            try:
                record = self._records[int(iid)]
            except (IndexError, ValueError):
                continue
            values = {k: float(record.get(k, 0)) for k in BATCH_KEYS}
            values["path_config"] = {"env": record.get("env") or {},
                                      "advanced": record.get("advanced") or {}}
            name = record.get("name") or _("归档记录")
            if self._add_compare_item("%s %s" % (name, record.get("time", "")[-5:]),
                                      values):
                added += 1
            if len(self._compare) >= MAX_COMPARE:
                break
        if added:
            self.notebook.select(self.tab_chart)
            self._draw_chart()
            self._status(_("已从归档加入 %d 条对比方案") % added, COLOR_CYAN_DIM)
        else:
            self._status(_("未加入新的对比方案"), COLOR_ORANGE)

    def on_clear_compare(self):
        if not self._compare:
            self._status(_("当前没有对比方案"), COLOR_MUTED)
            return
        count = len(self._compare)
        self._compare = []
        self._draw_chart()
        self._status(_("已清空 %d 条对比方案") % count, COLOR_MUTED)

    # ---------------- 导出 PNG ----------------
    def on_export_png(self):
        if not self._chart_series():
            messagebox.showinfo(_("提示"), _("请先完成一次计算，再导出曲线图片。"))
            return
        win = sys.platform == "win32"
        ext = ".png" if win else ".ps"
        default_name = (_("余量曲线_%s.png") if win else _("余量曲线_%s.ps")) % \
            datetime.now().strftime("%Y%m%d_%H%M")
        types = ([(_("PNG 图片"), "*.png")] if win else [(_("PostScript 曲线"), "*.ps")]) + \
            [(_("全部文件"), "*.*")]
        path = filedialog.asksaveasfilename(
            title=_("导出曲线图片"), defaultextension=ext,
            initialfile=default_name, filetypes=types)
        if not path:
            self._status(_("已取消导出"), COLOR_MUTED)
            return
        self.notebook.select(self.tab_chart)
        self.update_idletasks()
        self.update()
        try:
            if win:
                width, height = capture_widget_png(self.chart_canvas, path)
            else:
                width, height = capture_canvas_postscript(self.chart_canvas, path)
        except (OSError, ValueError) as exc:
            messagebox.showerror(_("导出失败"), _("无法生成图片。\n\n%s") % exc)
            self._log("导出", _("曲线图片导出失败：%s") % exc)
            self._status(_("曲线图片导出失败"), COLOR_RED)
            return
        if win:
            self._log("导出", _("曲线图片 %dx%d → %s") % (width, height, os.path.basename(path)))
            self._status(_("已导出曲线图片：%s") % os.path.basename(path), COLOR_GREEN)
            messagebox.showinfo(_("导出完成"),
                                _("已保存曲线图片（%d×%d）：\n%s") % (width, height, path))
        else:
            self._log("导出", _("曲线 PostScript %dx%d → %s") % (width, height, os.path.basename(path)))
            self._status(_("已导出 PostScript 曲线：%s") % os.path.basename(path), COLOR_GREEN)
            messagebox.showinfo(_("导出完成"),
                                _("已保存 PostScript 曲线（%d×%d）：\n%s\n\n"
                                  "当前系统不支持 PNG 抓取，可用 Ghostscript / Inkscape 转为 PNG。")
                                % (width, height, path))

    # ============ 历史归档 ============
    def _build_history_tab(self, parent):
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(2, weight=1)

        bar = tk.Frame(parent, bg=COLOR_BG)
        bar.grid(row=0, column=0, sticky="ew", pady=(6, 8))
        tk.Label(bar, text=_("本地归档记录"), bg=COLOR_BG, fg=COLOR_CYAN,
                 font=FONT_SECTION).pack(side="left")
        self.count_label = tk.Label(bar, text=_("共 0 条　（双击某行可把参数回填到计算面板）"),
                                    bg=COLOR_BG, fg=COLOR_MUTED, font=FONT_HINT,
                                    wraplength=px(330), justify="left")
        self.count_label.pack(side="left", padx=(10, 0))

        tk.Button(bar, text=_("导出 CSV"), command=self.on_export_csv, bg=COLOR_FIELD,
                  fg=COLOR_TEXT, relief="flat", font=FONT_BODY,
                  activebackground=COLOR_LINE, activeforeground=COLOR_TEXT,
                  cursor="hand2", padx=16, pady=6).pack(side="right")
        tk.Button(bar, text=_("加入对比"), command=self.on_add_compare_history, bg=COLOR_FIELD,
                  fg=COLOR_CYAN_DIM, relief="flat", font=FONT_BODY,
                  activebackground=COLOR_LINE, activeforeground=COLOR_CYAN_DIM,
                  cursor="hand2", padx=14, pady=6).pack(side="right", padx=(0, 8))
        tk.Button(bar, text=_("删除选中"), command=self.on_delete, bg=COLOR_FIELD,
                  fg=COLOR_ORANGE, relief="flat", font=FONT_BODY,
                  activebackground=COLOR_LINE, activeforeground=COLOR_ORANGE,
                  cursor="hand2", padx=16, pady=6).pack(side="right", padx=(0, 8))
        tk.Button(bar, text=_("刷新"), command=self.on_refresh, bg=COLOR_FIELD,
                  fg=COLOR_TEXT, relief="flat", font=FONT_BODY,
                  activebackground=COLOR_LINE, activeforeground=COLOR_TEXT,
                  cursor="hand2", padx=16, pady=6).pack(side="right", padx=(0, 8))

        # 搜索 / 筛选栏：按名称或时间搜，按余量充足与否筛
        fbar = tk.Frame(parent, bg=COLOR_BG)
        fbar.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        tk.Label(fbar, text=_("搜索"), bg=COLOR_BG, fg=COLOR_MUTED,
                 font=FONT_HINT).pack(side="left")
        hist_ent = tk.Entry(fbar, textvariable=self._hist_search, bg=COLOR_FIELD,
                            fg=COLOR_TEXT, insertbackground=COLOR_CYAN, relief="flat",
                            font=FONT_NUM, width=20, highlightthickness=1,
                            highlightbackground=COLOR_LINE, highlightcolor=COLOR_CYAN)
        hist_ent.pack(side="left", padx=(6, 12), ipady=2)
        hist_ent.bind("<KeyRelease>", lambda e: self._refresh_history_view())
        tk.Label(fbar, text=_("筛选"), bg=COLOR_BG, fg=COLOR_MUTED,
                 font=FONT_HINT).pack(side="left")
        # 下拉只放当前语言的显示值；内部仍按 HIST_FILTERS 的中文键过滤
        self._hist_filter.set(_(hist_filter_key(self._hist_filter.get())))
        hist_filt = ttk.Combobox(fbar, textvariable=self._hist_filter,
                                 values=[_(k) for k in HIST_FILTERS],
                                 width=18, state="readonly", font=mono_font(9))
        hist_filt.pack(side="left", padx=(6, 0))
        hist_filt.bind("<<ComboboxSelected>>", lambda e: self._refresh_history_view())

        table_wrap = tk.Frame(parent, bg=COLOR_BG)
        table_wrap.grid(row=2, column=0, sticky="nsew")
        table_wrap.columnconfigure(0, weight=1)
        table_wrap.rowconfigure(0, weight=1)

        columns = [
            ("time", "记录时间", 148), ("name", "场景名称", 132), ("freq", "频段MHz", 66),
            ("dist", "距离", 82), ("pt", "功率", 68), ("gt", "发增益", 56),
            ("gr", "收增益", 56), ("loss", "损耗dB", 56), ("sens", "灵敏度", 60),
            ("fspl", "空间损耗", 72), ("eirp", "EIRP", 64), ("pr", "接收功率", 66),
            ("margin", "余量dB", 58), ("verdict", "判定", 88),
        ]
        self.tree = ttk.Treeview(table_wrap, columns=[c[0] for c in columns],
                                 show="headings", selectmode="extended")
        # 列宽按表头实际文字宽度自适应（英文标题更长，固定宽度会被截断）
        head_font = tkfont.Font(family=FONT_UI, size=9)
        for col, title, width in columns:
            self.tree.heading(col, text=_(title), command=lambda c=col: self._on_sort(c))
            anchor = "w" if col in ("time", "name", "verdict") else "e"
            need = head_font.measure(_(title)) + 20
            self.tree.column(col, width=max(width, need), anchor=anchor, stretch=False)

        vsb = ttk.Scrollbar(table_wrap, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(table_wrap, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")

        self.empty_hint = tk.Label(parent, text=_("暂无归档记录，计算后点击“保存记录”即可留存"),
                                   bg=COLOR_BG, fg=COLOR_MUTED, font=FONT_HINT)
        self.empty_hint.grid(row=3, column=0, pady=8)

        self.tree.bind("<Double-1>", self.on_recall_record)

    def on_recall_record(self, event=None):
        """双击归档记录，把七项参数与场景名回填到计算面板，便于改一两个值再算"""
        selection = self.tree.selection()
        if not selection:
            return
        try:
            record = self._records[int(selection[0])]
        except (IndexError, ValueError):
            return
        self._reset_inputs()
        for key in ("gt", "gr", "loss", "sens"):
            value = record.get(key)
            if value is None:
                continue
            entry = self.entries[key]
            entry.delete(0, "end")
            entry.insert(0, "%g" % float(value))
        # 频段按记录时的单位回填，保证数值原样还原（老记录缺字段则按 MHz）
        freq_unit = record.get("freq_unit") or "MHz"
        if freq_unit not in FREQ_UNIT_MAP:
            freq_unit = "MHz"
        self.freq_unit_var.set(freq_unit)
        freq_value = record.get("freq_input")
        if freq_value is None:
            freq_value = record.get("freq")
        if freq_value is not None:
            entry = self.entries["freq"]
            entry.delete(0, "end")
            entry.insert(0, "%g" % float(freq_value))
        self._update_freq_hint()
        # 发射功率按记录时的单位回填
        pt_unit = record.get("pt_unit") or "dBm"
        if pt_unit not in POWER_UNIT_MAP:
            pt_unit = "dBm"
        self.pt_unit_var.set(pt_unit)
        pt_value = record.get("pt_input")
        if pt_value is None:
            pt_value = record.get("pt")
        if pt_value is not None:
            entry = self.entries["pt"]
            entry.delete(0, "end")
            entry.insert(0, "%g" % float(pt_value))
        self._update_power_hint()
        # 距离按记录时的单位回填，保证数值原样还原
        dist_unit = record.get("dist_unit") or "km"
        if dist_unit not in DIST_UNIT_MAP:
            dist_unit = "km"
        self.dist_unit_var.set(dist_unit)
        dist_value = record.get("dist_input")
        if dist_value is None:
            dist_value = record.get("dist")
        if dist_value is not None:
            entry = self.entries["dist"]
            entry.delete(0, "end")
            entry.insert(0, "%g" % float(dist_value))
        self._update_dist_hint()
        self.name_entry.delete(0, "end")
        self.name_entry.insert(0, record.get("name", ""))
        # 老记录没有 env/bidir/advanced 字段，保持重置后的默认值
        env = record.get("env") or {}
        bd = record.get("bidir") or {}
        advanced = record.get("advanced") or {}
        if env or bd:
            self._apply_env_bidir(env, bd)
        if advanced:
            self._apply_advanced(advanced)
        self.notebook.select(self.tab_calc)
        self._status(_("已回填记录“%s”，改参数后重新计算") % record.get("name", ""), COLOR_CYAN_DIM)

    # ============ 工程辅助 ============
    def _build_tool_tab(self, parent):
        # 顶部整体可滚动：卡片按内容自然伸展，避免小窗口下每张卡片底部的按钮被裁掉
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(0, weight=1)
        grid_root = self._make_scroll_area(parent)
        grid_root.columnconfigure(0, weight=1, uniform="tool")
        grid_root.columnconfigure(1, weight=1, uniform="tool")
        parent = grid_root

        self._tool_gain_dbi = None
        self._tool_sens_dbm = None
        self._tool_power_dbm = None

        # 1. 抛物面天线增益
        body = self._tool_card(parent, 0, 0, "抛物面天线增益估算",
                              "按口径与频率估算抛物面增益，效率常用 55%~70%。")
        self.var_gain_d = tk.StringVar(value="0.6")
        self.var_gain_f = tk.StringVar(value="5800")
        self.var_gain_eff = tk.StringVar(value="55")
        self._tool_row(body, 0, "口径 D", self.var_gain_d, "m")
        self._tool_row(body, 1, "频率 f", self.var_gain_f, "MHz")
        self._tool_row(body, 2, "效率 η", self.var_gain_eff, "%")
        self.lbl_gain = tk.Label(body, text="—", bg=COLOR_PANEL, fg=COLOR_MUTED,
                                 font=mono_font(10), anchor="w", justify="left", wraplength=px(420))
        self.lbl_gain.grid(row=3, column=0, columnspan=3, sticky="w", pady=(4, 0))
        btns = tk.Frame(body, bg=COLOR_PANEL)
        btns.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(6, 8))
        self._tool_button(btns, _("估 算"), self.on_tool_gain, primary=True).pack(side="left")
        self._tool_button(btns, _("填入发射增益"), lambda: self.on_fill_gain("gt")).pack(side="left", padx=(8, 0))
        self._tool_button(btns, _("填入接收增益"), lambda: self.on_fill_gain("gr")).pack(side="left", padx=(8, 0))

        # 2. 噪声底与灵敏度
        body = self._tool_card(parent, 0, 1, "接收灵敏度估算",
                              "按带宽、噪声系数与所需 SNR 估算噪声底与灵敏度。")
        self.var_sens_bw = tk.StringVar(value="20")
        self.var_sens_nf = tk.StringVar(value="5")
        self.var_sens_snr = tk.StringVar(value="10")
        self._tool_row(body, 0, "带宽 B", self.var_sens_bw, "MHz")
        self._tool_row(body, 1, "噪声系数 NF", self.var_sens_nf, "dB")
        self._tool_row(body, 2, "所需 SNR", self.var_sens_snr, "dB")
        self.lbl_sens = tk.Label(body, text="—", bg=COLOR_PANEL, fg=COLOR_MUTED,
                                 font=mono_font(10), anchor="w", justify="left", wraplength=px(420))
        self.lbl_sens.grid(row=3, column=0, columnspan=3, sticky="w", pady=(4, 0))
        btns = tk.Frame(body, bg=COLOR_PANEL)
        btns.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(6, 8))
        self._tool_button(btns, _("估 算"), self.on_tool_sens, primary=True).pack(side="left")
        self._tool_button(btns, _("填入灵敏度"), self.on_fill_sens).pack(side="left", padx=(8, 0))

        # 3. 第一菲涅尔区
        body = self._tool_card(parent, 1, 0, "第一菲涅尔区半径",
                              "算路径某点的第一菲涅尔区半径，及 60% 净空参考值。")
        self.var_fres_d = tk.StringVar(value="10")
        self.var_fres_f = tk.StringVar(value="5800")
        self.var_fres_pos = tk.StringVar(value="50")
        self._tool_row(body, 0, "路径总长", self.var_fres_d, "km")
        self._tool_row(body, 1, "频率 f", self.var_fres_f, "MHz")
        self._tool_row(body, 2, "取点位置", self.var_fres_pos, "%")
        self.lbl_fres = tk.Label(body, text="—", bg=COLOR_PANEL, fg=COLOR_MUTED,
                                 font=mono_font(10), anchor="w", justify="left", wraplength=px(420))
        self.lbl_fres.grid(row=3, column=0, columnspan=3, sticky="w", pady=(4, 0))
        btns = tk.Frame(body, bg=COLOR_PANEL)
        btns.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(6, 8))
        self._tool_button(btns, _("计 算"), self.on_tool_fresnel, primary=True).pack(side="left")

        # 4. 目标余量反算发射功率
        body = self._tool_card(parent, 1, 1, "目标余量反算发射功率",
                              "按计算面板当前参数，反算达到目标余量所需的发射功率。")
        self.var_req_margin = tk.StringVar(value="10")
        self._tool_row(body, 0, "目标余量", self.var_req_margin, "dB")
        tk.Label(body, text=_("以计算面板最近一次计算结果为基准"), bg=COLOR_PANEL,
                 fg=COLOR_MUTED, font=FONT_HINT, anchor="w").grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(2, 0))
        self.lbl_req = tk.Label(body, text="—", bg=COLOR_PANEL, fg=COLOR_MUTED,
                                font=mono_font(10), anchor="w", justify="left", wraplength=px(420))
        self.lbl_req.grid(row=2, column=0, columnspan=3, sticky="w", pady=(4, 0))
        btns = tk.Frame(body, bg=COLOR_PANEL)
        btns.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(6, 8))
        self._tool_button(btns, _("反 算"), self.on_tool_power, primary=True).pack(side="left")
        self._tool_button(btns, _("填入发射功率"), self.on_fill_power).pack(side="left", padx=(8, 0))

        # 5. 线缆损耗估算（型号 × 长度 × 频率，对数插值查内置表）
        body = self._tool_card(parent, 2, 0, "线缆损耗估算",
                              "选线缆型号、填长度与频率，自动按对数插值估算馈线损耗，可一键填入计算面板。")
        self.var_cable_type = tk.StringVar(value="LMR-400")
        self.var_cable_len = tk.StringVar(value="30")
        self.var_cable_freq = tk.StringVar(value="5800")
        rowf = tk.Frame(body, bg=COLOR_PANEL)
        rowf.grid(row=0, column=0, columnspan=3, sticky="ew", pady=2)
        tk.Label(rowf, text=_("线缆型号"), bg=COLOR_PANEL, fg=COLOR_TEXT, font=FONT_LABEL,
                 width=17, anchor="w").pack(side="left")
        # 线缆型号下拉：英文模式显示英文型号名，查表仍用内部型号键
        self.var_cable_type.set(_(cable_type_key(self.var_cable_type.get())))
        ttk.Combobox(rowf, textvariable=self.var_cable_type,
                     values=[_(k) for k in CABLE_LOSS_TABLE], width=14,
                     state="readonly", font=mono_font(9)).pack(side="left", padx=(8, 6))
        self._tool_row(body, 1, "线缆长度", self.var_cable_len, "m")
        self._tool_row(body, 2, "频率 f", self.var_cable_freq, "MHz")
        self.lbl_cable = tk.Label(body, text="—", bg=COLOR_PANEL, fg=COLOR_MUTED,
                                  font=mono_font(10), anchor="w", justify="left", wraplength=px(420))
        self.lbl_cable.grid(row=3, column=0, columnspan=3, sticky="w", pady=(4, 0))
        btns = tk.Frame(body, bg=COLOR_PANEL)
        btns.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(6, 8))
        self._tool_button(btns, _("估 算"), self.on_tool_cable, primary=True).pack(side="left")
        self._tool_button(btns, _("填入损耗"), self.on_fill_cable_loss).pack(side="left", padx=(8, 0))

        # 6. 菲涅尔遮挡判定（两端挂高 + 障碍高度 → 是否侵入 60% 区 / 需升塔高度）
        body = self._tool_card(parent, 2, 1, "菲涅尔遮挡判定",
                              "输入两端天线挂高与障碍高度，判定第一菲涅尔区是否被遮挡、需升塔多少。")
        self.var_clr_freq = tk.StringVar(value="5800")
        self.var_clr_dist = tk.StringVar(value="10")
        self.var_clr_ha = tk.StringVar(value="30")
        self.var_clr_hb = tk.StringVar(value="30")
        self.var_clr_obs = tk.StringVar(value="")
        self.var_clr_pos = tk.StringVar(value="50")
        self._tool_row(body, 0, "频率 f", self.var_clr_freq, "MHz")
        self._tool_row(body, 1, "路径总长", self.var_clr_dist, "km")
        self._tool_row(body, 2, "A 站挂高", self.var_clr_ha, "m")
        self._tool_row(body, 3, "B 站挂高", self.var_clr_hb, "m")
        self._tool_row(body, 4, "障碍高度", self.var_clr_obs, "m")
        self._tool_row(body, 5, "障碍位置", self.var_clr_pos, "%")
        self.lbl_clr = tk.Label(body, text="—", bg=COLOR_PANEL, fg=COLOR_MUTED,
                                font=mono_font(10), anchor="w", justify="left", wraplength=px(420))
        self.lbl_clr.grid(row=6, column=0, columnspan=3, sticky="w", pady=(4, 0))
        btns = tk.Frame(body, bg=COLOR_PANEL)
        btns.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(6, 8))
        self._tool_button(btns, _("判 定"), self.on_tool_clearance, primary=True).pack(side="left")
        tk.Label(body, text=_("障碍高度留空则按“未知障碍”给出临界遮挡高度"), bg=COLOR_PANEL,
                 fg=COLOR_MUTED, font=FONT_HINT, anchor="w").grid(
            row=8, column=0, columnspan=3, sticky="w", pady=(0, 8))

        self._finalize_scroll(grid_root)

    def _tool_card(self, parent, row, col, title, hint):
        card = tk.Frame(parent, bg=COLOR_PANEL, highlightbackground=COLOR_LINE,
                        highlightthickness=1)
        card.grid(row=row, column=col, sticky="nsew",
                  padx=(0, 10) if col == 0 else (10, 0), pady=5)
        card.columnconfigure(0, weight=1)
        tk.Label(card, text=_(title), bg=COLOR_PANEL, fg=COLOR_CYAN,
                 font=FONT_SECTION).grid(row=0, column=0, sticky="w", padx=16, pady=(10, 1))
        tk.Label(card, text=_(hint), bg=COLOR_PANEL, fg=COLOR_MUTED, font=FONT_HINT,
                 wraplength=px(410), justify="left").grid(row=1, column=0, sticky="w", padx=16)
        body = tk.Frame(card, bg=COLOR_PANEL)
        body.grid(row=2, column=0, sticky="ew", padx=16, pady=(6, 0))
        body.columnconfigure(1, weight=1)
        return body

    def _tool_row(self, body, row, label, var, unit):
        tk.Label(body, text=_(label), bg=COLOR_PANEL, fg=COLOR_TEXT, font=FONT_LABEL,
                 width=22, wraplength=px(160), justify="left", anchor="w").grid(
            row=row, column=0, sticky="w", pady=2)
        entry = tk.Entry(body, textvariable=var, bg=COLOR_FIELD, fg=COLOR_TEXT,
                         insertbackground=COLOR_CYAN, relief="flat", font=FONT_NUM,
                         justify="right", highlightthickness=1,
                         highlightbackground=COLOR_LINE, highlightcolor=COLOR_CYAN)
        entry.grid(row=row, column=1, sticky="ew", padx=(8, 6), ipady=2, pady=2)
        tk.Label(body, text=unit, bg=COLOR_PANEL, fg=COLOR_CYAN_DIM,
                 font=mono_font(9), width=4, anchor="w").grid(row=row, column=2, sticky="w")
        return entry

    def _tool_button(self, parent, text, command, primary=False):
        if primary:
            return tk.Button(parent, text=text, command=command, bg=COLOR_CYAN,
                             fg=COLOR_WHITE, relief="flat",
                             font=ui_font(9, "bold"),
                             activebackground=COLOR_CYAN_DIM, activeforeground=COLOR_WHITE,
                             cursor="hand2", padx=14, pady=5)
        return tk.Button(parent, text=text, command=command, bg=COLOR_FIELD,
                         fg=COLOR_TEXT, relief="flat", font=ui_font(9),
                         activebackground=COLOR_SEL, activeforeground=COLOR_TEXT,
                         cursor="hand2", padx=10, pady=5)

    def _tool_value(self, var, label, positive=False):
        """读取辅助工具里的数字，非法时在状态栏提示并返回 None"""
        text = var.get().strip()
        try:
            value = float(text)
        except ValueError:
            self._status(_("%s 只能填数字") % label, COLOR_RED)
            return None
        if not math.isfinite(value):
            self._status(_("%s 只能填数字") % label, COLOR_RED)
            return None
        if positive and value <= 0:
            self._status(_("%s 必须大于 0") % label, COLOR_RED)
            return None
        return value

    def on_tool_gain(self):
        d = self._tool_value(self.var_gain_d, _("口径"), positive=True)
        f = self._tool_value(self.var_gain_f, _("频率"), positive=True)
        eff = self._tool_value(self.var_gain_eff, _("效率"), positive=True)
        if d is None or f is None or eff is None:
            return
        if not 0 < eff <= 100:
            self._status(_("效率按百分数填写，范围 0~100"), COLOR_RED)
            return
        self._tool_gain_dbi = parabolic_gain_dbi(d, f, eff / 100.0)
        lam = wavelength_m(f)
        self.lbl_gain.configure(
            text=_("G ≈ %.2f dBi　　波长 λ ≈ %.1f mm") % (self._tool_gain_dbi, lam * 1000),
            fg=COLOR_GREEN)
        self._status(_("口径增益估算完成：%.2f dBi") % self._tool_gain_dbi, COLOR_GREEN)

    def on_fill_gain(self, key):
        if self._tool_gain_dbi is None:
            self.on_tool_gain()
        if self._tool_gain_dbi is None:
            return
        self._fill_param(key, "%.2f" % self._tool_gain_dbi)
        self._status(_("已把 %.2f dBi 填入%s")
                     % (self._tool_gain_dbi,
                        _("发射增益") if key == "gt" else _("接收增益")), COLOR_GREEN)

    def on_tool_sens(self):
        bw = self._tool_value(self.var_sens_bw, _("带宽"), positive=True)
        nf = self._tool_value(self.var_sens_nf, _("噪声系数"))
        snr = self._tool_value(self.var_sens_snr, _("所需 SNR"))
        if bw is None or nf is None or snr is None:
            return
        floor = noise_floor_dbm(bw * 1e6, nf)
        self._tool_sens_dbm = floor + snr
        self.lbl_sens.configure(
            text=_("噪声底 %.2f dBm　　灵敏度 %.2f dBm") % (floor, self._tool_sens_dbm),
            fg=COLOR_GREEN)
        self._status(_("灵敏度估算完成：%.2f dBm") % self._tool_sens_dbm, COLOR_GREEN)

    def on_fill_sens(self):
        if self._tool_sens_dbm is None:
            self.on_tool_sens()
        if self._tool_sens_dbm is None:
            return
        self._fill_param("sens", "%.2f" % self._tool_sens_dbm)
        self._status(_("已把 %.2f dBm 填入接收灵敏度") % self._tool_sens_dbm, COLOR_GREEN)

    def on_tool_fresnel(self):
        total = self._tool_value(self.var_fres_d, _("路径总长"), positive=True)
        f = self._tool_value(self.var_fres_f, _("频率"), positive=True)
        pos = self._tool_value(self.var_fres_pos, _("取点位置"), positive=True)
        if total is None or f is None or pos is None:
            return
        if not 0 < pos < 100:
            self._status(_("取点位置按百分数填写，范围 0~100（不含两端）"), COLOR_RED)
            return
        d1 = total * pos / 100.0
        d2 = total - d1
        r = fresnel_radius_m(f, d1, d2)
        self.lbl_fres.configure(
            text=_("第一菲涅尔区半径 %.2f m　　60%% 净空 %.2f m") % (r, r * 0.6),
            fg=COLOR_GREEN)
        self._status(_("菲涅尔区半径 %.2f m（%.3g km 处）") % (r, d1), COLOR_GREEN)

    def on_tool_power(self):
        target = self._tool_value(self.var_req_margin, _("目标余量"))
        if target is None:
            return
        if not self._last_result:
            self.lbl_req.configure(text=_("请先在计算面板完成一次计算"), fg=COLOR_ORANGE)
            self._status(_("反算需要计算面板最近一次结果，请先计算"), COLOR_ORANGE)
            return
        v = self._last_result["values"]
        r = self._last_result["result"]
        self._tool_power_dbm = required_tx_power_dbm(
            target, r["fspl"], v["gt"], v["gr"],
            v["loss"] + r.get("extra_loss", 0.0), v["sens"])
        delta = self._tool_power_dbm - v["pt"]
        self.lbl_req.configure(
            text=_("所需发射功率 %+.2f dBm　　当前 %+.2f dBm（%+.2f dB）")
                 % (self._tool_power_dbm, v["pt"], delta),
            fg=COLOR_GREEN)
        self._status(_("目标余量 %.1f dB 需要发射功率 %.2f dBm") % (target, self._tool_power_dbm),
                     COLOR_GREEN)

    def on_fill_power(self):
        if self._tool_power_dbm is None:
            self.on_tool_power()
        if self._tool_power_dbm is None:
            return
        self._fill_param("pt", "%.2f" % self._tool_power_dbm)
        self._status(_("已把 %.2f dBm 填入发射功率") % self._tool_power_dbm, COLOR_GREEN)

    def on_tool_cable(self):
        ctype = cable_type_key(self.var_cable_type.get())
        length = self._tool_value(self.var_cable_len, _("线缆长度"))
        freq = self._tool_value(self.var_cable_freq, _("频率"), positive=True)
        if length is None or freq is None or not ctype:
            return
        if length < 0:
            self._status(_("%s不能为负数") % _("线缆长度"), COLOR_RED)
            return
        per100 = cable_loss_per_100ft(ctype, freq)
        if per100 is None:
            self._status(_("未知线缆型号：%s") % _(ctype), COLOR_RED)
            return
        per100m = per100 / _FEET_TO_M
        self._tool_cable_loss = cable_loss_db(ctype, length, freq)
        self.lbl_cable.configure(
            text=_("每百米 %.3f dB　　%d m 总损耗 %.2f dB（@ %g MHz）")
                 % (per100m, int(round(length)), self._tool_cable_loss, freq),
            fg=COLOR_GREEN)
        self._status(_("线缆损耗 %.2f dB（%s，%g m，%g MHz）")
                     % (self._tool_cable_loss, _(ctype), length, freq), COLOR_GREEN)

    def on_fill_cable_loss(self):
        if getattr(self, "_tool_cable_loss", None) is None:
            self.on_tool_cable()
        if getattr(self, "_tool_cable_loss", None) is None:
            return
        self._fill_param("loss", "%.2f" % self._tool_cable_loss)
        self._status(_("已把 %.2f dB 填入馈线损耗") % self._tool_cable_loss, COLOR_GREEN)

    def on_tool_clearance(self):
        freq = self._tool_value(self.var_clr_freq, _("频率"), positive=True)
        dist = self._tool_value(self.var_clr_dist, _("路径总长"), positive=True)
        ha = self._tool_value(self.var_clr_ha, _("A 站挂高"))
        hb = self._tool_value(self.var_clr_hb, _("B 站挂高"))
        pos = self._tool_value(self.var_clr_pos, _("障碍位置"), positive=True)
        if freq is None or dist is None or ha is None or hb is None or pos is None:
            return
        if ha < 0 or hb < 0:
            self._status(_("A/B 站挂高不能为负数"), COLOR_RED)
            return
        if not 0 < pos < 100:
            self._status(_("障碍位置按百分数填写，范围 0~100（不含两端）"), COLOR_RED)
            return
        obs_text = self.var_clr_obs.get().strip()
        obs = None
        if obs_text:
            try:
                obs = float(obs_text)
            except ValueError:
                self._status(_("障碍高度只能填数字（留空表示未知障碍）"), COLOR_RED)
                return
            if not math.isfinite(obs) or obs < 0:
                self._status(_("障碍高度须为不小于 0 的有限数值"), COLOR_RED)
                return
        res = fresnel_clearance(freq, dist, ha, hb, obstacle_height_m=obs,
                                obstacle_pos=pos / 100.0)
        lines = [
            _("第一菲涅尔区半径 F1 = %.2f m") % res["f1_m"],
            _("60%% 净空要求 = %.2f m") % res["need_60_m"],
        ]
        if obs is None:
            lines.append(_("该点 LOS 弦高 + 地球凸起 = %.2f m")
                         % (res["los_chord_m"] + res["bulge_m"]))
            lines.append(_("临界遮挡高度（超过即侵入 60%% 区）= %.2f m")
                         % res["blocking_threshold_m"])
            verdict, color = _("未给定障碍，按临界高度自行比对"), COLOR_CYAN_DIM
        else:
            lines.append(_("净空（LOS 弦高 - 障碍顶 - 地球凸起）= %.2f m") % res["clearance_m"])
            if res["blocked_full"]:
                verdict, color = _("完全阻挡（净空 < 0），链路大概率不可用"), COLOR_RED
            elif res["blocked_60"]:
                verdict, color = (_("侵入 60%% 菲涅尔区，建议两端合计升塔 %.1f m")
                                  % res["extra_tower_m"]), COLOR_ORANGE
            else:
                verdict, color = _("净空满足 60%% 要求，遮挡风险低"), COLOR_GREEN
        self.lbl_clr.configure(text="\n".join(lines) + _("\n结论：") + verdict, fg=color)
        self._status(_("菲涅尔遮挡判定：%s") % verdict, color)

    def _fill_param(self, key, text):
        """把辅助工具算出的值写回计算面板，并切到计算页方便直接重算"""
        entry = self.entries[key]
        entry.delete(0, "end")
        entry.insert(0, text)
        self._set_field_error(key, "")
        self.notebook.select(self.tab_calc)

    # ============ 运行日志 ============
    def _build_log_tab(self, parent):
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(1, weight=1)

        bar = tk.Frame(parent, bg=COLOR_BG)
        bar.grid(row=0, column=0, sticky="ew", pady=(6, 8))
        tk.Label(bar, text=_("运行日志"), bg=COLOR_BG, fg=COLOR_CYAN,
                 font=FONT_SECTION).pack(side="left")
        self.log_count_label = tk.Label(bar, text=_("共 0 行"), bg=COLOR_BG,
                                        fg=COLOR_MUTED, font=FONT_HINT)
        self.log_count_label.pack(side="left", padx=(10, 0))
        tk.Label(bar, text=_("记录启动、计算、保存、删除、导出操作，存于 mingshi.log"),
                 bg=COLOR_BG, fg=COLOR_MUTED, font=FONT_HINT).pack(side="left", padx=(14, 0))

        tk.Button(bar, text=_("打开日志"), command=self.on_open_log, bg=COLOR_FIELD,
                  fg=COLOR_TEXT, relief="flat", font=FONT_BODY,
                  activebackground=COLOR_LINE, activeforeground=COLOR_TEXT,
                  cursor="hand2", padx=14, pady=6).pack(side="right")
        tk.Button(bar, text=_("清空"), command=self.on_clear_log, bg=COLOR_FIELD,
                  fg=COLOR_ORANGE, relief="flat", font=FONT_BODY,
                  activebackground=COLOR_LINE, activeforeground=COLOR_ORANGE,
                  cursor="hand2", padx=14, pady=6).pack(side="right", padx=(0, 8))
        tk.Button(bar, text=_("刷新"), command=self.on_refresh_log, bg=COLOR_FIELD,
                  fg=COLOR_TEXT, relief="flat", font=FONT_BODY,
                  activebackground=COLOR_LINE, activeforeground=COLOR_TEXT,
                  cursor="hand2", padx=14, pady=6).pack(side="right", padx=(0, 8))

        wrap = tk.Frame(parent, bg=COLOR_PANEL, highlightbackground=COLOR_LINE,
                        highlightthickness=1)
        wrap.grid(row=1, column=0, sticky="nsew")
        wrap.columnconfigure(0, weight=1)
        wrap.rowconfigure(0, weight=1)

        self.log_text = tk.Text(wrap, bg=COLOR_PANEL, fg=COLOR_TEXT, relief="flat",
                                font=mono_font(9), wrap="none", padx=14, pady=10,
                                highlightthickness=0, spacing1=1, spacing3=3,
                                insertbackground=COLOR_TEXT)
        vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.log_text.yview)
        hsb = ttk.Scrollbar(wrap, orient="horizontal", command=self.log_text.xview)
        self.log_text.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.log_text.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")

        self.log_text.tag_configure("stamp", foreground=COLOR_MUTED)
        self.log_text.tag_configure("detail", foreground=COLOR_TEXT)
        for name, color_key in LOG_ACTION_KEYS:
            self.log_text.tag_configure("act_" + name, foreground=globals()[color_key])

        self.log_text.configure(state="disabled")

    def _refresh_log_view(self):
        """把日志文件末尾若干行渲染到只读文本区，并滚动到最新一行"""
        try:
            lines = read_log_tail(LOG_TAIL_LINES)
        except (OSError, ValueError):
            lines = []
        # 英文模式下日志动作名已译为英文，着色前先映射回内部中文键
        act_keys = {_(name): name for name, _ck in LOG_ACTION_KEYS}

        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        if not lines:
            self.log_text.insert("end", _("暂无运行日志，计算或保存后会自动生成"), "stamp")
        for line in lines:
            parts = line.split(" | ", 2)
            stamp = parts[0]
            action = parts[1] if len(parts) > 1 else ""
            detail = parts[2] if len(parts) > 2 else ""
            self.log_text.insert("end", stamp + "    ", "stamp")
            self.log_text.insert("end", (action or "").ljust(4, "　"),
                                 "act_" + act_keys.get(action, action))
            self.log_text.insert("end", "  " + detail + "\n", "detail")
        self.log_text.configure(state="disabled")
        self.log_text.see("end")

        self.log_count_label.configure(text=_("共 %d 行") % len(lines))

    def on_refresh_log(self):
        self._refresh_log_view()
        self._status(_("已刷新运行日志"), COLOR_MUTED)

    def _log(self, action, detail=""):
        """统一入口：写日志，若当前正停在日志页则顺手刷新列表。
        动作名在写盘前按当前语言翻译，历史日志内容保持原样不重写。"""
        log_write(_(action), detail)
        try:
            if self.notebook.select() == str(self.tab_log):
                self._refresh_log_view()
        except (tk.TclError, AttributeError):
            pass

    def on_open_log(self):
        path = log_path()
        try:
            if not os.path.exists(path):
                open(path, "a", encoding="utf-8").close()
            if sys.platform == "win32":
                os.startfile(path)                     # Windows：系统默认程序
            else:
                import subprocess                      # macOS / Linux：系统 opener
                opener = "open" if sys.platform == "darwin" else "xdg-open"
                subprocess.Popen([opener, path])
        except (OSError, AttributeError) as exc:
            messagebox.showerror(_("打开失败"), _("无法打开日志文件。\n\n%s") % exc)

    def on_clear_log(self):
        if not messagebox.askyesno(_("确认清空"), _("确定清空运行日志？该操作不可恢复。")):
            return
        try:
            clear_log()
        except OSError as exc:
            messagebox.showerror(_("清空失败"), _("日志文件不可写。\n\n%s") % exc)
            return
        log_write(_("清空"), _("日志已手动清空"))
        self._refresh_log_view()
        self._status(_("运行日志已清空"), COLOR_ORANGE)

    # ============ 说明文档 ============
    def _build_doc_tab(self, parent):
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(0, weight=1)

        wrap = tk.Frame(parent, bg=COLOR_PANEL, highlightbackground=COLOR_LINE,
                        highlightthickness=1)
        wrap.grid(row=0, column=0, sticky="nsew", pady=6)
        wrap.columnconfigure(0, weight=1)
        wrap.rowconfigure(0, weight=1)

        text = tk.Text(wrap, bg=COLOR_PANEL, fg=COLOR_TEXT, relief="flat",
                       font=ui_font(10), wrap="word",
                       padx=24, pady=18, highlightthickness=0, spacing1=2, spacing3=6)
        vsb = ttk.Scrollbar(wrap, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=vsb.set)
        text.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")

        text.tag_configure("h1", font=ui_font(13, "bold"),
                           foreground=COLOR_CYAN, spacing1=10, spacing3=8)
        text.tag_configure("h2", font=ui_font(11, "bold"),
                           foreground=COLOR_TEXT, spacing1=12, spacing3=4)
        text.tag_configure("body", foreground=COLOR_TEXT, lmargin1=2, lmargin2=18)
        text.tag_configure("note", foreground=COLOR_MUTED, lmargin1=2, lmargin2=18)
        text.tag_configure("warn", foreground=COLOR_ORANGE, lmargin1=2, lmargin2=18)
        text.tag_configure("formula", font=mono_font(10), foreground=COLOR_GREEN,
                           lmargin1=24, lmargin2=24, spacing1=2)

        blocks = [
            ("note", "本软件为桌面离线工具（Windows 优先，兼容其他平台），全部计算在本机完成，不联网、不上传任何数据。"),

            ("h1", "一、计算规范来源"),
            ("body", "自由空间损耗按 ITU-R P.525-3 计算；链路余量参照 YD/T 2721-2014；"
                     "雨衰采用 P.838-3 与 P.530 有效路径和时间百分比换算，大气吸收参考 P.676；"
                     "单刃峰绕射采用 P.526，另提供平地面两径反射与 CSV 实测方向图插值。"),
            ("body", "软件内频段统一按 MHz、距离统一按 km 套公式，常数取 32.45，与工程手册常用写法一致；"
                     "频率可在输入框右侧切换 MHz / GHz，距离可切换 km / m / mi / ft，"
                     "发射功率可切换 dBm / W / mW，进入计算前都会先换算到基准单位。"),

            ("h1", "二、计算公式"),
            ("formula", "FSPL(dB) = 32.45 + 20lg f(MHz) + 20lg d(km)"),
            ("formula", "EIRP(dBm) = 发射功率 + 发射天线增益 + 发射方向图相对增益 - 馈线损耗"),
            ("formula", "接收功率(dBm) = EIRP + 接收天线增益 + 接收方向图相对增益 - FSPL - 路径附加损耗"),
            ("formula", "链路余量(dB) = 接收功率 - 接收灵敏度"),
            ("formula", "最大距离：20lg d = Pt + Gt - L - Le + Gr - S - 32.45 - 20lg f"),
            ("body", "判定规则：余量大于 0 判定链路余量充足；余量小于等于 0 判定链路余量不足。"),
            ("body", "环境修正与高级传播的附加损耗 Le 作为路径损耗参与预算；馈线损耗只影响 EIRP，方向图相对增益分别叠加到发、收天线增益。"),

            ("h1", "三、参数说明"),
            ("body", "工作频段：载波中心频率，单位 MHz 或 GHz，必须大于 0；界面会在频段行提示波长 λ。"),
            ("body", "传输距离：收发天线间视距距离，可选 km / m / mi / ft，软件统一换算成 km 后再套入公式；"
                     "1 mi = 1.609344 km，1 ft = 0.3048 m。"),
            ("body", "发射功率：发射机输出功率，默认 dBm，可正可负；切到 W 或 mW 时按 10lg(P/mW) 折成 dBm，"
                     "1 W = 1000 mW = 30 dBm。"),
            ("body", "发射天线增益 / 接收天线增益：单位 dBi，可正可负。"),
            ("body", "馈线及附加总损耗：馈线、接头、避雷器等全部损耗之和，单位 dB，不能为负数；"
                     "可用“工程辅助”的线缆损耗估算一键填入。"),
            ("body", "接收灵敏度：接收机可解调的最小功率，单位 dBm，可正可负。"),

            ("h1", "四、操作方式与快捷键（重要）"),
            ("body", "① 在任一输入框内按 Enter 键，即可直接开始计算；参数区底部也有醒目的“计算”按钮。"),
            ("body", "② 环境修正、传播模型与非对称双向链路改动后，结果会自动刷新，无需再点计算；参数区底部也有自动刷新提示。"),
            ("body", "③ 参数区支持鼠标滚轮上下滚动；在小窗口下按钮固定在底部，不会被挤出可视区。"),
            ("formula", "Enter = 计算（在任一输入框内）　　Ctrl+S = 保存记录　　Ctrl+R = 重置"),
            ("body", "菜单“视图”可切换亮色 / 暗色主题与中文 / English 界面；切换主题或语言不会丢失已填参数。"),

            ("h1", "五、输入校验"),
            ("body", "每个参数单独校验，空输入、字母、中文、多个小数点等非法格式会被拦截，"
                     "对应输入框显示红色边框并在下方给出具体提示，不会进入计算。"),
            ("body", "数值虽合法但明显超出常规工程区间时（例如频率低于 1 MHz、距离超过 1 万 km），"
                     "软件仍允许计算，但会在状态栏提示该结果属于理论极端场景。"),

            ("h1", "六、环境修正（雨衰 / 大气吸收）"),
            ("body", "勾选“启用”后，按所选雨区（或手填降雨率）、极化方式计算雨衰，"
                     "按气温与水汽密度计算氧气 / 水汽吸收，附加损耗叠加到链路预算上，结果自动刷新。"),
            ("formula", "雨衰 γ = k·R^α（k、α 查 ITU-R P.838-3 表 1，频率对数插值、按极化倾角合成）；有效路径 d_eff = d/(1+d/d0)，d0 = 35·e^(−0.015R)"),
            ("formula", "大气吸收：氧气项 + 水汽项，按温压湿线性修正（60 GHz / 22 GHz 吸收峰）"),
            ("body", "雨区下拉会带出该区默认 0.1% 时间降雨率 R0.1；“传播模型”页可填时间百分比 p（0.001%~1%）与站点纬度，"
                     "按 P.530 换算 A_p，并显示降雨可用度 100%−p。该可用度只描述降雨，不等于整链路综合可用度。"),
            ("h2", "高级传播模型（“传播模型”页）"),
            ("body", "单刃峰绕射：输入同一地面基准下的两端挂高、障碍顶高度与障碍位置，采用 4/3 等效地球半径计算净空和 ν，"
                     "再按 ITU-R P.526 的 J(ν) 求绕射损耗；ν=0 时约 6 dB，ν≤−0.78 时近似为 0 dB。"),
            ("formula", "ν = h·sqrt(2(d1+d2)/(λd1d2))　　J(ν) = 6.9 + 20lg[sqrt((ν−0.1)²+1)+ν−0.1]"),
            ("body", "两径地面反射：直射波与一次反射波按场强相干叠加，反射系数 Γ 可取 −1~1；正修正表示损耗，负修正表示相长增益。"
                     "“其他多径衰落裕量”用于额外预留非理想多径损耗，可独立于两径开关使用。"),
            ("body", "实际天线方向图：发射、接收可分别导入 CSV，每行为“离轴角(°), 相对增益(dB)”，至少两点、最多 721 点。"
                     "软件按峰值归一化并线性插值；计算面板增益仍表示主轴增益，离轴角与方向图共同给出相对增益。"),
            ("body", "高级传播设置会随当前结果进入曲线、历史、CSV、.msl 项目与 PDF 报告；曲线在每个距离点重新计算雨衰、绕射和两径修正。"),

            ("h1", "七、非对称双向链路"),
            ("body", "勾选后，A→B 使用面板当前的主参数，B→A 另填 B 站发射功率与 A 站接收灵敏度，"
                     "两个方向各算一次余量，取较差（瓶颈）方向作为判定，结果区同时显示 A→B 与 B→A 两个余量。"),

            ("h1", "八、余量－距离曲线与敏感性微调"),
            ("body", "曲线页以当前参数为基准，绘制余量随距离变化的曲线：横轴为距离（对数刻度），纵轴为余量（dB）。"
                     "橙色虚线为 0 dB 门限，曲线与其交点即理论最大可用距离，界面底部同步给出数值。"),
            ("body", "“敏感性微调”滑块可实时增减发射功率 Δ 与发射增益 Δ，曲线与当前点标注即时重绘，"
                     "用于快速判断“功率再高几 dB 能否覆盖到目标距离”，点“归零”可复位。"),
            ("body", "当前点与最大距离标注会垫底色并偏移到曲线一侧，文字不会被曲线穿过。"),

            ("h1", "九、多方案对比与导出（PNG / PDF）"),
            ("body", "点“加入对比”可把当前方案作为对照曲线留在图上（最多 4 条）；在历史归档选中记录后同样可加入对比，"
                     "参数完全相同的方案不会重复加入；“清空对比”只清对比项，不影响当前结果。"),
            ("body", "“导出 PNG”把曲线页存成图片（非 Windows 平台导出为 PostScript 矢量图）；"
                     "“导出 PDF 报告”（菜单“文件”）生成含参数表、收支明细、结论的 A4 报告（超页自动续页，页脚标注页码与生成时间），"
                     "均使用内置编码，不调用外部程序、不需要第三方库。"),

            ("h1", "十、批量计算与自动总结"),
            ("body", "点预设行右侧的“批量”，选择 CSV 即可逐行预算。支持 7 / 8 / 9 列："
                     "场景名称（可省略）, 频段(MHz), 距离, 发射功率(dBm), 发射增益(dBi), 接收增益(dBi), 损耗(dB), 灵敏度(dBm)，"
                     "末列可再填距离单位 km / m / mi / ft。首行若是文字表头会自动跳过，编码支持 UTF-8 与 GBK；"
                     "每行套用当前环境与高级传播配置，并按该行距离重新计算传播分量。"),
            ("body", "每行独立校验，某行出错只跳过该行；单次最多 2000 行。完成后会弹出“批量结果总结”："
                     "给出成功 / 失败行数、余量最大与最小方案、按余量升序的不足清单，以及提升功率 / 换高增益天线等调整建议。"),

            ("h1", "十一、工程辅助工具"),
            ("body", "抛物面天线增益估算：按口径 D、频率 f、效率 η 计算 G(dBi)，结果可一键填入发射 / 接收增益。"),
            ("formula", "G(dBi) = 10lg( η(πD/λ)² )　　 λ(m) = 299792458 / f(Hz)"),
            ("body", "接收灵敏度估算：按带宽、噪声系数与所需 SNR 估算噪声底与灵敏度，可一键填入接收灵敏度。"),
            ("formula", "N(dBm) ≈ -174 + 10lg B(Hz) + NF　　 S = N + SNR"),
            ("body", "第一菲涅尔区半径：按路径总长、频率与取点位置给出 F1 与 60% 净空参考值。"),
            ("body", "目标余量反算发射功率：以最近一次计算为基准，反算达到目标余量所需的发射功率，可一键填入。"),
            ("body", "线缆损耗估算：选线缆型号（RG 系列、LMR 系列、1/2″~1-5/8″ 馈管等）、填长度与频率，"
                     "按内置对数插值表估算馈线损耗，可一键填入“馈线及附加损耗”。"),
            ("body", "菲涅尔遮挡判定：输入两端挂高与障碍高度，判定第一菲涅尔区是否被遮挡（60% 净空是否被侵入），"
                     "并给出为达到 60% 净空所需额外升塔的高度；障碍高度留空时给出临界遮挡高度。"),
            ("note", "工程辅助各项均为通用工程近似，用于方案初筛；精确选型仍以厂商数据与现场勘测为准。"),

            ("h1", "十二、历史归档与项目文件"),
            ("body", "计算后点“保存记录”写入历史。历史页顶部可输入关键词搜索、按余量筛选（全部 / 仅不足 / 仅充足），"
                     "点表头可按该列升序 / 降序排列；双击某行可把参数（含输入单位、环境、高级传播与双向设置）回填到计算面板。"),
            ("body", "菜单“文件”可把当前参数与对比方案保存为 .msl 项目文件，或载入已有项目，"
                     "便于一个项目多方案存档与分享；“存为预设”可把常用参数存进预设栏（带★标记，右键删除）。"),

            ("h1", "十三、本地文件与运行日志"),
            ("body", "历史记录与运行日志优先保存在程序同目录；目录不可写时自动退回用户数据目录。"
                     "历史为 history.json，日志为 mingshi.log，按“时间 | 操作 | 详情”追加，"
                     "可在“运行日志”页查看、清空或直接打开。日志超过 300 KB 时只保留最近 300 行。"),
            ("body", "主题、语言与自定义预设保存在 settings.json，存储位置与历史记录相同；导出的 CSV 使用 utf-8-sig 编码，Excel 直接打开不乱码。"),

            ("h1", "十四、适用边界与免责"),
            ("warn", "雨衰时间百分比采用 P.530 的 0.001%~1% 区间近似换算，未做逐秒降雨统计与雨高修正；大气吸收为经验拟合。"
                     "绕射仅支持单刃峰，地面反射采用平地面两径模型，未包含复杂地形、多刃峰、粗糙面散射与实测多径时延。"),
            ("warn", "方向图精度取决于用户导入的数据；未导入时按主轴方向计算。"),
            ("warn", "本工具结果仅可作为方案初筛、链路可行性判断的理论参考，"
                     "不可替代现场实测勘测，也不作为工程验收或设备选型的唯一依据。"),
        ]

        text.insert("end", _("%s V%s · 使用说明") % (_(APP_NAME), APP_VERSION) + "\n", "h1")
        for tag, line in blocks:
            # 整篇说明文档在渲染时统一过翻译表：中文模式原样显示，英文模式显示英文版
            text.insert("end", _(line) + "\n", tag)
        text.configure(state="disabled")

    # ---------------- 状态栏 ----------------
    def _build_statusbar(self):
        # 高度交给内容自适应（不再写死 30px），避免高 DPI 缩放下文字被上下裁切
        bar = tk.Frame(self, bg=COLOR_PANEL)
        bar.pack(side="bottom", fill="x")
        tk.Frame(bar, bg=COLOR_LINE, height=1).pack(side="top", fill="x")
        self.status_label = tk.Label(bar, text="", bg=COLOR_PANEL, fg=COLOR_MUTED,
                                     font=FONT_HINT, anchor="w")
        self.status_label.pack(side="left", padx=22, pady=(6, 7))
        tk.Label(bar, text=_("离线运行 · 数据仅存本机"), bg=COLOR_PANEL, fg=COLOR_CYAN_DIM,
                 font=mono_font(8)).pack(side="right", padx=22, pady=(6, 7))

    def _status(self, text, color=None):
        self.status_label.configure(text=text, fg=color or COLOR_MUTED)

    def _on_uncaught_exception(self, exc_type, exc_value, exc_tb):
        """全局未捕获异常兜底：写日志 + 友好提示，避免 tkinter 弹裸 traceback"""
        try:
            import traceback
            detail = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        except Exception:
            detail = "%s: %s" % (exc_type, exc_value)
        try:
            log_write(_("异常"), detail.replace("\n", " | ")[:800])
        except Exception:
            pass
        try:
            messagebox.showerror(
                _("程序异常"),
                _("软件遇到未预期的错误，已记录到运行日志，建议保存当前数据后重启。\n\n%s")
                % exc_value)
        except Exception:
            pass

    # ---------------- 输入框状态 ----------------
    def _set_field_error(self, key, message):
        entry = self.entries[key]
        if message:
            entry.configure(highlightbackground=COLOR_RED, highlightcolor=COLOR_RED)
        else:
            entry.configure(highlightbackground=COLOR_LINE, highlightcolor=COLOR_CYAN)
        self.error_labels[key].configure(text=message, fg=COLOR_RED)

    def _on_focus_in(self, key):
        if not self.error_labels[key].cget("text"):
            self.entries[key].configure(highlightbackground=COLOR_CYAN)

    def _on_focus_out(self, key):
        if not self.error_labels[key].cget("text"):
            self.entries[key].configure(highlightbackground=COLOR_LINE)
        # 失焦即时校验，提前暴露格式问题
        text = self.entries[key].get()
        if text.strip() == "":
            return
        try:
            parse_number(key, text)
        except ParamError as exc:
            self._set_field_error(key, exc.message)
            return
        if key == "dist":
            self._update_dist_hint()
        elif key == "pt":
            self._update_power_hint()

    def _update_dist_hint(self):
        """距离单位不是 km 时，在输入框下方给出换算后的 km 值"""
        unit = self.dist_unit_var.get()
        if unit == "km":
            if not self._dist_hint_shown:
                return
            self._dist_hint_shown = False
            if self.error_labels["dist"].cget("text").startswith("≈"):
                self._set_field_error("dist", "")
            return
        try:
            value = parse_number("dist", self.entries["dist"].get())
        except ParamError:
            return
        km = distance_to_km(value, unit)
        self.error_labels["dist"].configure(
            text=_("≈ %.6g km（按 km 参与计算）") % km, fg=COLOR_MUTED)
        self._dist_hint_shown = True

    def _update_power_hint(self):
        """发射功率选 W / mW 时，在输入框下方给出折算后的 dBm 值"""
        unit = self.pt_unit_var.get()
        if unit == "dBm":
            if not self._pt_hint_shown:
                return
            self._pt_hint_shown = False
            if self.error_labels["pt"].cget("text").startswith("≈"):
                self._set_field_error("pt", "")
            return
        try:
            value = parse_number("pt", self.entries["pt"].get())
        except ParamError:
            return
        if value <= 0:
            self.error_labels["pt"].configure(
                text=_("按 %s 填写时须大于 0") % unit, fg=COLOR_RED)
            self._pt_hint_shown = True
            return
        dbm = power_to_dbm(value, unit)
        self.error_labels["pt"].configure(
            text=_("≈ %.6g dBm（按 dBm 参与计算）") % dbm, fg=COLOR_MUTED)
        self._pt_hint_shown = True

    def _collect_inputs(self):
        return {key: self.entries[key].get() for key in self.entries}

    # ---------------- 计算 ----------------
    def _path_value(self, var, label, low=None, high=None, exclusive_low=False):
        value = self._safe_float(var.get(), None)
        if value is None:
            raise ValueError(_("%s需为有效数字") % label)
        if low is not None and (value <= low if exclusive_low else value < low):
            raise ValueError(_("%s超出有效范围") % label)
        if high is not None and value > high:
            raise ValueError(_("%s超出有效范围") % label)
        return value

    def _path_config(self):
        """读取并校验传播配置；只校验当前启用项，未启用参数可以留待以后填写。"""
        env = {"enable": self.var_env_enable.get(),
               "rain_rate": self._safe_float(self.var_rain_rate.get(), 0.0),
               "pol": self.var_pol.get(),
               "temp": self._safe_float(self.var_temp.get(), 15.0),
               "wvd": self._safe_float(self.var_wvd.get(), 7.5),
               "time_percentage": self._safe_float(self.var_time_percentage.get(), 0.1),
               "latitude": self._safe_float(self.var_latitude.get(), 40.0)}
        if env["enable"]:
            env["rain_rate"] = self._path_value(self.var_rain_rate, _("降雨率"), 0.0, 300.0)
            env["temp"] = self._path_value(self.var_temp, _("气温"), -60.0, 60.0)
            env["wvd"] = self._path_value(self.var_wvd, _("水汽密度"), 0.0, 30.0)
            env["time_percentage"] = self._path_value(
                self.var_time_percentage, _("时间百分比"), 0.001, 1.0)
            env["latitude"] = self._path_value(self.var_latitude, _("站点纬度"), -90.0, 90.0)

        advanced = {
            "enable": self.var_advanced_enable.get(),
            "diffraction": self.var_diffraction.get(),
            "ground": self.var_ground.get(),
            "ha": self._safe_float(self.var_path_ha.get(), 0.0),
            "hb": self._safe_float(self.var_path_hb.get(), 0.0),
            "obstacle_height": self._safe_float(self.var_path_obstacle.get(), 0.0),
            "obstacle_pos": 0.5,
            "reflection": self._safe_float(self.var_reflection.get(), -1.0),
            "fade_margin": self._safe_float(self.var_fade_margin.get(), 0.0),
            "tx_angle": self._safe_float(self.var_tx_angle.get(), 0.0),
            "rx_angle": self._safe_float(self.var_rx_angle.get(), 0.0),
            "tx_pattern": list(self._tx_pattern), "rx_pattern": list(self._rx_pattern),
        }
        if advanced["enable"]:
            advanced["fade_margin"] = self._path_value(
                self.var_fade_margin, _("其他多径衰落裕量"), 0.0, 100.0)
            advanced["tx_angle"] = self._path_value(self.var_tx_angle, _("发射离轴角"), 0.0, 180.0)
            advanced["rx_angle"] = self._path_value(self.var_rx_angle, _("接收离轴角"), 0.0, 180.0)
            if advanced["diffraction"] or advanced["ground"]:
                advanced["ha"] = self._path_value(self.var_path_ha, _("A 站挂高"), 0.0, 5000.0)
                advanced["hb"] = self._path_value(self.var_path_hb, _("B 站挂高"), 0.0, 5000.0)
            if advanced["diffraction"]:
                advanced["obstacle_height"] = self._path_value(
                    self.var_path_obstacle, _("障碍高度"), 0.0, 9000.0)
                advanced["obstacle_pos"] = self._path_value(
                    self.var_path_pos, _("障碍位置"), 0.0, 100.0, exclusive_low=True) / 100.0
                if advanced["obstacle_pos"] >= 1.0:
                    raise ValueError(_("障碍位置须大于 0% 且小于 100%"))
            if advanced["ground"]:
                advanced["reflection"] = self._path_value(
                    self.var_reflection, _("地面反射系数"), -1.0, 1.0)
        return {"env": env, "advanced": advanced}

    def _path_detail(self, result, config):
        parts = []
        env = config.get("env", {})
        advanced = config.get("advanced", {})
        if env.get("enable"):
            parts.append(_("雨衰 %.2f + 大气 %.2f dB（p=%.3g%%，降雨可用度 %.3f%%）")
                         % (result["rain_loss"], result["gas_loss"], env["time_percentage"],
                            result["rain_availability"]))
        if advanced.get("enable"):
            if advanced.get("diffraction"):
                detail = result.get("diffraction_detail") or {}
                parts.append(_("绕射 %.2f dB（ν=%.2f）")
                             % (result["diffraction_loss"], detail.get("nu", 0.0)))
            if advanced.get("ground"):
                parts.append(_("两径修正 %+.2f dB") % result["two_ray_loss"])
            if result["fade_margin"]:
                parts.append(_("多径裕量 %.2f dB") % result["fade_margin"])
            if advanced.get("tx_pattern") or advanced.get("rx_pattern"):
                parts.append(_("方向图增益：发射 %+.2f / 接收 %+.2f dB")
                             % (result["tx_pattern_gain_db"], result["rx_pattern_gain_db"]))
        return _("；").join(parts) if parts else _("未启用传播修正")

    def _update_path_loss_label(self, result):
        if hasattr(self, "env_loss_label"):
            loss = result.get("extra_loss", 0.0)
            color = COLOR_GREEN if loss < 0 else (COLOR_ORANGE if loss > 0 else COLOR_MUTED)
            self.env_loss_label.configure(text="%+.2f dB" % loss, fg=color)

    def _compute_bidir(self, values, extra_loss, path_config):
        """非对称双向：A→B 用当前面板参数，B→A 用 B 站发射功率 / A 站灵敏度。
        具体两方向预算交由 run_budget_bidir 统一计算，避免界面层重复一套公式。"""
        pt_b = self._safe_float(self.var_pt_b.get(), None)
        sens_a = self._safe_float(self.var_sens_a.get(), None)
        if pt_b is None or sens_a is None:
            self._status(_("非对称链路参数无效：B 站发射功率 / A 站灵敏度需为数字"), COLOR_RED)
            return None
        return run_budget_bidir(values["freq"], values["dist"], values["loss"],
                                sens_a, values["pt"], values["gt"], values["gr"],
                                pt_b, values["gt"], values["gr"], values["sens"],
                                extra_loss, path_config=path_config)

    def _safe_float(self, text, default):
        try:
            value = float(text)
        except (TypeError, ValueError):
            return default
        return value if math.isfinite(value) else default

    def _update_freq_hint(self):
        """频率单位切换时，在频段行提示换算后的 MHz 值"""
        key = "freq"
        raw = self.entries[key].get().strip()
        try:
            val = parse_number(key, raw)
        except ParamError:
            return
        unit = self.freq_unit_var.get()
        mhz = freq_to_mhz(val, unit)
        if val > 0:
            self.error_labels[key].configure(
                text="≈ %g MHz · λ %.3f m" % (mhz, wavelength_m(mhz) or 0),
                fg=COLOR_MUTED)
            self._freq_hint_shown = True

    def on_calculate(self, force_log=True):
        if self._calculating:
            return
        self._calculating = True
        try:
            raw = self._collect_inputs()
            values, errors = validate_inputs(raw)

            for key in self.entries:
                self._set_field_error(key, errors.get(key, ""))

            if errors:
                first = next(iter(errors))
                self._status(_("参数校验未通过：%s") % errors[first], COLOR_RED)
                self.entries[first].focus_set()
                self.save_btn.configure(state="disabled")
                return

            # 频率按所选单位换算成 MHz
            freq_input = values["freq"]
            freq_unit = self.freq_unit_var.get()
            values["freq"] = freq_to_mhz(freq_input, freq_unit)

            # 距离按所选单位换算成 km 后参与计算
            dist_input = values["dist"]
            dist_unit = self.dist_unit_var.get()
            values["dist"] = distance_to_km(dist_input, dist_unit)

            # 发射功率若按 W / mW 填写，先折到 dBm；线性功率必须大于 0
            pt_input = values["pt"]
            pt_unit = self.pt_unit_var.get()
            if pt_unit != "dBm":
                if pt_input <= 0:
                    message = _("发射功率按 %s 填写时必须大于 0") % pt_unit
                    self._set_field_error("pt", message)
                    self._status(_("参数校验未通过：%s") % message, COLOR_RED)
                    self.entries["pt"].focus_set()
                    self.save_btn.configure(state="disabled")
                    return
                values["pt"] = power_to_dbm(pt_input, pt_unit)

            # 传播配置随距离计算，避免曲线把当前点的雨衰等损耗当成固定值
            try:
                path_config = self._path_config()
            except ValueError as exc:
                self._status(_("传播参数无效：%s") % exc, COLOR_RED)
                self.save_btn.configure(state="disabled")
                return

            if self.var_bidir.get():
                bidir = self._compute_bidir(values, 0.0, path_config)
                if bidir is None:
                    return
                self._bidir_result = bidir
                result = bidir["ab"]                 # 主面板仍展示 A→B
                display_margin = bidir["worst_margin"]
            else:
                self._bidir_result = None
                result = run_budget(values["freq"], values["dist"], values["pt"],
                                    values["gt"], values["gr"], values["loss"],
                                    values["sens"], path_config=path_config)
                display_margin = result["margin"]

            extra_loss = result["extra_loss"]
            extra_detail = self._path_detail(result, path_config)
            self._update_path_loss_label(result)
            self._last_result = {"values": values, "result": result,
                                 "dist_input": dist_input, "dist_unit": dist_unit,
                                 "pt_input": pt_input, "pt_unit": pt_unit,
                                 "freq_input": freq_input, "freq_unit": freq_unit,
                                 "path_config": path_config,
                                 "extra_loss": extra_loss, "extra_detail": extra_detail}
            self._show_result(result)
            self._update_power_hint()
            self._update_freq_hint()
            dist_note = "" if dist_unit == "km" else _("（输入 %g %s）") % (dist_input, dist_unit)
            pt_note = "" if pt_unit == "dBm" else _("（输入 %g %s）") % (pt_input, pt_unit)
            freq_note = "" if freq_unit == "MHz" else _("（输入 %g %s）") % (freq_input, freq_unit)
            bidir_note = (_(" [双向 A→B %.2f / B→A %.2f]")
                          % (bidir["ab"]["margin"], bidir["ba"]["margin"])
                          if self._bidir_result else "")
            if force_log:
                self._log("计算", _("f=%gMHz%s d=%gkm%s Pt=%gdBm%s Gt=%gdBi Gr=%gdBi L=%gdB"
                                    " S=%gdBm 环境+%.2fdB → 余量%+.2f dB%s，%s")
                          % (values["freq"], freq_note, values["dist"], dist_note, values["pt"],
                             pt_note, values["gt"], values["gr"], values["loss"], values["sens"],
                             extra_loss, display_margin, bidir_note,
                             _(self._bidir_result["verdict"] if self._bidir_result else result["verdict"])))

            extreme = check_extreme(values)
            verdict_text = self._bidir_result["verdict"] if self._bidir_result else result["verdict"]
            if extreme:
                self._status(extreme, COLOR_ORANGE)
            elif display_margin > 0:
                self._status(_("计算完成：%s，余量 %.2f dB") % (_(verdict_text), display_margin),
                             COLOR_GREEN)
            else:
                self._status(_("计算完成：%s，余量 %.2f dB") % (_(verdict_text), display_margin),
                             COLOR_ORANGE)

            self.save_btn.configure(state="normal")
            self.copy_btn.configure(state="normal")
            self.save_hint.configure(text=_("已计算完成，可保存至历史归档"))
        finally:
            self._calculating = False

    def _show_result(self, result):
        if self._bidir_result:
            display = self._bidir_result["worst_margin"]
            verdict = self._bidir_result["verdict"]
            bidir_text = "A→B %.1f / B→A %.1f" % (self._bidir_result["ab"]["margin"],
                                                  self._bidir_result["ba"]["margin"])
        else:
            display = result["margin"]
            verdict = result["verdict"]
            bidir_text = ""
        ok = display > 0
        color = COLOR_GREEN if ok else COLOR_ORANGE
        self.verdict_label.configure(text=_(verdict), fg=color)
        self.margin_label.configure(text=_("余量 %+.2f dB") % display, fg=color)
        if hasattr(self, "bidir_label"):
            self.bidir_label.configure(text=bidir_text, fg=color)

        for key in ("fspl", "eirp", "pr", "margin"):
            label = self.card_values[key]
            val = display if key == "margin" else result[key]
            text = "%+.2f" % val if key in ("eirp", "pr", "margin") else "%.2f" % val
            label.configure(text=text, fg=color if key == "margin" else COLOR_TEXT)

        lam = wavelength_m(self._last_result["values"]["freq"])
        if hasattr(self, "wavelength_label"):
            self.wavelength_label.configure(text="λ %.3f m" % lam if lam else "", fg=COLOR_MUTED)

        self._render_detail(result)
        self._draw_chart()
        self._update_chart_info()

    def _render_detail(self, result):
        values = self._last_result["values"]
        ok = (self._bidir_result["worst_margin"] if self._bidir_result else result["margin"]) > 0
        ba_margin = self._bidir_result["ba"]["margin"] if self._bidir_result else None

        items = [
            ("pt", values["pt"]),
            ("gt", values["gt"]),
            ("loss", values["loss"]),
            ("extra", result.get("extra_loss", 0.0)),
            ("eirp", result["eirp"]),
            ("fspl", result["fspl"]),
            ("gr", values["gr"]),
            ("pr", result["pr"]),
            ("sens", values["sens"]),
            ("margin", result["margin"]),
            ("margin_ba", ba_margin),
        ]

        for key, value in items:
            if key not in self.detail_labels:
                continue
            if value is None:
                self.detail_labels[key].configure(text="—", fg=COLOR_MUTED)
                continue
            sign = self.detail_sign.get(key, "")
            if sign == "-":
                text = ("-%.2f" % value) if value >= 0 else ("+%.2f" % abs(value))
                color = COLOR_GREEN if value < 0 else (COLOR_ORANGE if value else COLOR_MUTED)
            elif sign == "+" and value >= 0:
                text = "+%.2f" % value
                color = COLOR_GREEN
            elif sign == "+" and value < 0:
                text = "%.2f" % value
                color = COLOR_ORANGE
            else:
                text = "%.2f" % value
                color = COLOR_TEXT
            if key == "margin":
                color = COLOR_GREEN if ok else COLOR_ORANGE
            if key == "margin_ba":
                color = COLOR_GREEN if (ba_margin or 0) > 0 else COLOR_ORANGE
            self.detail_labels[key].configure(text=text, fg=color)

        verdict = self._bidir_result["verdict"] if self._bidir_result else result["verdict"]
        self.ledger_verdict.configure(
            text=_(verdict), fg=COLOR_GREEN if ok else COLOR_ORANGE)

    # ---------------- 重置 ----------------
    def _enable_undo(self, entry):
        """轻量撤销：记住聚焦前的值，Ctrl+Z 在「当前值 / 上次值」之间恢复。

        Tk 8.6 的 Entry 没有原生 undo，这里用最小状态实现常用的一步回退。
        """
        state = {"value": entry.get()}

        def _remember(_event=None):
            state["value"] = entry.get()

        def _undo(_event=None):
            current = entry.get()
            if current != state["value"]:
                entry.delete(0, "end")
                entry.insert(0, state["value"])
                state["value"] = current
            return "break"

        entry.bind("<FocusIn>", _remember, add="+")
        entry.bind("<Control-z>", _undo)

    def on_reset(self):
        if not messagebox.askyesno(_("确认重置"),
                                   _("将清空全部参数、环境修正、高级传播与双向设置，确定继续？")):
            return
        self._reset_inputs()

    def _reset_inputs(self):
        """清空全部输入（不含确认对话框），供重置按钮与历史回填复用"""
        for key, entry in self.entries.items():
            entry.configure(state="normal")
            entry.delete(0, "end")
            self._set_field_error(key, "")
        self.name_entry.delete(0, "end")
        self.dist_unit_var.set("km")
        self._dist_hint_shown = False
        self.pt_unit_var.set("dBm")
        self._pt_hint_shown = False
        self.freq_unit_var.set("MHz")
        self._freq_hint_shown = False
        self._apply_env_bidir({}, {})
        self._apply_advanced({})
        self.var_sens_pt.set(0.0)
        self.var_sens_gt.set(0.0)
        self._bidir_result = None
        for attr in ("bidir_label", "wavelength_label", "env_loss_label"):
            if hasattr(self, attr):
                getattr(self, attr).configure(text="", fg=COLOR_MUTED)
        self.verdict_label.configure(text=_("待计算"), fg=COLOR_MUTED)
        self.margin_label.configure(text="", fg=COLOR_MUTED)
        for label in self.card_values.values():
            label.configure(text="—", fg=COLOR_TEXT)
        for label in self.detail_labels.values():
            label.configure(text="—", fg=COLOR_TEXT)
        self.ledger_verdict.configure(text="—", fg=COLOR_MUTED)

        self.save_btn.configure(state="disabled")
        self.copy_btn.configure(state="disabled")
        self.save_hint.configure(text=_("计算后可保存至历史归档"))
        self._last_result = None
        self._draw_chart()
        self._update_chart_info()
        self._status(_("已重置，可重新录入参数"), COLOR_MUTED)
        next(iter(self.entries.values())).focus_set()

    # ---------------- 预设与复制 ----------------
    def on_preset(self, preset_values, preset_name, label, units=None):
        """套用预设并恢复其输入单位；内置预设默认 km / dBm / MHz。"""
        self._reset_inputs()
        for key, value in preset_values.items():
            if key not in self.entries:
                continue
            entry = self.entries[key]
            entry.delete(0, "end")
            entry.insert(0, "%g" % value)
        self.name_entry.delete(0, "end")
        self.name_entry.insert(0, _(preset_name))
        units = units if isinstance(units, dict) else {}
        dist_unit = units.get("dist", "km")
        pt_unit = units.get("pt", "dBm")
        freq_unit = units.get("freq", "MHz")
        self.dist_unit_var.set(dist_unit if dist_unit in DIST_UNIT_MAP else "km")
        self.pt_unit_var.set(pt_unit if pt_unit in POWER_UNIT_MAP else "dBm")
        self.freq_unit_var.set(freq_unit if freq_unit in FREQ_UNIT_MAP else "MHz")
        self._update_dist_hint()
        self._update_power_hint()
        self._update_freq_hint()
        self._status(_("已套用预设“%s”，可直接点击计算") % _(label), COLOR_CYAN_DIM)

    def on_copy_result(self):
        if not self._last_result:
            messagebox.showinfo(_("提示"), _("请先完成一次计算再复制。"))
            return
        v = self._last_result["values"]
        r = self._last_result["result"]
        name = self.name_entry.get().strip() or _("未命名场景")
        unit = self._last_result.get("dist_unit", "km")
        dist_input = self._last_result.get("dist_input", v["dist"])
        if unit == "km":
            dist_line = _("工作频段：%g MHz　　传输距离：%g km") % (v["freq"], v["dist"])
        else:
            dist_line = (_("工作频段：%g MHz　　传输距离：%g %s（= %g km）")
                         % (v["freq"], dist_input, unit, v["dist"]))
        lines = [
            _("【%s V%s】") % (_(APP_NAME), APP_VERSION),
            _("场景：%s　　%s") % (name, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
            dist_line,
        ]
        pt_unit = self._last_result.get("pt_unit", "dBm")
        pt_input = self._last_result.get("pt_input", v["pt"])
        if pt_unit == "dBm":
            lines.append(_("发射功率：%g dBm　　发射增益：%g dBi　　接收增益：%g dBi")
                         % (v["pt"], v["gt"], v["gr"]))
        else:
            lines.append(_("发射功率：%g %s（= %g dBm）　　发射增益：%g dBi　　接收增益：%g dBi")
                         % (pt_input, pt_unit, v["pt"], v["gt"], v["gr"]))
        verdict = self._bidir_result["verdict"] if self._bidir_result else r["verdict"]
        lines += [
            _("馈线及附加损耗：%g dB　　接收灵敏度：%g dBm") % (v["loss"], v["sens"]),
            _("自由空间损耗：%.2f dB　　EIRP：%.2f dBm") % (r["fspl"], r["eirp"]),
        ]
        if self._bidir_result:
            lines.append(_("A→B：接收功率 %.2f dBm　　链路余量 %+.2f dB")
                         % (r["pr"], r["margin"]))
            ba = self._bidir_result["ba"]
            lines.append(_("B→A：接收功率 %.2f dBm　　链路余量 %+.2f dB")
                         % (ba["pr"], ba["margin"]))
        else:
            lines.append(_("接收功率：%.2f dBm　　链路余量：%+.2f dB") % (r["pr"], r["margin"]))
        config = self._last_result.get("path_config") or {}
        if config.get("env", {}).get("enable") or config.get("advanced", {}).get("enable"):
            lines.append(_("传播修正：%s") % self._last_result.get("extra_detail", ""))
        lines.append(_("判定：%s") % _(verdict))
        self.clipboard_clear()
        self.clipboard_append("\n".join(lines))
        self.update()
        self._status(_("结果已复制到剪贴板，可直接粘贴到报告或聊天窗口"), COLOR_GREEN)

    # ---------------- 保存 ----------------
    def on_save(self):
        if not self._last_result:
            messagebox.showinfo(_("提示"), _("请先完成一次计算再保存。"))
            return
        name = self.name_entry.get().strip()
        if not name:
            name = _("未命名场景")
        if len(name) > 40:
            name = name[:40]

        record = make_record(name, self._last_result["values"], self._last_result["result"],
                             self._last_result.get("dist_input"),
                             self._last_result.get("dist_unit", "km"),
                             self._last_result.get("pt_input"),
                             self._last_result.get("pt_unit", "dBm"),
                             self._last_result.get("freq_input"),
                             self._last_result.get("freq_unit", "MHz"),
                             self._env_snapshot(), self._bidir_snapshot(),
                             self._advanced_snapshot())
        if self._bidir_result:
            record["margin_ab"] = round(self._bidir_result["ab"]["margin"], 4)
            record["margin_ba"] = round(self._bidir_result["ba"]["margin"], 4)
            record["margin"] = round(self._bidir_result["worst_margin"], 4)
            record["verdict"] = self._bidir_result["verdict"]
        try:
            records = history_update(lambda items: items + [record])
        except OSError as exc:
            messagebox.showerror(_("保存失败"),
                                 _("写入历史文件失败，请检查程序目录是否可写。\n\n%s") % exc)
            self._status(_("保存失败：历史文件不可写"), COLOR_RED)
            return

        self._records = records
        self._refresh_history_view()
        self.save_btn.configure(state="disabled")
        self.save_hint.configure(text=_("已保存：%s") % record["time"])
        self._log("保存", _("场景=%s，记录时间=%s，余量%+.2f dB")
                  % (name, record["time"], record["margin"]))
        self._status(_("已保存记录“%s”，当前共 %d 条") % (name, len(records)), COLOR_GREEN)

    # ---------------- 历史视图 ----------------
    def _refresh_history_view(self):
        for item in self.tree.get_children():
            self.tree.delete(item)
        # 搜索（名称 / 时间，不区分大小写）+ 筛选（余量充足与否）
        query = self._hist_search.get().strip().lower()
        fval = hist_filter_key(self._hist_filter.get())
        filtered = []
        for idx, rec in enumerate(self._records):
            if query:
                hay = ("%s %s" % (rec.get("name", ""), rec.get("time", ""))).lower()
                if query not in hay:
                    continue
            margin = rec.get("margin")
            if fval == HIST_FILTERS[1]:
                if margin is None or margin > 0:
                    continue
            elif fval == HIST_FILTERS[2]:
                if margin is None or margin <= 0:
                    continue
            filtered.append((idx, rec))
        # 按所选列排序（数值列按大小，文本列按字典序）；同列再次点击切换升降序
        numeric = {"freq", "dist", "pt", "gt", "gr", "loss", "sens",
                   "fspl", "eirp", "pr", "margin"}
        col = self._sort_col
        def sort_key(pair):
            v = pair[1].get(col)
            if col in numeric:
                try:
                    return (0, float(v))
                except (TypeError, ValueError):
                    return (1, 0.0)
            return (0, str(v or ""))
        filtered.sort(key=sort_key, reverse=self._sort_rev)
        for idx, rec in filtered[:HIST_RENDER_LIMIT]:
            self.tree.insert("", "end", iid=str(idx), values=(
                rec.get("time", ""), rec.get("name", ""),
                self._num(rec.get("freq")), self._dist_text(rec),
                self._power_text(rec), self._num(rec.get("gt")),
                self._num(rec.get("gr")), self._num(rec.get("loss")),
                self._num(rec.get("sens")), self._num(rec.get("fspl")),
                self._num(rec.get("eirp")), self._num(rec.get("pr")),
                self._num(rec.get("margin")), _(rec.get("verdict", "")),
            ))
        total = len(self._records)
        shown = len(filtered)
        suffix = "" if shown == total else _("，当前显示 %d 条") % shown
        if shown > HIST_RENDER_LIMIT:
            suffix += _("（仅渲染前 %d 条，可用搜索缩小范围）") % HIST_RENDER_LIMIT
        self.count_label.configure(
            text=_("共 %d 条%s　（双击回填；选中可加入对比；点表头排序）") % (total, suffix))
        if not self._records:
            self.empty_hint.configure(text=_("暂无归档记录，计算后点击“保存记录”即可留存"))
            self.empty_hint.grid()
        elif shown == 0:
            self.empty_hint.configure(text=_("没有符合当前搜索 / 筛选条件的记录"))
            self.empty_hint.grid()
        else:
            self.empty_hint.grid_remove()

    def _on_sort(self, col):
        """点击表头排序：同列切换升降序，换列默认升序"""
        if self._sort_col == col:
            self._sort_rev = not self._sort_rev
        else:
            self._sort_col = col
            self._sort_rev = False
        self._refresh_history_view()

    @staticmethod
    def _num(value):
        if value is None or value == "":
            return ""
        try:
            return "%.2f" % float(value)
        except (TypeError, ValueError):
            return str(value)

    @staticmethod
    def _dist_text(rec):
        """归档表格里的距离：优先显示用户输入值与单位，老记录按 km 显示"""
        unit = rec.get("dist_unit") or "km"
        value = rec.get("dist_input")
        if value is None:
            value = rec.get("dist")
        if value is None:
            return ""
        try:
            return "%g %s" % (float(value), unit)
        except (TypeError, ValueError):
            return "%s %s" % (value, unit)

    @staticmethod
    def _power_text(rec):
        """归档表格里的功率：有输入单位就原样显示，老记录按 dBm"""
        unit = rec.get("pt_unit") or "dBm"
        value = rec.get("pt_input")
        if value is None:
            value = rec.get("pt")
        if value is None:
            return ""
        try:
            return "%g %s" % (float(value), unit)
        except (TypeError, ValueError):
            return "%s %s" % (value, unit)

    def on_refresh(self):
        self._records = load_history()
        self._refresh_history_view()
        self._status(_("已刷新归档，共 %d 条记录") % len(self._records), COLOR_MUTED)

    def on_delete(self):
        selection = self.tree.selection()
        if not selection:
            messagebox.showinfo(_("提示"), _("请先在列表中选中要删除的记录。"))
            return
        if not messagebox.askyesno(_("确认删除"), _("确定删除选中的 %d 条记录？删除后不可恢复。")
                                   % len(selection)):
            return
        indexes = {int(iid) for iid in selection}
        try:
            records = history_update(
                lambda items: [r for i, r in enumerate(items) if i not in indexes])
        except OSError as exc:
            messagebox.showerror(_("删除失败"), _("历史文件写入失败。\n\n%s") % exc)
            return
        self._records = records
        self._refresh_history_view()
        self._log("删除", _("删除 %d 条记录，剩余 %d 条") % (len(indexes), len(records)))
        self._status(_("已删除 %d 条记录，剩余 %d 条") % (len(indexes), len(records)), COLOR_ORANGE)

    def on_export_csv(self):
        records = load_history()
        if not records:
            messagebox.showinfo(_("提示"), _("当前没有可导出的记录。"))
            self._status(_("导出中止：暂无归档记录"), COLOR_ORANGE)
            return
        default_name = _("链路预算记录_%s.csv") % datetime.now().strftime("%Y%m%d_%H%M")
        path = filedialog.asksaveasfilename(
            title=_("导出历史记录"), defaultextension=".csv",
            initialfile=default_name,
            filetypes=[(_("CSV 文件"), "*.csv"), (_("全部文件"), "*.*")])
        if not path:
            self._status(_("已取消导出"), COLOR_MUTED)
            return
        try:
            count = export_csv(path, records)
        except PermissionError:
            messagebox.showerror(_("导出失败"),
                                 _("目标文件正被其他程序占用（例如已在 Excel 中打开），"
                                   "请关闭后重试，或另选保存位置。"))
            self._log("导出", _("失败：文件被占用或无写入权限"))
            self._status(_("导出失败：文件被占用或无写入权限"), COLOR_RED)
            return
        except OSError as exc:
            messagebox.showerror(_("导出失败"), _("写入文件时出错。\n\n%s") % exc)
            self._log("导出", _("失败：%s") % exc)
            self._status(_("导出失败：%s") % exc, COLOR_RED)
            return
        self._log("导出", _("导出 %d 条记录 → %s") % (count, os.path.basename(path)))
        self._status(_("已导出 %d 条记录到 %s") % (count, os.path.basename(path)), COLOR_GREEN)
        messagebox.showinfo(_("导出完成"), _("已导出 %d 条记录：\n%s") % (count, path))

    # ---------------- 批量计算 ----------------
    def on_batch(self):
        """读入 CSV 逐行预算，结果另存 CSV；可选把成功行写入历史归档"""
        source = filedialog.askopenfilename(
            title=_("选择批量参数 CSV"),
            filetypes=[(_("CSV / 文本文件"), "*.csv *.txt"), (_("全部文件"), "*.*")])
        if not source:
            self._status(_("已取消批量计算"), COLOR_MUTED)
            return

        try:
            path_config = self._path_config()
        except ValueError as exc:
            messagebox.showerror(_("批量计算失败"), _("传播参数无效：%s") % exc)
            return
        try:
            records, errors = batch_calculate(source, path_config=path_config)
        except (OSError, ValueError) as exc:
            messagebox.showerror(_("批量计算失败"), _("无法读取文件。\n\n%s") % exc)
            self._log("批量", _("失败：%s") % exc)
            self._status(_("批量计算失败：%s") % exc, COLOR_RED)
            return

        if not records:
            detail = "\n".join(_("第 %d 行：%s") % item for item in errors[:6])
            messagebox.showerror(_("批量计算失败"),
                                 _("没有可用的数据行。\n\n%s\n\n列序：场景名称, 频段(MHz), 距离, "
                                   "发射功率(dBm), 发射增益(dBi), 接收增益(dBi), 损耗(dB), "
                                   "灵敏度(dBm)，末列可选填距离单位(km/m/mi/ft)，不填按 km")
                                 % detail)
            self._log("批量", _("失败：%d 行全部无效") % len(errors))
            self._status(_("批量计算失败：没有可用数据行"), COLOR_RED)
            return

        default_name = _("链路预算批量结果_%s.csv") % datetime.now().strftime("%Y%m%d_%H%M")
        target = filedialog.asksaveasfilename(
            title=_("保存批量计算结果"), defaultextension=".csv",
            initialfile=default_name,
            filetypes=[(_("CSV 文件"), "*.csv"), (_("全部文件"), "*.*")])
        if not target:
            self._status(_("已取消保存，批量结果未写出"), COLOR_MUTED)
            return

        try:
            count = export_csv(target, records)
        except PermissionError:
            messagebox.showerror(_("保存失败"), _("目标文件正被占用，请关闭后重试或另选位置。"))
            self._log("批量", _("失败：结果文件被占用"))
            self._status(_("批量结果保存失败：文件被占用"), COLOR_RED)
            return
        except OSError as exc:
            messagebox.showerror(_("保存失败"), _("写入结果文件失败。\n\n%s") % exc)
            self._log("批量", _("失败：%s") % exc)
            self._status(_("批量结果保存失败：%s") % exc, COLOR_RED)
            return

        self._log("批量", _("读入 %d 行，成功 %d 行，失败 %d 行 → %s")
                  % (len(records) + len(errors), count, len(errors), os.path.basename(target)))

        # 弹自动总结窗：最优 / 不足 / 排序 / 调整建议，让批量结果辅助决策
        self.show_batch_summary(records, errors)

        summary = [_("成功 %d 行，失败 %d 行。") % (count, len(errors)),
                   _("结果已保存："), target]
        if (path_config.get("env", {}).get("enable")
                or path_config.get("advanced", {}).get("enable")):
            summary.append(_("已套用当前环境与高级传播配置。"))
        if errors:
            summary.append("")
            summary.append(_("前几条失败原因："))
            summary.extend(_("第 %d 行：%s") % item for item in errors[:5])
            if len(errors) > 5:
                summary.append(_("……其余 %d 条见状态栏与运行日志") % (len(errors) - 5))

        if messagebox.askyesno(_("批量计算完成"),
                               "\n".join(summary)
                               + _("\n\n是否把成功的 %d 条写入历史归档？") % count):
            try:
                history = history_update(lambda items: items + records)
            except OSError as exc:
                messagebox.showerror(_("写入归档失败"), _("历史文件不可写。\n\n%s") % exc)
                self._status(_("批量结果已存 CSV，但写入归档失败"), COLOR_ORANGE)
                return
            self._records = history
            self._refresh_history_view()
            self._log("保存", _("批量写入归档 %d 条，当前共 %d 条") % (count, len(history)))

        if errors:
            self._status(_("批量完成：成功 %d 行，失败 %d 行，结果见 %s")
                         % (count, len(errors), os.path.basename(target)), COLOR_ORANGE)
        else:
            self._status(_("批量完成：%d 行全部成功，结果见 %s")
                         % (count, os.path.basename(target)), COLOR_GREEN)

    # ---------------- 环境 / 双向 交互 ----------------
    def _schedule_auto_refresh(self, *_args):
        """环境修正 / 双向链路参数变化后去抖触发一次重算，让结果自动刷新。"""
        self._update_availability_label()
        if not self._ui_ready or self._last_result is None:
            return
        if self._auto_job is not None:
            try:
                self.after_cancel(self._auto_job)
            except Exception:
                pass
        self._auto_job = self.after(400, self._auto_refresh_now)

    def _auto_refresh_now(self):
        self._auto_job = None
        if not self._ui_ready or self._last_result is None:
            return
        # 双向模式下若 B 站功率 / A 站灵敏度尚未填好，先不重算，避免弹红
        if self.var_bidir.get():
            try:
                float(self.var_pt_b.get())
                float(self.var_sens_a.get())
            except ValueError:
                return
        self.on_calculate(force_log=False)

    def _on_rain_zone(self, event=None):
        zone = rain_zone_key(self.var_rain_zone.get())
        if zone in RAIN_ZONE_MAP:
            self.var_rain_rate.set("%g" % RAIN_ZONE_MAP[zone])

    # ---------------- 自定义预设 ----------------
    def on_save_preset(self):
        name = simpledialog.askstring(_("存为预设"), _("请输入预设名称："), parent=self)
        if not name or not name.strip():
            return
        name = name.strip()[:30]
        values = {}
        for k, e in self.entries.items():
            v = e.get().strip()
            if v == "":
                messagebox.showwarning(_("存为预设"), _("请先填好全部参数再存为预设。"), parent=self)
                return
            try:
                values[k] = parse_number(k, v)
            except ParamError as exc:
                messagebox.showwarning(_("存为预设"), exc.message, parent=self)
                return
        if self.pt_unit_var.get() != "dBm" and values["pt"] <= 0:
            messagebox.showwarning(
                _("存为预设"), _("发射功率按 %s 填写时必须大于 0") % self.pt_unit_var.get(), parent=self)
            return
        units = {"dist": self.dist_unit_var.get(), "pt": self.pt_unit_var.get(),
                 "freq": self.freq_unit_var.get()}
        self._custom_presets.append({"name": name, "values": values, "units": units})
        self._settings["custom_presets"] = self._custom_presets
        save_settings(self._settings)
        self._rebuild_preset_bar()
        self._status(_("已保存预设：%s") % name, COLOR_GREEN)

    def on_delete_preset(self, idx):
        if not (0 <= idx < len(self._custom_presets)):
            return
        name = self._custom_presets[idx]["name"]
        if not messagebox.askyesno(_("删除预设"), _("确认删除预设「%s」？") % name, parent=self):
            return
        del self._custom_presets[idx]
        self._settings["custom_presets"] = self._custom_presets
        save_settings(self._settings)
        self._rebuild_preset_bar()

    def _build_preset_bar_content(self, parent):
        """渲染预设栏内容：内置预设 + 用户自定义预设（右键删除）+ 批量按钮。
        与 _rebuild_preset_bar 配合，保存/删除预设后原地重建而不重建整页。"""
        # 预设按钮单独占一行、「批量」按钮另起一行右对齐：
        # 英文预设名更长，同一行会被挤到裁字，分两行后两种语言都不会截断
        preset_row = tk.Frame(parent, bg=COLOR_PANEL)
        preset_row.grid(row=0, column=0, sticky="w")
        batch_row = tk.Frame(parent, bg=COLOR_PANEL)
        batch_row.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        tk.Label(preset_row, text=_("预设"), bg=COLOR_PANEL, fg=COLOR_MUTED,
                 font=ui_font(9)).pack(side="left", padx=(0, 6))
        # 内置预设
        for label, preset_values, preset_name in PRESETS:
            btn = tk.Button(preset_row, text=_(label), bg=COLOR_FIELD, fg=COLOR_CYAN_DIM,
                            relief="flat",
                            font=ui_font(9), activebackground=COLOR_SEL,
                            activeforeground=COLOR_CYAN_DIM, cursor="hand2", padx=7, pady=2,
                            command=lambda v=preset_values, n=preset_name, t=label:
                            self.on_preset(v, n, t))
            btn.pack(side="left", padx=(0, 5))
        # 用户自定义预设：左键套用，右键删除（带 ★ 标记与删除提示）
        for idx, item in enumerate(self._custom_presets):
            name = str(item.get("name", _("预设%d") % (idx + 1)))
            btn = tk.Button(preset_row, text="★" + name, bg=COLOR_FIELD, fg=COLOR_GREEN,
                            relief="flat",
                            font=ui_font(9), activebackground=COLOR_SEL,
                            activeforeground=COLOR_GREEN, cursor="hand2", padx=7, pady=2)
            btn.configure(command=lambda v=item.get("values", {}), n=name, t=name,
                                         u=item.get("units", {}): self.on_preset(v, n, t, u))
            btn.bind("<Button-3>", lambda e, i=idx: self.on_delete_preset(i))
            btn.pack(side="left", padx=(0, 5))
        tk.Button(batch_row, text=_("批量"), bg=COLOR_FIELD, fg=COLOR_ORANGE, relief="flat",
                  font=ui_font(9), activebackground=COLOR_SEL,
                  activeforeground=COLOR_ORANGE, cursor="hand2", padx=7, pady=2,
                  command=self.on_batch).pack(side="right")

    def _rebuild_preset_bar(self):
        if not hasattr(self, "preset_bar") or not self.preset_bar.winfo_exists():
            return
        for w in self.preset_bar.winfo_children():
            w.destroy()
        self._build_preset_bar_content(self.preset_bar)

    # ---------------- 主题 / 语言 ----------------
    def on_switch_theme(self, name):
        if THEME == name:
            return
        set_theme(name)
        self._settings["theme"] = name
        save_settings(self._settings)
        self._rebuild_ui()

    def on_switch_lang(self, lang):
        if LANG == lang:
            return
        set_lang(lang)
        self._settings["lang"] = lang
        save_settings(self._settings)
        self.title("%s V%s" % (_(APP_NAME), APP_VERSION))
        self._rebuild_ui()

    def on_about(self):
        messagebox.showinfo(
            _("关于"),
            _("%s V%s\n\n%s\n\n纯标准库，离线运行，数据仅存本机。")
            % (_(APP_NAME), APP_VERSION, _("无线链路预算 · 传播与可用度估算工具")),
            parent=self)

    # ---------------- 项目文件 (.msl) ----------------
    def on_save_project(self):
        if not self._last_result:
            messagebox.showinfo(_("保存项目"), _("请先计算一次，再保存项目文件。"), parent=self)
            return
        target = filedialog.asksaveasfilename(
            defaultextension=".msl",
            filetypes=[(_("鸣矢项目"), "*.msl"), ("JSON", "*.json")],
            title=_("保存项目文件"))
        if not target:
            return
        try:
            with open(target, "w", encoding="utf-8") as fp:
                json.dump(self._project_data(), fp, ensure_ascii=False, indent=2)
            self._status(_("项目已保存：%s") % os.path.basename(target), COLOR_GREEN)
        except OSError as exc:
            messagebox.showerror(_("保存失败"), str(exc), parent=self)

    def on_load_project(self):
        target = filedialog.askopenfilename(
            filetypes=[(_("鸣矢项目"), "*.msl"), ("JSON", "*.json"), (_("全部"), "*.*")],
            title=_("载入项目文件"))
        if not target:
            return
        try:
            with open(target, "r", encoding="utf-8") as fp:
                data = json.load(fp)
        except (OSError, ValueError) as exc:
            messagebox.showerror(_("载入失败"), str(exc), parent=self)
            return
        try:
            self._apply_project_data(data)
        except (ValueError, TypeError) as exc:
            messagebox.showerror(_("载入失败"), str(exc), parent=self)
            return
        self.notebook.select(self.tab_calc)
        self._last_result = None
        self._bidir_result = None
        self.save_btn.configure(state="disabled")
        self.copy_btn.configure(state="disabled")
        self.on_calculate()
        if self._last_result:
            self._status(_("已载入项目：%s") % os.path.basename(target), COLOR_GREEN)
        else:
            self._status(_("项目已载入，但请修正标红参数后重新计算"), COLOR_ORANGE)

    def _env_snapshot(self):
        return {"enable": self.var_env_enable.get(),
                "rain_zone": rain_zone_key(self.var_rain_zone.get()),
                "rain_rate": self.var_rain_rate.get(),
                "pol": self.var_pol.get(),
                "temp": self.var_temp.get(),
                "wvd": self.var_wvd.get(),
                "time_percentage": self.var_time_percentage.get(),
                "latitude": self.var_latitude.get()}

    def _bidir_snapshot(self):
        return {"enable": self.var_bidir.get(),
                "pt_b": self.var_pt_b.get(),
                "sens_a": self.var_sens_a.get()}

    def _apply_env_bidir(self, env, bd):
        """恢复环境修正与双向设置；非法数值回落到默认值，避免坏文件污染界面"""
        env = env if isinstance(env, dict) else {}
        self.var_env_enable.set(bool(env.get("enable", False)))
        self.var_rain_zone.set(_(rain_zone_key(env.get("rain_zone", "华北"))))
        rate = self._safe_float(env.get("rain_rate"), None)
        self.var_rain_rate.set("%g" % rate if rate is not None else "28")
        pol = env.get("pol")
        self.var_pol.set(pol if pol in RAIN_TILT_DEG else "circular")
        temp = self._safe_float(env.get("temp"), None)
        self.var_temp.set("%g" % temp if temp is not None else "15")
        wvd = self._safe_float(env.get("wvd"), None)
        self.var_wvd.set("%g" % wvd if wvd is not None else "7.5")
        percentage = self._safe_float(env.get("time_percentage"), None)
        if percentage is None or not 0.001 <= percentage <= 1.0:
            percentage = 0.1
        self.var_time_percentage.set("%g" % percentage)
        latitude = self._safe_float(env.get("latitude"), None)
        if latitude is None or not -90 <= latitude <= 90:
            latitude = 40.0
        self.var_latitude.set("%g" % latitude)
        bd = bd if isinstance(bd, dict) else {}
        self.var_bidir.set(bool(bd.get("enable", False)))
        pt_b = self._safe_float(bd.get("pt_b"), None)
        self.var_pt_b.set("%g" % pt_b if pt_b is not None else "20")
        sens_a = self._safe_float(bd.get("sens_a"), None)
        self.var_sens_a.set("%g" % sens_a if sens_a is not None else "-95")

    def _advanced_snapshot(self):
        return {
            "enable": self.var_advanced_enable.get(),
            "diffraction": self.var_diffraction.get(), "ground": self.var_ground.get(),
            "ha": self.var_path_ha.get(), "hb": self.var_path_hb.get(),
            "obstacle_height": self.var_path_obstacle.get(),
            "obstacle_pos": (self._safe_float(self.var_path_pos.get(), 50.0) / 100.0),
            "reflection": self.var_reflection.get(),
            "fade_margin": self.var_fade_margin.get(),
            "tx_angle": self.var_tx_angle.get(), "rx_angle": self.var_rx_angle.get(),
            "tx_pattern": list(self._tx_pattern), "rx_pattern": list(self._rx_pattern),
            "tx_pattern_name": self._tx_pattern_name, "rx_pattern_name": self._rx_pattern_name,
        }

    def _apply_advanced(self, advanced):
        advanced = advanced if isinstance(advanced, dict) else {}
        self.var_advanced_enable.set(bool(advanced.get("enable", False)))
        self.var_diffraction.set(bool(advanced.get("diffraction", False)))
        self.var_ground.set(bool(advanced.get("ground", False)))
        defaults = (("ha", self.var_path_ha, "30"), ("hb", self.var_path_hb, "30"),
                    ("obstacle_height", self.var_path_obstacle, "35"),
                    ("reflection", self.var_reflection, "-1"),
                    ("fade_margin", self.var_fade_margin, "0"),
                    ("tx_angle", self.var_tx_angle, "0"),
                    ("rx_angle", self.var_rx_angle, "0"))
        for key, var, default in defaults:
            value = self._safe_float(advanced.get(key), None)
            var.set("%g" % value if value is not None else default)
        obstacle_pos = self._safe_float(advanced.get("obstacle_pos"), 0.5)
        if not 0.0 < obstacle_pos < 1.0:
            obstacle_pos = 0.5
        self.var_path_pos.set("%g" % (obstacle_pos * 100.0))

        def clean_pattern(value):
            if not isinstance(value, list) or not 2 <= len(value) <= 721:
                return []
            points = []
            for item in value:
                if not isinstance(item, (list, tuple)) or len(item) < 2:
                    return []
                angle = self._safe_float(item[0], None)
                gain = self._safe_float(item[1], None)
                if angle is None or gain is None or not 0 <= angle <= 180:
                    return []
                points.append([angle, gain])
            points.sort()
            if any(points[i][0] == points[i - 1][0] for i in range(1, len(points))):
                return []
            peak = max(item[1] for item in points)
            return [[angle, gain - peak] for angle, gain in points]

        self._tx_pattern = clean_pattern(advanced.get("tx_pattern"))
        self._rx_pattern = clean_pattern(advanced.get("rx_pattern"))
        self._tx_pattern_name = (str(advanced.get("tx_pattern_name", ""))[:120]
                                 if self._tx_pattern else "")
        self._rx_pattern_name = (str(advanced.get("rx_pattern_name", ""))[:120]
                                 if self._rx_pattern else "")
        self._refresh_pattern_labels()

    def _project_data(self):
        return {
            "app": "mingshi", "version": APP_VERSION,
            "name": self.name_entry.get(),
            "entries": {k: e.get() for k, e in self.entries.items()},
            "dist_unit": self.dist_unit_var.get(),
            "pt_unit": self.pt_unit_var.get(),
            "freq_unit": self.freq_unit_var.get(),
            "env": self._env_snapshot(),
            "bidir": self._bidir_snapshot(),
            "advanced": self._advanced_snapshot(),
            "compare": list(self._compare),
        }

    def _apply_project_data(self, data):
        """载入 .msl：校验文件标识、单位白名单与各参数数值范围，坏值就地标红"""
        if not isinstance(data, dict) or data.get("app") != "mingshi":
            raise ValueError(_("不是有效的鸣矢项目文件"))
        version = str(data.get("version", "1.0"))
        try:
            major = int(version.split(".", 1)[0])
        except ValueError:
            raise ValueError(_("项目文件版本号无效：%s") % version)
        if major != int(APP_VERSION.split(".", 1)[0]):
            raise ValueError(_("项目版本 %s 与当前软件不兼容") % version)
        entries = data.get("entries", {}) if isinstance(data.get("entries"), dict) else {}
        for k, entry in self.entries.items():
            raw = str(entries.get(k, "") or "")
            entry.delete(0, "end")
            entry.insert(0, raw)
            try:
                parse_number(k, raw)
                self._set_field_error(k, "")
            except ParamError as exc:
                self._set_field_error(k, exc.message)
        self.name_entry.delete(0, "end")
        self.name_entry.insert(0, str(data.get("name", ""))[:40])
        self.dist_unit_var.set(data.get("dist_unit") if data.get("dist_unit") in DIST_UNIT_MAP else "km")
        self.pt_unit_var.set(data.get("pt_unit") if data.get("pt_unit") in POWER_UNIT_MAP else "dBm")
        self.freq_unit_var.set(data.get("freq_unit") if data.get("freq_unit") in FREQ_UNIT_MAP else "MHz")
        self._apply_env_bidir(data.get("env"), data.get("bidir"))
        self._apply_advanced(data.get("advanced"))
        compare = data.get("compare", [])
        self._compare = []
        if not isinstance(compare, list):
            compare = []
        for item in compare:
            if len(self._compare) >= MAX_COMPARE:
                break
            if not isinstance(item, dict) or not isinstance(item.get("values"), dict):
                continue
            raw_values = item["values"]
            values, errors = validate_inputs({k: str(raw_values.get(k, "")) for k in BATCH_KEYS})
            if errors:
                continue
            raw_config = raw_values.get("path_config")
            raw_config = raw_config if isinstance(raw_config, dict) else {}
            env = raw_config.get("env") if isinstance(raw_config.get("env"), dict) else {}
            advanced = raw_config.get("advanced") if isinstance(raw_config.get("advanced"), dict) else {}
            values["path_config"] = {"env": env, "advanced": advanced}
            color = item.get("color")
            if color not in COMPARE_COLORS:
                color = COMPARE_COLORS[len(self._compare) % len(COMPARE_COLORS)]
            self._compare.append({"name": str(item.get("name", _("对比方案")))[:60],
                                  "values": values, "color": color})

    # ---------------- PDF 报告 ----------------
    def on_export_pdf(self):
        if not self._last_result:
            messagebox.showinfo(_("导出 PDF"), _("请先计算一次，再导出报告。"), parent=self)
            return
        target = filedialog.asksaveasfilename(
            defaultextension=".pdf", filetypes=[("PDF", "*.pdf")], title=_("导出 PDF 报告"))
        if not target:
            return
        try:
            write_pdf_report(target, "%s - %s"
                             % (_(APP_NAME), self.name_entry.get() or _("链路预算报告")),
                             self._build_report_blocks())
            messagebox.showinfo(_("导出完成"), _("报告已生成：\n%s") % target, parent=self)
            self._log("导出", _("PDF 报告：%s") % target)
        except Exception as exc:
            messagebox.showerror(_("导出失败"), str(exc), parent=self)

    def _build_report_blocks(self):
        lr = self._last_result
        v, r = lr["values"], lr["result"]
        lines = [_("场景：%s") % (self.name_entry.get() or _("未命名")),
                 _("频率：%g %s（%g MHz）· 距离：%g %s（%g km）")
                 % (lr.get("freq_input", v["freq"]), lr.get("freq_unit", "MHz"), v["freq"],
                    lr.get("dist_input", v["dist"]), lr.get("dist_unit", "km"), v["dist"]),
                 _("发射功率：%g dBm（输入 %g %s）· 馈线损耗：%g dB")
                 % (v["pt"], lr.get("pt_input", v["pt"]), lr.get("pt_unit", "dBm"), v["loss"]),
                 _("天线增益：Gt %g dBi · Gr %g dBi · 接收灵敏度 %g dBm")
                 % (v["gt"], v["gr"], v["sens"])]
        config = lr.get("path_config") or {}
        path_enabled = (config.get("env", {}).get("enable")
                        or config.get("advanced", {}).get("enable"))
        if path_enabled and lr.get("extra_detail"):
            lines.append(_("传播修正：%s") % lr["extra_detail"])
        if self._bidir_result:
            lines.append(_("非对称双向：A→B 余量 %+.2f dB · B→A 余量 %+.2f dB")
                         % (self._bidir_result["ab"]["margin"], self._bidir_result["ba"]["margin"]))
        blocks = [(_("参数概览"), lines)]
        detail = [_("发射功率 %+.2f dBm · 发射增益 %+.2f dBi · 馈线损耗 -%.2f dB")
                  % (v["pt"], v["gt"], v["loss"]),
                  _("EIRP %+.2f dBm · 自由空间损耗 -%.2f dB · 接收增益 %+.2f dBi")
                  % (r["eirp"], r["fspl"], v["gr"]),
                  _("传播等效附加损耗 %+.2f dB · 接收功率 %+.2f dBm · 灵敏度 %.2f dBm")
                  % (r.get("extra_loss", 0), r["pr"], v["sens"])]
        if path_enabled:
            detail.append(_("传播分量：雨衰 %.2f · 大气 %.2f · 绕射 %.2f · 两径修正 %+.2f · 多径裕量 %.2f dB")
                          % (r["rain_loss"], r["gas_loss"], r["diffraction_loss"],
                             r["two_ray_loss"], r["fade_margin"]))
            detail.append(_("方向图相对增益：发射 %+.2f dB · 接收 %+.2f dB")
                          % (r["tx_pattern_gain_db"], r["rx_pattern_gain_db"]))
        blocks.append((_("收支明细"), detail))
        verdict = self._bidir_result["verdict"] if self._bidir_result else r["verdict"]
        margin = self._bidir_result["worst_margin"] if self._bidir_result else r["margin"]
        blocks.append((_("结论"), [_("%s · 链路余量 %+.2f dB") % (_(verdict), margin),
                                   _("（理论估算，仅包含上述已启用模型；复杂地形、多刃峰与非均匀降雨仍须现场复核）")]))
        return blocks

    # ---------------- 批量结果总结 ----------------
    def show_batch_summary(self, records, errors):
        s = batch_summarize(records, errors)
        top = tk.Toplevel(self)
        top.title(_("批量结果总结"))
        top.configure(bg=COLOR_BG)
        top.geometry("580x480")
        box = tk.Frame(top, bg=COLOR_BG)
        box.pack(fill="both", expand=True, padx=14, pady=12)
        tk.Label(box, text=_("共 %d 条，成功 %d，失败 %d")
                 % (s["total"], s["success"], s["failed"]),
                 bg=COLOR_BG, fg=COLOR_CYAN,
                 font=ui_font(12, "bold")).pack(anchor="w")
        if s["best"]:
            tk.Label(box, text=_("余量最大：%s（%+.2f dB）")
                     % (s["best"].get("name") or _("未命名"), s["best"]["margin"]),
                     bg=COLOR_BG, fg=COLOR_GREEN, font=FONT_BODY).pack(anchor="w", pady=(6, 0))
            tk.Label(box, text=_("余量最小：%s（%+.2f dB）")
                     % (s["worst"].get("name") or _("未命名"), s["worst"]["margin"]),
                     bg=COLOR_BG, fg=COLOR_ORANGE, font=FONT_BODY).pack(anchor="w")
        tk.Label(box, text=_("不足清单（按余量升序，最多 50 条）："), bg=COLOR_BG, fg=COLOR_TEXT,
                 font=FONT_BODY).pack(anchor="w", pady=(10, 2))
        lst = tk.Listbox(box, bg=COLOR_FIELD, fg=COLOR_TEXT, font=FONT_NUM,
                         selectbackground=COLOR_SEL, relief="flat")
        lst.pack(fill="both", expand=True, pady=2)
        for r in s["insufficient"][:50]:
            lst.insert("end", "%+.2f dB    %s" % (r["margin"], r.get("name") or _("未命名")))
        tk.Label(box, text=s["recommendation"], bg=COLOR_BG, fg=COLOR_MUTED,
                 font=FONT_HINT, wraplength=px(540), justify="left").pack(anchor="w", pady=(6, 0))
        tk.Button(box, text=_("关闭"), command=top.destroy, bg=COLOR_CYAN, fg=COLOR_WHITE,
                  relief="flat", font=FONT_BODY, cursor="hand2", padx=18, pady=5).pack(pady=8)


def main():
    enable_dpi_awareness()
    app = MingshiApp()
    app.mainloop()


if __name__ == "__main__":
    main()
