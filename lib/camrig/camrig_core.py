"""
camrig_core - camera_rig_3d / camera_rig_2d の共通コード (td-utils/lib/camrig)

各モジュール (Base COMP) の中に Text DAT「camrig_core」(File = このファイル) を置き、
拡張 (CameraRig3dExt / CameraRig2dExt) が CameraRigBase を継承して次元 (T = '3d' / '2d') を決める。

  class CameraRig3dExt(camrig_core.CameraRigBase):
      T = '3d'
      EXT_NAME = 'CameraRig3dExt'     # クラス名と同じにする (op(...).ext.<EXT_NAME> で呼び戻すため)
      TITLE = 'camera_rig_3d'         # Textport / ポップアップの表示名

拡張がするのはイベントの処理だけ。毎フレームの計算は Script CHOP (cams / outs / state) の onCook が
CookCams / CookOuts / CookState を呼んで行う。

内部のオペレーター (camrig_setup.Setup が作る)
  clock      Constant CHOP : absTime.frame を出す。Script CHOP を毎フレーム cook させる (タイムラインが止まっていても)
  cams       Script CHOP   : カメラ 1 台 = 1 サンプル (Sequence Cam のブロック順)。モーション適用後の値 (CAM_CHANS)
  outs       Script CHOP   : 1 サンプル。ブレンド + インパクト後の値 (OUT_CHANS)
  state      Script CHOP   : out2 に出す状態チャンネル (stateChans。cam3d tx3d theta3d speed3d ... のように末尾に次元)
  rig_state  Table DAT     : スイッチ / ブレンドの状態 (key / value。拡張が書き、outs と state が読む)
  cam<T>_<n> : Camera COMP : Cam のブロック n のカメラ (拡張が作る / 消す。番号は 1 始まり)
  cam_out_<T>: 出力カメラ (拡張が作る。outs を読む)
  インパクトの状態は rig_state ではなく拡張のメモリ (self.impact) に持つ

パラメータ名 (同じ COMP の中で、どの Sequence 名もどのブロックの基本名とも重ならないこと)
  Sequence Cam (ブロック: Name / Group / Motion / ... / モーションごとの見出し Hdr* とそのパラメータ)  Sequence Grp (ブロック: Label)
  Switch: Swgroup / Sworder / Swupdate / Swindex / Swblendtime / Swblendease
  Impact: Impact (Pulse) / Impduration / Impattack / Impattackease / Impreleaseease / Impspinease / Impspin / Impspindir / Impzoom / Impswitchpeak
  Effects (3D): Fxshake / Fxshakespeed / Fxshakeamount / Fxdof / Fxaperture / Dofquality / Dofmaxradius (全カメラ共通)
  Render: Rendergeo / Renderlights (3D) / Resolution / Bgcolor
  Control: Rebuildcams / Checkrotation (3D) / Rotreset (Rotation Strength の角度とインパクトの回転を戻す) / Rotresettime / Rotresetease   Preset: Jsonfile / Jsonexport / Jsonimport / Jsonmerge

回転の規約 (ROT_ORDER)
  カメラは -Z 方向を向く。向き (カメラ位置 -> 注視点) と roll から
	ry = atan2(-fx, -fz)   (ヨー: ワールド Y 軸まわり)
	rx = asin(fy)          (ピッチ: ローカル X 軸まわり)
	rz = roll              (ロール: 視線の軸まわり)
  R = Ry * Rx * Rz。TD の Rotate Order は 'zxy' (ROT_ORDER)。ずれるときは CheckRotation() で確認する
"""

import json
import math
import os
import random
import re

CORE_VERSION = 10                 # このファイルの版 (camrig_setup が古い DAT を検出する)
TAU = math.pi * 2.0
DIMS = ('3d', '2d')
CAM_SEQ = 'Cam'                  # カメラの Sequence 名
GRP_SEQ = 'Grp'                  # グループの Sequence 名 (ブロックの基本名は Label)
SWITCH_PAGE = 'Switch'
EFFECTS_PAGE = 'Effects'          # 共通の Shake / DOF (3D)
IMPACT_PAGE = 'Impact'
# 拡張が作るカメラ COMP の配置 (setup のノードより右。重なるときは下へずらす)
CAM_COL_X = 1300
CAM_TOP_Y = 300
CAM_ROW_H = 200
CAM_GAP = 20
NONE = '__none__'                # グループなしのメニューの項目名 (ラベルは (none))
ROT_ORDER = 'zxy'
CAM2D_Z = 10.0                   # 2D カメラの z (平行投影なので見え方には影響しない)
DEF_EL = math.radians(15.0)      # 3D カメラの基準の仰角
ROT_RATE_DEG = 30.0              # Rotation Strength = 1 のときのロールの角速度 (度/秒)。一方向に足していく
ROT_DT_MAX = 0.1                 # 1 回の cook で足す時間の上限 (秒。止まっていたあとに角度が跳ばないように)
PRESET_FORMAT = 'camera_rig_preset'
PRESET_VERSION = 7               # 7 = FOV を effects (Fxfov) へ。6 = モーションごとのパラメータ + effects (共通の Shake / DOF)。5 = 3D / 2D に分けた (dim を持つ)
PRESET_SKIP = ('Swindex',)       # 保存しない (読込で切り替えが起きる)
PRESET_MOTION_ALIAS = {'3d_spiral': '3d_orbit', '3d_pass': '3d_flythrough',
					   '3d_dolly': '3d_static', '3d_truck': '3d_static', '3d_crane': '3d_static', '3d_arc': '3d_static',
					   '3d_drift': '3d_static', '3d_push': '3d_static', '3d_slide': '3d_static',
					   '2d_push': '2d_static', '2d_slide': '2d_static',
					   '2d_rotate': '2d_static'}   # 古いプリセットのモーション名の読み替え
# 2D Rotate (CORE 7 で廃止。Static + Rotation Strength と同じ) の回転数 (回転/秒) -> Rotation Strength (= 360 / ROT_RATE_DEG 倍)

CAM_CHANS = ('tx', 'ty', 'tz', 'rx', 'ry', 'rz', 'fov', 'ortho',
			 'tgtx', 'tgty', 'tgtz', 'roll', 'focus', 'aperture', 'dof', 'valid')
BLEND_KEYS = ('tx', 'ty', 'tz', 'tgtx', 'tgty', 'tgtz', 'roll', 'fov', 'ortho', 'focus', 'aperture', 'dof')
OUT_CHANS = ('tx', 'ty', 'tz', 'rx', 'ry', 'rz', 'fov', 'ortho',
			 'tgtx', 'tgty', 'tgtz', 'roll', 'focus', 'aperture', 'dof')
# rig_state の行 (0 行目はヘッダー key / value)
#   acts = カメラごとの最後に切り替わった時刻 (JSON のリスト。ショット時間 tau = now - acts[i])
#   dirs = カメラごとの往復の向き (JSON のリスト。今は常に +1)
STATE_ROWS = ('cur', 'prev', 'start', 'time', 'ease', 'snap', 'group', 'count', 'acts', 'dirs')
STATE_ROW = {k: i + 1 for i, k in enumerate(STATE_ROWS)}
STATE_DEFAULTS = {'cur': '0', 'prev': '0', 'start': '0', 'time': '0', 'ease': 'smooth', 'snap': '',
				  'group': '0', 'count': '0', 'acts': '[]', 'dirs': '[]'}

CAM_EXPR_MAP = (('tx', 'tx'), ('ty', 'ty'), ('tz', 'tz'), ('rx', 'rx'), ('ry', 'ry'), ('rz', 'rz'),
				('fov', 'fov'), ('orthowidth', 'ortho'))

MOTIONS_3D = (('3d_static', 'Static'), ('3d_orbit', 'Orbit'), ('3d_flythrough', 'Fly-through'),
			  ('3d_dollyzoom', 'Dolly Zoom'))
MOTIONS_2D = (('2d_static', 'Static'), ('2d_pan', 'Pan'), ('2d_zoom', 'Zoom'),
			  ('2d_float', 'Float'))
MOTION_NAMES_3D = [m for m, _ in MOTIONS_3D]
MOTION_LABELS_3D = [l for _, l in MOTIONS_3D]
MOTION_NAMES_2D = [m for m, _ in MOTIONS_2D]
MOTION_LABELS_2D = [l for _, l in MOTIONS_2D]
MOTION_SET_3D = frozenset(MOTION_NAMES_3D)
MOTION_SET_2D = frozenset(MOTION_NAMES_2D)
# モーションごとの見出し (Str、読み取り専用) とその下のパラメータ (ブロックの基本名。XYZ は Position のように組の名前)。
#   そのモーションのときだけ有効になる。見出しの無いモーション (2D Static) は固有のパラメータが無い
MOTION_SECTIONS = {
	'3d': (('3d_static', 'hdrstatic', ('position',)),
		   ('3d_orbit', 'hdrorbit', ('orbitrate', 'orbitphase', 'orbitaxis', 'axisoffset')),
		   ('3d_flythrough', 'hdrfly', ('flyrate', 'flyphase', 'flysway', 'theta', 'phi')),
		   ('3d_dollyzoom', 'hdrdolly', ('dollyrate', 'dollyphase', 'dollydepth'))),
	'2d': (('2d_pan', 'hdrpan', ('panrate', 'panphase', 'panamount')),
		   ('2d_zoom', 'hdrzoom', ('zoomrate', 'zoomphase', 'zoomamount')),
		   ('2d_float', 'hdrfloat', ('floatrate', 'floatphase', 'floatamount'))),
}
# solve3d / solve2d の rate / amt に渡すパラメータ (基本名, 既定値)。None = 使わない
MOTION_RATE = {'3d_orbit': (('orbitrate', 0.1), None),
			   '3d_flythrough': (('flyrate', 0.1), ('flysway', 1.0)),
			   '3d_dollyzoom': (('dollyrate', 0.1), ('dollydepth', 1.0)),
			   '2d_pan': (('panrate', 0.1), ('panamount', 1.0)),
			   '2d_zoom': (('zoomrate', 0.1), ('zoomamount', 1.0)),
			   '2d_float': (('floatrate', 0.1), ('floatamount', 1.0))}
# solve3d / solve2d の phase に渡すパラメータ (基本名)。周期の位相のオフセット (度。360 = 1 周期)
MOTION_PHASE = {'3d_orbit': 'orbitphase', '3d_flythrough': 'flyphase', '3d_dollyzoom': 'dollyphase',
				'2d_pan': 'panphase', '2d_zoom': 'zoomphase', '2d_float': 'floatphase'}


def enableRules(dim):
	"""Cam のブロックの [(基本名, enableExpr), ...]。enableExpr は Sequence の全ブロックで共有される (ブロック 0 に書けば全部に効く) ので、
	   ブロックの番号は書かず、評価中のパラメータのブロック (me.curPar.sequenceBlock) の Motion / Target を見る"""
	b = 'me.curPar.sequenceBlock.par'
	m = '%s.Motion.eval()' % b
	rules = []
	for motion, hdr, bases in MOTION_SECTIONS[dim]:
		e = "%s == '%s'" % (m, motion)
		rules += [(hdr, e)] + [(x, e) for x in bases]
	if dim == '3d':
		tg = '%s.Target.eval()' % b
		rules += [('distance', "%s != '3d_static'" % m),
				  ('target', "%s != '3d_flythrough'" % m),
				  ('lookat', "%s != 'focusop' or %s == '3d_flythrough'" % (tg, m)),
				  ('focusop', "%s == 'focusop' and %s != '3d_flythrough'" % (tg, m))]
	return rules


# 共通の Shake / DOF (Effects ページ。3D)。プリセットの effects の項目
EFFECT_PARS = ('Fxfov', 'Fxshake', 'Fxshakespeed', 'Fxshakeamount', 'Fxdof', 'Fxaperture', 'Dofquality', 'Dofmaxradius')

_RE_CAM_NAME = re.compile(r'^cam(3d|2d)_(\d+)$')        # カメラの COMP 名
_RE_CAM_PAR = re.compile(r'^Cam(?:\d+name)?$')           # Sequence のヘッダー / ブロックの Name
_RE_GROUP_PAR = re.compile(r'^Grp(?:\d+label)?$')        # グループの Sequence のヘッダー / ブロックの Label


STATE_BASE = ('cam', 'prev', 'blend', 'group', 'count', 'impact', 'tx', 'ty', 'tz', 'rx', 'ry', 'rz', 'theta', 'phi', 'speed')


def stateChans(dim):
	"""state (out2) のチャンネル名。末尾に次元 (3d / 2d) を付ける (3D と 2D の out2 を Merge しても重ならないように)。
	   cam / prev = 0 始まり (なし = -1)  blend = ブレンドの進み 0〜1  group = Active Group の番号  count = カメラの台数
	   impact = インパクトのエンベロープ 0〜1
	   tx ty tz = 出力カメラの位置  rx ry rz = 出力カメラの回転 (度、-180〜180。ブレンドとインパクト込み。2D は rx / ry が常に 0)
	   theta / phi = 注視点から見たカメラの向き (度。Fly-through の Theta / Phi と同じ規約:
	   theta = ワールド Y 軸まわりの方位角で 0 = +Z 側、phi = 水平からの仰角。2D は +Z から見るので常に theta 0 / phi 0)
	   speed = カメラの位置の速さ (単位/秒)。3D は viewspeed (視線の角速度 度/秒) も付く"""
	base = STATE_BASE + (('viewspeed',) if dim == '3d' else ())
	return tuple(n + dim for n in base)


def viewAngles(pos, tgt):
	"""注視点から見たカメラ位置の向き (theta, phi) を度で返す。solve3d の Fly-through の a = (sinθcosφ, sinφ, cosθcosφ) の逆"""
	dx, dy, dz = pos[0] - tgt[0], pos[1] - tgt[1], pos[2] - tgt[2]
	h = math.hypot(dx, dz)
	if h < 1e-9 and abs(dy) < 1e-9:
		return 0.0, 0.0
	theta = math.degrees(math.atan2(dx, dz)) if h > 1e-9 else 0.0
	return theta, math.degrees(math.atan2(dy, h))


def runLater(script, *args, frames=1):
	"""script を frames フレーム後に実行する (delayRef = TDResources で、タイムラインが止まっていても実行される)"""
	ref = getattr(op, 'TDResources', None)
	if ref is not None:
		run(script, *args, delayFrames=frames, delayRef=ref)
	else:
		run(script, *args, delayFrames=frames)


# ----------------------------------------------------------------------
# イージング (tdlerp と同じ。x: 0〜1 -> 0〜1)
# ----------------------------------------------------------------------
EASES = {
	'linear':     lambda x: x,
	'smooth':     lambda x: x * x * (3 - 2 * x),
	'smoother':   lambda x: x * x * x * (x * (6 * x - 15) + 10),
	'in':         lambda x: x * x * x,
	'out':        lambda x: 1 - (1 - x) ** 3,
	'inout':      lambda x: 4 * x * x * x if x < 0.5 else 1 - (-2 * x + 2) ** 3 / 2,
	'expo_out':   lambda x: 1.0 if x >= 1 else 1 - 2 ** (-10 * x),
	'sine_inout': lambda x: -(math.cos(math.pi * x) - 1) / 2,
}
EASE_NAMES = list(EASES)


def Ease(name, x):
	x = 0.0 if x < 0 else 1.0 if x > 1 else x
	f = EASES.get(name)
	if f is None:
		raise ValueError('[camrig] unknown ease %r (%s)' % (name, ', '.join(EASES)))
	return f(x)


def Lerp(a, b, t):
	return a + (b - a) * t


def _ease(name, x):
	"""毎フレーム用: 未知の名前は smooth にする"""
	return Ease(name if name in EASES else 'smooth', x)


def _easeOr(name, default):
	return EASES.get(name) or EASES[default]


def wrap180(deg):
	return (deg + 180.0) % 360.0 - 180.0


# ----------------------------------------------------------------------
# ノイズ (滑らかな値ノイズ)
# ----------------------------------------------------------------------
def _hash(i, seed):
	n = (int(i) * 374761393 + int(seed) * 668265263) & 0xFFFFFFFF
	n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
	n ^= n >> 16
	return n / 4294967296.0


def Noise1(x, seed=0):
	"""-1〜1 の滑らかなノイズ (1 単位ごとに格子点。smoothstep で補間)"""
	i = math.floor(x)
	f = x - i
	a = _hash(i, seed) * 2.0 - 1.0
	b = _hash(i + 1, seed) * 2.0 - 1.0
	s = f * f * (3.0 - 2.0 * f)
	return a + (b - a) * s


# ----------------------------------------------------------------------
# カメラの計算 (純粋な関数。TD に依存しない)
# ----------------------------------------------------------------------
ORBIT_AXES = (('x', 'X'), ('y', 'Y'), ('z', 'Z'))
ORBIT_AXIS_NAMES = [n for n, _ in ORBIT_AXES]
ORBIT_AXIS_LABELS = [l for _, l in ORBIT_AXES]
_AXIS_VEC = {'x': (1.0, 0.0, 0.0), 'y': (0.0, 1.0, 0.0), 'z': (0.0, 0.0, 1.0)}


def axisVec(name):
	return _AXIS_VEC.get(str(name).lower(), _AXIS_VEC['y'])


def axisNameFromXYZ(x, y, z):
	"""古い Axis (XYZ) の値から、いちばん大きい成分の軸名 (古いプリセットの読み替え用)"""
	c = [abs(float(x)), abs(float(y)), abs(float(z))]
	return ORBIT_AXIS_NAMES[c.index(max(c))] if max(c) > 0 else 'y'


def axisBasis(axis, dirSign=1.0):
	"""軸の向き a と、a と上方向に直交する横向き s を返す (a がほぼ上向きなら上方向の代わりに X)"""
	ax, ay, az = float(axis[0]), float(axis[1]), float(axis[2])
	n = math.sqrt(ax * ax + ay * ay + az * az)
	if n < 1e-9:
		ax, ay, az, n = 1.0, 0.0, 0.0, 1.0
	ax, ay, az = ax / n, ay / n, az / n
	ref = (0.0, 1.0, 0.0) if abs(ay) < 0.95 else (1.0, 0.0, 0.0)
	sx = ay * ref[2] - az * ref[1]
	sy = az * ref[0] - ax * ref[2]
	sz = ax * ref[1] - ay * ref[0]
	m = math.sqrt(sx * sx + sy * sy + sz * sz) or 1.0
	d = 1.0 if dirSign >= 0 else -1.0
	return (ax * d, ay * d, az * d), (sx / m, sy / m, sz / m)


def impactEnv(x, a, attackEase='smooth', releaseEase='expo_out'):
	"""インパクトのエンベロープ。x = 経過 / 長さ、a = Attack。x <= 0 と x >= 1 は 0"""
	a = max(0.05, min(0.95, a))
	if x <= 0.0 or x >= 1.0:
		return 0.0
	if x < a:
		return _easeOr(attackEase, 'smooth')(x / a)
	return 1.0 - _easeOr(releaseEase, 'expo_out')((x - a) / (1.0 - a))


def impactZoom(zoom, env):
	"""ズームの倍率 = 2 ^ (Zoom * env)。Zoom は -1〜1"""
	return 2.0 ** (max(-1.0, min(1.0, zoom)) * env)


def impactSpinProgress(x, a, spinEase='smooth'):
	"""回転の進み 0〜1 = spinEase(min(1, x / Attack))。終わったあとも 1"""
	if x <= 0.0:
		return 0.0
	a = max(0.05, min(0.95, a))
	return _easeOr(spinEase, 'smooth')(min(1.0, x / a))


def solve3d(motion, t, dist, fov, rot, tgt, rate=0.1, amt=1.0, axis=(0.0, 1.0, 0.0), axisOffset=2.5,
			theta=0.0, phi=15.0, staticPos=None, shake=False, shakeAmt=0.0, shakeSpeed=1.0, phase=0.0):
	"""3D カメラ。戻り値: (位置 [x, y, z], 注視点 [x, y, z], fov (度), roll (度))
	   t = 絶対時間 (秒)、rate / amt = 今のモーションの Speed (サイクル/秒) / 大きさ (拡張がモーションの見出しの下から選ぶ)、
	   Orbit: rate = 1 秒の周回数 (amt は使わない)、axis = 軸、axisOffset = 軸方向のずらし
	   Fly-through: rate = 往復 / 秒、amt = Sway (横揺れ)、theta / phi = 端の向き (度)
	   Dolly Zoom: rate = 往復 / 秒、amt = Depth (寄り引きの深さ)
	   phase = 周期の位相のオフセット (度。360 = 1 周期。Orbit なら周回の開始位置、往復なら往復のタイミングがずれる)、
	   rot = ロールの角度 (度。Rotation Strength で積み上げた角度 + Rotation Offset。拡張が毎フレーム計算する)、
	   staticPos = Static の固定位置 (ワールド座標。None なら注視点から Distance 離れた基準の位置)、
	   shake = 共通の手ぶれ (Effects ページ。大きさは注視点までの距離に比例)"""
	if motion not in MOTION_SET_3D:
		motion = '3d_static'
	dist = max(dist, 1e-3)
	u = TAU * rate * t + math.radians(phase)
	el = DEF_EL
	along = dist
	fv = fov
	if motion == '3d_dollyzoom':
		k = max(0.2, 1.0 - 0.5 * amt * math.sin(u))
		along = dist * k
		fv = min(170.0, math.degrees(2.0 * math.atan(math.tan(math.radians(fov) * 0.5) / k)))
	roll = float(rot)
	back = (0.0, math.sin(el), math.cos(el))
	pos = [tgt[k] + back[k] * along for k in range(3)]
	if motion == '3d_static' and staticPos is not None:
		pos = [float(staticPos[0]), float(staticPos[1]), float(staticPos[2])]
	tg = [float(tgt[0]), float(tgt[1]), float(tgt[2])]
	if motion == '3d_orbit':
		a, e1 = axisBasis(axis, 1.0)
		e2 = (a[1] * e1[2] - a[2] * e1[1], a[2] * e1[0] - a[0] * e1[2], a[0] * e1[1] - a[1] * e1[0])
		c, sn = math.cos(u), math.sin(u)
		pos = [tgt[k] + a[k] * axisOffset + dist * (c * e1[k] + sn * e2[k]) for k in range(3)]
	elif motion == '3d_flythrough':
		th, ph = math.radians(theta), math.radians(phi)
		a = (math.sin(th) * math.cos(ph), math.sin(ph), math.cos(th) * math.cos(ph))
		s = axisBasis(a, 1.0)[1]
		sn, c = math.sin(u), math.cos(u)
		pos = [tgt[k] + a[k] * dist * c + s[k] * 0.3 * dist * amt * sn * abs(sn) for k in range(3)]
	if shake and shakeAmt:
		s = 9.0 * t * shakeSpeed
		d = math.sqrt(sum((pos[k] - tg[k]) ** 2 for k in range(3))) or dist
		a = shakeAmt * 0.01 * d
		pos[0] += a * Noise1(s, 11)
		pos[1] += a * Noise1(s * 1.13 + 5.3, 12)
		pos[2] += a * Noise1(s * 0.91 + 9.1, 13)
		b = a * 0.5
		tg[0] += b * Noise1(s * 1.07 + 2.2, 14)
		tg[1] += b * Noise1(s * 0.97 + 7.7, 15)
		tg[2] += b * Noise1(s * 1.21 + 3.9, 16)
	return pos, tg, fv, roll


def solve2d(motion, t, width, rot, rate=0.1, amt=1.0, phase=0.0):
	"""2D カメラ。戻り値: (x, y, 見える範囲の幅 (Ortho Width), rz (度))
	   rate / amt = 今のモーションの Speed (サイクル/秒) / Amount、
	   phase = 周期の位相のオフセット (度。360 = 1 周期。Float はノイズの時刻を phase / 360 周期ぶんずらす)、
	   rot = 回転の角度 (度。Rotation Strength で積み上げた角度 + Rotation Offset。拡張が毎フレーム計算する)"""
	if motion not in MOTION_SET_2D:
		motion = '2d_static'
	width = max(width, 1e-6)
	u = TAU * rate * t + math.radians(phase)
	xn = (rate * t + phase / 360.0) * 4.0
	x = y = 0.0
	w = width
	rz = 0.0
	if motion == '2d_pan':
		x = 0.25 * width * amt * math.sin(u)
	elif motion == '2d_zoom':
		w = width * math.exp(-0.4 * amt * math.sin(u))
	elif motion == '2d_float':
		x = 0.1 * width * amt * Noise1(xn, 1)
		y = 0.1 * width * amt * Noise1(xn, 2)
		w = width * (1.0 + 0.05 * amt * Noise1(xn, 3))
		rz = 3.0 * amt * Noise1(xn, 4)
	rz += rot
	return x, y, w, wrap180(rz)


def lookAngles(pos, tgt, roll):
	"""カメラ位置 -> 注視点の向きから (rx, ry, rz) を度で返す"""
	fx, fy, fz = tgt[0] - pos[0], tgt[1] - pos[1], tgt[2] - pos[2]
	n = math.sqrt(fx * fx + fy * fy + fz * fz)
	if n < 1e-9:
		fx, fy, fz, n = 0.0, 0.0, -1.0, 1.0
	fx, fy, fz = fx / n, fy / n, fz / n
	rx = math.degrees(math.asin(max(-1.0, min(1.0, fy))))
	ry = math.degrees(math.atan2(-fx, -fz)) if math.hypot(fx, fz) > 1e-6 else 0.0
	return rx, ry, wrap180(roll)


def blendCams(a, b, e):
	"""a から b へ e (イージング後) で混ぜる。roll は最短の角度で補間する"""
	out = {}
	for k in BLEND_KEYS:
		out[k] = a[k] + (b[k] - a[k]) * e
	out['roll'] = a['roll'] + wrap180(b['roll'] - a['roll']) * e
	return out


def finishOut(d):
	"""BLEND_KEYS の dict から rx ry rz を付けた OUT_CHANS の dict を作る"""
	rx, ry, rz = lookAngles((d['tx'], d['ty'], d['tz']), (d['tgtx'], d['tgty'], d['tgtz']), d['roll'])
	o = {k: d[k] for k in BLEND_KEYS}
	o['rx'], o['ry'], o['rz'] = rx, ry, rz
	return o


def impactOut3d(o, k, rollAdd):
	"""3D: 位置を注視点を中心に k 倍し、roll に rollAdd を足す"""
	d = {key: o[key] for key in BLEND_KEYS}
	for a, b in (('tx', 'tgtx'), ('ty', 'tgty'), ('tz', 'tgtz')):
		d[a] = d[b] + (d[a] - d[b]) * k
	d['roll'] = wrap180(d['roll'] + rollAdd)
	return finishOut(d)


def impactOut2d(o, k, rzAdd):
	"""2D: Ortho Width を k 倍し、rz に rzAdd を足す"""
	r = dict(o)
	r['ortho'] = o['ortho'] * k
	r['rz'] = wrap180(o['rz'] + rzAdd)
	r['roll'] = r['rz']
	return r


def defaultOut():
	return {'tx': 0.0, 'ty': 0.0, 'tz': 10.0, 'rx': 0.0, 'ry': 0.0, 'rz': 0.0, 'fov': 45.0, 'ortho': 2.0,
			'tgtx': 0.0, 'tgty': 0.0, 'tgtz': 0.0, 'roll': 0.0, 'focus': 10.0, 'aperture': 0.0, 'dof': 0.0}


def blendProgress(st, now):
	"""ブレンドの進み 0〜1 (イージング前)。終わっている / ブレンドしないときは 1"""
	if st['cur'] == 0 or st['time'] <= 0.0:
		return 1.0
	return max(0.0, min(1.0, (now - st['start']) / st['time']))


# ----------------------------------------------------------------------
# プリセットの変換 (純粋な関数)
# ----------------------------------------------------------------------
def presetFromV2(data):
	"""version 2 以前 (Control ページの Preset 機能) のファイルを version 4 の形にする"""
	out = {}
	if 'cam3d' in data:
		out['cameras_3d'] = data['cam3d'].get('blocks', [])
	if 'cam2d' in data:
		out['cameras_2d'] = [{(k[:-2] if k.endswith('2d') else k): v for k, v in b.items()}
							 for b in data['cam2d'].get('blocks', [])]
	if 'group' in data:
		out['groups'] = [b.get('label', b.get('name', '')) for b in data['group'].get('blocks', [])]
	pars = data.get('pars', {})
	if pars:
		out['switch_3d'] = {k: v for k, v in pars.items() if k.startswith('S3d')}
		out['switch_2d'] = {k: v for k, v in pars.items() if k.startswith('S2d')}
		out['impact'] = {k: v for k, v in pars.items() if k.startswith('I3d') or k.startswith('I2d')}
	return out


def presetFromV4(data, dim):
	"""version 4 以前 (3D / 2D が 1 つの camera_rig) のファイルから、次元 dim の部分を version 5 の形で取り出す。
	   S3d<x> / S2d<x> -> Sw<x>、I3d<x> / I2d<x> -> Imp<x> (Pulse の I<dim>impact は除く)"""
	out = {}
	if data.get('cameras_' + dim) is not None:
		out['cameras'] = data['cameras_' + dim]
	g = data.get('groups_' + dim)
	if g is None:
		g = data.get('groups')                  # version 3 以前: グループは 3D / 2D 共通
	if g is not None:
		out['groups'] = g
	sw = data.get('switch_' + dim)
	if isinstance(sw, dict):
		pre = 'S' + dim
		out['switch'] = {'Sw' + k[len(pre):]: v for k, v in sw.items() if k.startswith(pre)}
	im = data.get('impact')
	if isinstance(im, dict):
		pre = 'I' + dim
		out['impact'] = {'Imp' + k[len(pre):]: v for k, v in im.items()
						 if k.startswith(pre) and k[len(pre):] != 'impact'}
	return out


# version 5 以前の Motion Speed / Motion Amount -> モーションごとのパラメータ (基本名: 'speed' / 'amount' / 'product' = Speed x Amount)
_OLD_RATE_MAP = {
	'3d': (('orbitrate', 'product'), ('flyrate', 'speed'), ('flysway', 'amount'),
		   ('dollyrate', 'speed'), ('dollydepth', 'amount')),
	'2d': (('panrate', 'speed'), ('panamount', 'amount'), ('zoomrate', 'speed'), ('zoomamount', 'amount'),
		   ('floatrate', 'speed'), ('floatamount', 'amount')),
}
_OLD_CAM_KEYS = ('motionspeed', 'motionamount', 'orbitspeed', 'rollspeed', 'shake', 'shakespeed', 'shakeamount', 'dof', 'aperture', 'fov',
				  'rotaterate', 'hdrrotate')


def fixCamBlock(dim, b):
	"""プリセットのカメラのブロックを今の形に直す (古い Axis XYZ -> Orbitaxis、廃止したモーション名の読み替え、
	   Motion Speed / Motion Amount -> モーションごとの Speed / Amount。廃止した項目は消す)"""
	b = dict(b)
	if b.get('motion') == '2d_rotate':
		b['rotstrength'] = rotateToStrength(b)
	if dim == '3d' and 'orbitaxis' not in b and 'axisx' in b:
		b['orbitaxis'] = axisNameFromXYZ(b.get('axisx', 0), b.get('axisy', 0), b.get('axisz', 0))
	if 'motion' in b:
		b['motion'] = PRESET_MOTION_ALIAS.get(b['motion'], b['motion'])
	if 'motionspeed' in b or 'motionamount' in b:
		sp, am = b.get('motionspeed', 0.1), b.get('motionamount', 1.0)
		num = isinstance(sp, (int, float)) and isinstance(am, (int, float)) and not isinstance(sp, bool)
		src = {'speed': sp, 'amount': am, 'product': (float(sp) * float(am)) if num else sp}
		for key, kind in _OLD_RATE_MAP.get(dim, ()):
			if key not in b:
				b[key] = src[kind]
	for key in _OLD_CAM_KEYS:
		b.pop(key, None)
	return b


def rotateToStrength(b):
	"""廃止した 2D Rotate のブロック b (プリセットの dict) の回転の速さを Rotation Strength にする。
	   回転数 = Rotaterate (CORE 7 の開発版) または Motion Speed x Motion Amount (CORE 6 以前)。
	   Rotation Strength は一方向なので絶対値。今の Rotation Strength に足す (式のときは足せないので回転数の分だけ)"""
	def num(v):
		return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
	rev = num(b.get('rotaterate'))
	if rev is None:
		sp, am = num(b.get('motionspeed', 0.1)), num(b.get('motionamount', 1.0))
		rev = sp * am if sp is not None and am is not None else 0.0
	base = num(b.get('rotstrength', 0.0)) or 0.0
	return round(base + abs(rev) * 360.0 / ROT_RATE_DEG, 6)


def effectsFromCams(cams):
	"""version 6 以前のプリセット (FOV / Shake / DOF がカメラごと) から共通の effects を作る。
	   Shake / DOF のそれぞれ、有効になっている最初のカメラ (無ければ 1 台目) の値を使う。FOV は 1 台目"""
	if not cams:
		return {}

	def first(flag):
		for b in cams:
			if isinstance(b, dict) and b.get(flag) is True:
				return b
		return cams[0] if isinstance(cams[0], dict) else {}

	out = {}
	if isinstance(cams[0], dict) and 'fov' in cams[0]:
		out['Fxfov'] = cams[0]['fov']
	for flag, keys in (('shake', (('shake', 'Fxshake'), ('shakespeed', 'Fxshakespeed'), ('shakeamount', 'Fxshakeamount'))),
					   ('dof', (('dof', 'Fxdof'), ('aperture', 'Fxaperture')))):
		b = first(flag)
		for old, new in keys:
			if old in b:
				out[new] = b[old]
	return out


# ----------------------------------------------------------------------
# 拡張の基底クラス (次元 1 つ分)
# ----------------------------------------------------------------------
class CameraRigBase:
	T = '3d'                      # 次元 ('3d' / '2d')。サブクラスで決める
	EXT_NAME = 'CameraRigBase'    # 拡張の名前 (= サブクラスのクラス名)
	TITLE = 'camera_rig'          # Textport / ポップアップの表示名

	def __init__(self, ownerComp):
		self.ownerComp = ownerComp
		self.state = self._newState()   # cur / prev / start / time / ease / snap
		self.groupNames = []            # 前回のグループ名の一覧 (名前の変更の検出用)
		self._camSig = None             # 前回のカメラの名前 (増減の検出用)
		self._warned = set()
		self._errSeen = set()
		self._rotAcc = []               # カメラごとの Rotation Strength の積み上げ角 (度)
		self._rotT = None               # 前回の積み上げの時刻 (秒)
		self._rotOut = []               # カメラごとの今の角度 (積み上げ角 + リセット中の残り)
		self._rotReset = None           # Reset Rotation の状態: start / dur / ease / from (リセット前の角度のリスト)
		self._snapKey = None
		self._snapVal = None
		self._jsonKey = {}              # 行 -> 最後に読んだ JSON の文字列 (acts / dirs のキャッシュ)
		self._jsonVal = {}
		self._inited = False            # Init が終わるまで、パラメータ / 表の変更は無視する
		self._pending = set()           # 次のフレームでまとめて同期するもの ('cams' / 'groups')
		self.acts = []                  # カメラごとの最後に切り替わった時刻
		self.dirs = []                  # カメラごとの往復の向き (今は常に +1)
		# インパクトの状態: start / dur / dir / peak (ピークでの Update を済ませた (または不要) か) /
		#   base = 確定済みの回転 (度) / add = 今のインパクトで足す回転 / attack / イージング (起こした瞬間の値)
		self.impact = {'start': 0.0, 'dur': 0.0, 'dir': 1.0, 'peak': True, 'base': 0.0, 'add': 0.0, 'attack': 0.25,
					   'aease': 'smooth', 'rease': 'expo_out', 'sease': 'smooth',
					   'rstart': 0.0, 'rdur': 0.0, 'rfrom': 0.0, 'rsease': 'smooth'}
		#   rstart / rdur / rfrom / rsease = 回転のリセット (Rotreset -> ResetSpin) の開始時刻 / 長さ / 開始時の回転 / イージング
		self._alt = 1.0                 # Impspindir = alternate 用の次の向き
		self._prevFwd = None            # 前フレームの出力の視線 (viewspeed 用。3D)
		self._prevFwdT = 0.0
		self._lastView = 0.0
		self._prevPos = None            # 前フレームの出力の位置 (speed 用)
		self._prevPosT = 0.0
		self._lastSpeed = 0.0
		self._eventFrame = -1           # _frameEvents を最後に実行した absTime.frame
		# 初期化は少し遅らせる (拡張の初期化中にオペレーターを作らない)
		runLater("op(args[0]).ext.%s.Init()" % self.EXT_NAME, ownerComp.path, frames=5)

	@staticmethod
	def _newState():
		return {'cur': 0, 'prev': 0, 'start': 0.0, 'time': 0.0, 'ease': 'smooth', 'snap': None}

	@property
	def is3d(self):
		return self.T == '3d'

	def _log(self, *msg):
		print('[%s]' % self.TITLE, *msg)

	def _warnOnce(self, key, msg):
		if key not in self._warned:
			self._warned.add(key)
			self._log(msg)

	def _errOnce(self, key, msg):
		if key not in self._errSeen:
			self._errSeen.add(key)
			self._log(msg)

	# ------------------------------------------------------------------
	# パラメータの読み書き
	# ------------------------------------------------------------------
	def _par(self, name):
		return getattr(self.ownerComp.par, name, None)

	def _val(self, name, default=None):
		p = self._par(name)
		if p is None:
			return default
		try:
			return p.eval()
		except Exception:
			return default

	def _seqCount(self, name):
		try:
			return int(getattr(self.ownerComp.seq, name).numBlocks)
		except Exception:
			p = self._par(name)
			try:
				return int(p.eval()) if p is not None else 0
			except Exception:
				return 0

	def _camPar(self, i, base):
		"""Sequence Cam のブロック i (0 始まり) のパラメータ 'Cam<i><base>'。無ければ seq.Cam.blocks[i].par.<Base>"""
		p = self._par('%s%d%s' % (CAM_SEQ, i, base))
		if p is None:
			try:
				p = getattr(getattr(self.ownerComp.seq, CAM_SEQ).blocks[i].par, base.capitalize(), None)
			except Exception:
				p = None
		return p

	def _cp(self, i, base, default=None):
		p = self._camPar(i, base)
		if p is None:
			return default
		try:
			return p.eval()
		except Exception:
			return default

	def _camCount(self):
		return self._seqCount(CAM_SEQ)

	def _camGroup(self, i):
		g = str(self._cp(i, 'group', NONE))
		return '' if g == NONE else g

	def _camName(self, k):
		"""カメラ COMP の名前 (k = 1 始まり)"""
		return 'cam%s_%d' % (self.T, k)

	def _outCamName(self):
		return 'cam_out_' + self.T

	# ------------------------------------------------------------------
	# 初期化 / 再同期
	# ------------------------------------------------------------------
	def Init(self):
		"""カメラ・グループ・メニューを現在のパラメータに合わせ、最初のカメラを選ぶ (ブレンドなし)"""
		self._inited = True
		self._ensureOutputCam()
		self._syncGroups(initial=True)
		self._syncCams(initial=True)
		self._mirrorIndex()
		self._applyEnable()
		self._writeState()
		self._log('init: %d cameras / %d groups' % (self._camCount(), len(self.groupNames)))

	def SyncAll(self):
		"""グループとカメラを現在のパラメータに合わせ直す (今のカメラは変えない)"""
		if not self._inited:
			self.Init()
			return
		self._camSig = None
		self._ensureOutputCam()
		self._syncGroups()
		self._syncCams()
		self._applyEnable()

	# ------------------------------------------------------------------
	# Parameter Execute DAT / DAT Execute DAT から呼ばれる
	# ------------------------------------------------------------------
	def OnParChange(self, par):
		if not self._inited:
			return
		name = par.name
		if _RE_CAM_PAR.match(name):
			self._requestSync('cams')
		elif _RE_GROUP_PAR.match(name):
			self._requestSync('groups')
		elif name == 'Swgroup':
			self._writeState()
		elif name == 'Swindex':
			self._onIndex()

	def OnPulse(self, par):
		if not self._inited and par.name != 'Rebuildcams':
			return
		name = par.name
		if name == 'Swupdate':
			self.Update()
		elif name == 'Impact':
			self.StartImpact()
		elif name == 'Reorderswap':
			self.SwapCams()
		elif name == 'Rotreset':
			self.ResetRotation()
		elif name == 'Reordersort':
			self.SortCamsByGroup()
		elif name == 'Reordergroupswap':
			self.SwapGroups()
		elif name == 'Rebuildcams':
			self.SyncAll()
		elif name == 'Checkrotation':
			self.CheckRotation()
		elif name == 'Jsonexport':
			self._presetCall(lambda: self.ExportJson(confirm=True))
		elif name == 'Jsonimport':
			self._presetCall(lambda: self.ImportJson(confirm=True))
		elif name == 'Jsonmerge':
			self._presetCall(self.MergeJson)

	def OnCamTable(self):
		"""Parameter DAT cam_pars の DAT Execute (onTableChange) から呼ばれる (Cam のブロックの増減)"""
		if self._inited:
			self._requestSync('cams')

	def OnGroupTable(self):
		"""Parameter DAT grp_pars の DAT Execute (onTableChange) から呼ばれる (Grp のブロックの増減)"""
		if self._inited:
			self._requestSync('groups')

	def _later(self, method, *args):
		"""この拡張のメソッドを次のフレームに実行する (cook の中で DAT / パラメータを書き換えないため)"""
		runLater("op(args[0]).ext.%s.%s(*args[1:])" % (self.EXT_NAME, method), self.ownerComp.path, *args)

	def _requestSync(self, what):
		"""カメラ / グループの同期を次のフレームに回す (what = 'cams' / 'groups')。
		   Sequence のブロックを消している最中 (コールバックの中) にカメラ COMP を消すと TD が落ちることがあるので、
		   COMP の作成・削除は必ずコールバックの外で行う。同じフレームの複数の通知は 1 回にまとめる"""
		if not self._pending:
			runLater("op(args[0]).ext.%s.FlushSync()" % self.EXT_NAME, self.ownerComp.path, frames=1)
		self._pending.add(what)

	def FlushSync(self):
		todo, self._pending = self._pending, set()
		if not self._inited:
			return
		if 'groups' in todo:
			self._syncGroups()
		if 'cams' in todo:
			self._syncCams()
			self._applyEnable()
		self._refreshSwapMenus()                 # 名前 / グループ / モーションの変更は _syncCams が早く抜けても反映する

	def _camPars(self, i, base):
		"""ブロック i の基本名 base のパラメータ (XYZ などの組は全部。Position -> positionx / y / z)"""
		p = self._camPar(i, base)
		if p is not None:
			return [p]
		out = []
		for c in 'xyzw':
			q = self._par('%s%d%s%s' % (CAM_SEQ, i, base, c))
			if q is not None:
				out.append(q)
		return out

	def _enableRules(self):
		return enableRules(self.T)

	def _applyEnable(self):
		"""カメラのパラメータの有効 / 無効を enableExpr で決める。式は全ブロックで共有なので、違うときだけブロック 0 に書く
		   (拡張はメニューが変わるたびに enable を書き換えない。パラメータのダイアログが作り直されないように)。
		   そのモーションの見出しの下のパラメータだけ有効。3D: Static は Distance 無効、Fly-through は Target / Focus OP 無効
		   (常に Look At)、それ以外は Target に合わせて Look At / Focus OP"""
		try:
			n = self._camCount()
			if n < 1:
				return
			for base, expr in self._enableRules():
				# 式が違うブロックがあれば (作り直した Sequence の古い定義など)、そのブロックで一度違う式にしてから書く
				# (書いたブロックと定義を共有しているブロックにも入る)
				for i in range(n):
					for p in self._camPars(i, base):
						if p.enableExpr != expr:
							p.enableExpr = 'True' if expr != 'True' else 'False'
							p.enableExpr = expr
		except Exception as e:
			self._errOnce('enable', 'cannot set parameter enable (further errors hidden): %r' % e)

	def _presetCall(self, fn):
		"""Export / Import JSON を実行し、結果をポップアップと Textport に出す (失敗しても理由をポップアップで出す)"""
		try:
			msg = fn()
		except Exception as e:
			self._log('preset failed:', e)
			self._popup('Preset failed.\n\n%s' % e)
			return
		if msg:
			self._popup(msg)

	def _confirm(self, msg, okLabel):
		"""ダイアログで確かめる (ボタン Cancel / okLabel。okLabel なら True。出せなければ False)"""
		try:
			k = ui.messageBox(self.TITLE, msg, buttons=['Cancel', okLabel])
		except Exception as e:
			self._log('cannot show confirm dialog (cancelled):', repr(e))
			return False
		return k == 1

	def _confirmOverwrite(self, path):
		"""既にあるファイルに書き出してよいか確かめる (Overwrite なら True)"""
		return self._confirm('The file already exists. Overwrite it?\n\n%s' % path, 'Overwrite')

	def _confirmImport(self, path, data):
		"""今のパラメータをファイルの内容で置き換えてよいか確かめる (Import なら True)"""
		parts = []
		if data.get('cameras') is not None:
			parts.append('cameras (%d now -> %d in file)' % (self._camCount(), len(data['cameras'])))
		if data.get('groups') is not None:
			parts.append('groups (%d now -> %d in file)' % (len(self.groupNames), len(data['groups'])))
		pages = [k.capitalize() for k in ('switch', 'impact', 'effects') if data.get(k)]
		if pages:
			parts.append(' / '.join(pages) + ' settings')
		msg = ('Import replaces the current parameters with the file:\n  %s\n\n'
			   'Unsaved changes will be lost. Continue?\n\n%s') % ('\n  '.join(parts) or '(nothing)', path)
		return self._confirm(msg, 'Import')

	def _popup(self, msg):
		try:
			ui.messageBox(self.TITLE, msg)
		except Exception as e:
			self._log('cannot show popup:', repr(e))

	# ------------------------------------------------------------------
	# グループ (メニューの項目: NONE + グループ名。個数が同じときの名前の変更は添字で対応させる)
	# ------------------------------------------------------------------
	@staticmethod
	def _unique(names):
		out = []
		for n in names:
			if n not in out:
				out.append(n)
		return out

	def _groupMenu(self):
		g = self._unique(self.groupNames)
		return [NONE] + g, ['(none)'] + g

	@staticmethod
	def _setMenu(p, names, labels, value):
		"""メニューの項目を差し替えて値を value (項目に無ければ先頭) にする。変えたら True"""
		if value not in names:
			value = names[0]
		same = list(p.menuNames) == list(names) and list(p.menuLabels) == list(labels)
		if same and p.eval() == value:
			return False
		if not same:
			p.menuNames = names
			p.menuLabels = labels
		p.val = value
		return True

	def _groupLabelPar(self, i):
		return self._par('%s%dlabel' % (GRP_SEQ, i))

	def _readGroupNames(self):
		raw = []
		for i in range(self._seqCount(GRP_SEQ)):
			p = self._groupLabelPar(i)
			raw.append(str(p.eval()) if p is not None else '')
		# 空の名前には Group<番号> を付ける (ブロックを足した直後など)
		used = {x for x in raw if x.strip()}
		for i, nm in enumerate(raw):
			if nm.strip():
				continue
			k = i + 1
			while 'Group%d' % k in used:
				k += 1
			auto = 'Group%d' % k
			used.add(auto)
			raw[i] = auto
			p = self._groupLabelPar(i)
			if p is not None:
				p.val = auto
		return raw

	def _syncGroups(self, initial=False):
		"""グループ名の一覧を読み直し、カメラの Group と Swgroup のメニューを合わせる"""
		new = self._readGroupNames()
		old = self.groupNames
		if not initial and new == old:
			return
		if len(set(new)) != len(new):
			self._warnOnce('dupgroup:' + '|'.join(new), 'duplicate group names (only the first is used): %s' % ', '.join(new))
		renames = {}
		if not initial and len(old) == len(new):
			renames = {o: n for o, n in zip(old, new) if o != n and o}
		valid = set(new)

		def remap(v):
			v = renames.get(v, v)
			return v if v in valid else NONE

		self.groupNames = new
		names, labels = self._groupMenu()
		items = []                     # 先に今の値を全部読んでからメニューを差し替える
		for i in range(self._camCount()):
			p = self._camPar(i, 'group')
			if p is not None:
				items.append((p, remap(str(p.eval()))))
		p = self._par('Swgroup')
		if p is not None:
			items.append((p, remap(str(p.eval()))))
		for p, v in items:
			self._setMenu(p, names, labels, v)
		self._refreshGroupSwapMenus()
		if renames:
			self._log('group renamed: %s' % ', '.join('%s -> %s' % kv for kv in renames.items()))
		self._writeState()

	def _applyCamGroupMenus(self, values=None):
		"""カメラのブロックの Group メニューを今のグループ名の一覧に合わせる (増えたブロックの修復)。
		   メニューの値は項目の番号で持たれ、メニューの定義は全ブロックで共有なので、項目を書き換える前に
		   全ブロックの値 (名前) を読んでおき、書き換えたあとに戻す (values = 先に読んだ値)"""
		names, labels = self._groupMenu()
		ps = [p for p in (self._camPar(i, 'group') for i in range(self._camCount())) if p is not None]
		vals = values if values is not None else [str(p.eval()) for p in ps]
		for p, v in zip(ps, vals):
			self._setMenu(p, names, labels, v if v in names else NONE)

	def _applyAllGroupMenus(self):
		"""Group / Swgroup / Swap Group A・B のメニューを今のグループ名に合わせる (値は名前で保つ)"""
		cams = [str(p.eval()) for p in (self._camPar(i, 'group') for i in range(self._camCount())) if p is not None]
		sw = self._par('Swgroup')
		swv = str(sw.eval()) if sw is not None else None
		self._applyCamGroupMenus(cams)
		names, labels = self._groupMenu()
		if sw is not None:
			self._setMenu(sw, names, labels, swv if swv in names else NONE)
		self._refreshGroupSwapMenus()

	def _refreshGroupSwapMenus(self):
		"""Swap Group A / B (Reordergroupa / Reordergroupb) のメニュー = グループ名 (Groups ページの順)。
		   グループが変わったときだけ呼ぶ (メニューの項目を書き換えるとダイアログのスクロールが先頭に戻るため)"""
		g = self._unique(self.groupNames)
		names = g if g else [NONE]
		labels = g if g else ['(none)']
		for pname, k in (('Reordergroupa', 0), ('Reordergroupb', 1)):
			p = self._par(pname)
			if p is None or not p.isMenu:
				continue
			v = str(p.eval())
			self._setMenu(p, names, labels, v if v in names else names[min(k, len(names) - 1)])

	def _activeGroup(self):
		g = str(self._val('Swgroup', NONE))
		return '' if g == NONE else g

	def _groupNumber(self):
		"""Active Group の番号 (1 始まり。無ければ 0)"""
		g = self._activeGroup()
		return self.groupNames.index(g) + 1 if g in self.groupNames else 0

	# ------------------------------------------------------------------
	# カメラの生成と削除
	# ------------------------------------------------------------------
	def _ensureOutputCam(self):
		name = self._outCamName()
		cam = self.ownerComp.op(name)
		if cam is None:
			cam = self.ownerComp.create(cameraCOMP, name)
			self._placeNode(cam, CAM_COL_X, CAM_TOP_Y)
		self._configCam(cam, 0, 'outs')

	def _placeNode(self, o, x, y):
		"""新しく作ったノード o を (x, y) に置く。重なるときは空くまで下へずらす"""
		others = [c for c in self.ownerComp.children if c is not o]
		w = getattr(o, 'nodeWidth', 160) or 160
		h = getattr(o, 'nodeHeight', 120) or 120
		for _ in range(500):
			hit = False
			for c in others:
				cw = getattr(c, 'nodeWidth', 160) or 160
				ch = getattr(c, 'nodeHeight', 120) or 120
				if x < c.nodeX + cw + CAM_GAP and c.nodeX < x + w + CAM_GAP and \
				   y < c.nodeY + ch + CAM_GAP and c.nodeY < y + h + CAM_GAP:
					hit = True
					break
			if not hit:
				break
			y -= CAM_ROW_H
		o.nodeX = x
		o.nodeY = y

	def _configCam(self, cam, idx, chop):
		"""カメラの位置・回転・fov・orthowidth を CHOP (chop = 'outs' / 'cams') の式にする (idx = サンプル番号)"""
		ortho = not self.is3d
		par = cam.par
		for pname, ch in CAM_EXPR_MAP:
			p = getattr(par, pname, None)
			if p is None:
				self._warnOnce('nopar:' + pname, 'Camera COMP has no parameter %s' % pname)
				continue
			e = "parent().op('%s')['%s'][%d]" % (chop, ch, idx)
			if p.mode != ParMode.EXPRESSION or p.expr != e:
				p.expr = e
				p.mode = ParMode.EXPRESSION
		p = getattr(par, 'rord', None)
		if p is not None:
			if ROT_ORDER in list(p.menuNames):
				if p.eval() != ROT_ORDER:
					p.val = ROT_ORDER
			else:
				self._warnOnce('rord', 'rord menu has no %s: %s' % (ROT_ORDER, list(p.menuNames)))
		p = getattr(par, 'projection', None)
		if p is not None:
			names = list(p.menuNames)
			want = [n for n in (('ortho', 'orthographic') if ortho else ('perspective',)) if n in names]
			if not want:
				key = 'ortho' if ortho else 'persp'
				want = [n for n in names if key in n.lower()]
			if want:
				if p.eval() != want[0]:
					p.val = want[0]
			else:
				self._warnOnce('proj', 'projection menu has no matching projection: %s' % names)

	def _syncCams(self, initial=False):
		"""Sequence Cam のブロックの数・名前に合わせて cam<T>_<n> を作る / 消す。今のカメラが消えたら付け替える"""
		n = self._camCount()
		names = [str(self._cp(i, 'name', '')) for i in range(n)]
		sig = tuple(names)
		extra = []
		for c in self.ownerComp.children:
			m = _RE_CAM_NAME.match(c.name)
			if m and m.group(1) == self.T and int(m.group(2)) > n:
				extra.append(c)
		missing = [k for k in range(1, n + 1) if self.ownerComp.op(self._camName(k)) is None]
		if not initial and sig == self._camSig and not extra and not missing:
			return
		for c in extra:
			c.destroy()
		for k in range(1, n + 1):
			cname = self._camName(k)
			cam = self.ownerComp.op(cname)
			if cam is None:
				cam = self.ownerComp.create(cameraCOMP, cname)
				self._placeNode(cam, CAM_COL_X, CAM_TOP_Y - CAM_ROW_H * k)
			self._configCam(cam, k - 1, 'cams')
			cam.comment = names[k - 1]
		self._camSig = sig
		self._applyCamGroupMenus()
		now = absTime.seconds
		st = self.state
		if initial:
			self.acts = [now] * n
			self.dirs = [1.0] * n
		else:
			self._fitActs(n, now)
		if initial:
			st.update(cur=1 if n >= 1 else 0, prev=0, start=now, time=0.0, snap=None)
		elif st['cur'] and not 1 <= st['cur'] <= n:
			c = self._candidates()
			lost = st['cur']
			st.update(cur=c[0] if c else 0, prev=0, start=now, time=0.0, snap=None)
			self._log('camera %d was removed, switched to %s' % (lost, st['cur'] or '(none)'))
		elif st['cur'] == 0:
			c = self._candidates()
			if c:
				st.update(cur=c[0], prev=0, start=now, time=0.0, snap=None)
		if st['prev'] and not 1 <= st['prev'] <= n:
			st['prev'] = 0
			st['snap'] = None
		self._mirrorIndex()
		self._writeState()

	# ------------------------------------------------------------------
	# スイッチ
	# ------------------------------------------------------------------
	def _candidates(self):
		"""Active Group に入っているカメラ (番号 = 1 始まり、ブロックの順)"""
		g = self._activeGroup()
		if not g:
			return []
		return [i + 1 for i in range(self._camCount()) if self._camGroup(i) == g]

	def Update(self, blendTime=None, ease=None):
		"""Order に従って次のカメラへ切り替える (blendTime / ease を渡すと Switch の設定の代わりに使う)"""
		cands = self._candidates()
		if not cands:
			self._warnOnce('nocand:' + self._activeGroup(),
						   'Active Group "%s" has no cameras (Update does nothing)' % (self._activeGroup() or '(none)'))
			return
		cur = self.state['cur']
		order = str(self._val('Sworder', 'asc'))
		if order == 'desc':
			before = [c for c in cands if c < cur]
			new = before[-1] if before else cands[-1]
		elif order == 'random':
			pool = [c for c in cands if c != cur]
			new = random.choice(pool) if pool else cur
		else:
			after = [c for c in cands if c > cur]
			new = after[0] if after else cands[0]
		self.Switch(new, blendTime, ease)

	def _fitActs(self, n, now):
		a, d = self.acts, self.dirs
		while len(a) < n:
			a.append(now)
		while len(d) < n:
			d.append(1.0)
		del a[n:]
		del d[n:]

	def _onIndex(self):
		"""Swindex (0 始まり) が変わったとき。内部のカメラ番号 cur は 1 始まり"""
		v = self._val('Swindex', 0)
		try:
			v = int(v) + 1
		except Exception:
			return
		if v == self.state['cur']:
			return
		if 1 <= v <= self._camCount():
			self.Switch(v)
		else:
			self._log('Index %d ignored (no camera in that block)' % (v - 1))
			self._mirrorIndex()

	def _mirrorIndex(self):
		"""Swindex を今のカメラのブロック番号に合わせる (同じ番号をもう一度指定しても戻れるように)"""
		p = self._par('Swindex')
		if p is None:
			return
		want = max(0, self.state['cur'] - 1)
		try:
			if p.mode == ParMode.CONSTANT and int(p.eval()) != want:
				p.val = want
		except Exception:
			pass

	def Switch(self, new, blendTime=None, ease=None, dirSign=None):
		"""カメラを new (カメラ番号) に切り替える。ブレンドの途中なら、その時点の見え方からブレンドする"""
		st = self.state
		if new == st['cur']:
			return
		now = absTime.seconds
		if blendTime is None:
			blendTime = float(self._val('Swblendtime', 1.0))
		if ease is None:
			ease = str(self._val('Swblendease', 'smooth'))
		blendTime = max(0.0, blendTime)
		running = st['cur'] != 0 and st['time'] > 0.0 and (now - st['start']) < st['time']
		snap = self._captureOut() if running else None
		st['prev'] = st['cur']
		st['cur'] = new
		st['start'] = now
		st['time'] = blendTime
		st['ease'] = ease if ease in EASES else 'smooth'
		st['snap'] = snap
		self._fitActs(self._camCount(), now)
		if 1 <= new <= len(self.acts):
			self.acts[new - 1] = now
			self.dirs[new - 1] = 1.0 if dirSign is None else float(dirSign)
		self._mirrorIndex()
		self._writeState()

	def _captureOut(self):
		"""今のブレンド結果 (インパクトを掛ける前) を dict で返す。取れなければ None"""
		try:
			o = self._blendOut(absTime.seconds, self.ownerComp.op('cams'))
			if o is not None:
				return {k: float(o[k]) for k in BLEND_KEYS}
		except Exception as e:
			self._errOnce('capture', 'cannot capture blend result (using outs values): %r' % e)
		outs = self.ownerComp.op('outs')
		if outs is None or outs.numSamples < 1:
			return None
		d = {}
		for k in BLEND_KEYS:
			ch = outs[k]
			if ch is None:
				return None
			d[k] = float(ch[0])
		return d

	# ------------------------------------------------------------------
	# 状態 (rig_state) の書き込みと読み込み
	# ------------------------------------------------------------------
	def _writeState(self):
		dat = self.ownerComp.op('rig_state')
		if dat is None:
			return
		st = self.state
		rows = [['key', 'value']]
		for key in STATE_ROWS:
			if key == 'snap':
				v = json.dumps(st['snap']) if st['snap'] else ''
			elif key == 'group':
				v = self._groupNumber()
			elif key == 'count':
				v = self._camCount()
			elif key == 'acts':
				v = json.dumps(self.acts)
			elif key == 'dirs':
				v = json.dumps(self.dirs)
			else:
				v = st[key]
			rows.append([key, str(v)])
		dat.clear()
		for r in rows:
			dat.appendRow(r)
		self._refreshSwapMenus()

	def _swapItems(self):
		"""Swap A / B のメニューの (項目名, ラベル)。全カメラ (ブロックの順)。項目名 = ブロック番号 (0 始まり)、
		   ラベル = 'ブロック番号: カメラ名'。カメラが無ければ NONE (ラベル (none)) だけ。
		   グループ・モーションでは絞らない / ラベルに入れない (それらを変えるたびにメニューの項目が変わると、
		   パラメータのダイアログが作り直されてスクロールが先頭に戻る)"""
		names, labs = [], []
		for i in range(self._camCount()):
			names.append(str(i))
			labs.append('%d: %s' % (i, self._cp(i, 'name', '')))
		return (names, labs) if names else ([NONE], ['(none)'])

	def _refreshSwapMenus(self):
		"""Swap A / B (Reordera / Reorderb) のメニューを今の Active Group のカメラに合わせる (変わったときだけ書く)。
		   値は、新しい一覧にあればそのまま、なければ A = 1 つ目 / B = 2 つ目 (無ければ 1 つ目)"""
		try:
			names, labs = self._swapItems()
			table = self.ownerComp.op('swap_menu')
			if table is not None:
				# 項目は menuSource (swap_menu) から読むので、表だけを書き換える (メニューの定義は書き換えない)
				rows = [['name', 'label']] + [[n, l] for n, l in zip(names, labs)]
				cur = [[c.val for c in r] for r in table.rows()]
				if cur != rows:
					table.clear()
					table.appendRows(rows)
			for pname, k in (('Reordera', 0), ('Reorderb', 1)):
				p = self._par(pname)
				if p is None or not p.isMenu:
					continue
				v = str(p.eval())
				want = v if v in names else names[min(k, len(names) - 1)]
				if table is not None and p.menuSource:
					if p.eval() != want:
						p.val = want
				else:
					self._setMenu(p, names, labs, want)
		except Exception as e:
			self._errOnce('swapmenu', 'cannot update Swap A / B menus (further errors hidden): %r' % e)

	def _readState(self):
		"""rig_state から状態を読む (毎フレーム呼ばれる)。読めなければ空の状態"""
		dat = self.ownerComp.op('rig_state')
		out = {'cur': 0, 'prev': 0, 'start': 0.0, 'time': 0.0, 'ease': 'smooth', 'snap': None, 'group': 0, 'count': 0,
			   'acts': [], 'dirs': []}
		if dat is None or dat.numRows <= len(STATE_ROWS):
			return out
		try:
			def cell(key):
				return dat[STATE_ROW[key], 1].val
			out['cur'] = int(float(cell('cur')))
			out['prev'] = int(float(cell('prev')))
			out['start'] = float(cell('start'))
			out['time'] = float(cell('time'))
			out['ease'] = cell('ease')
			out['group'] = int(float(cell('group')))
			out['count'] = int(float(cell('count')))
			s = cell('snap')
			if s:
				if self._snapKey != s:
					self._snapKey = s
					self._snapVal = json.loads(s)
				out['snap'] = self._snapVal
			for key in ('acts', 'dirs'):
				s = cell(key)
				if s:
					if self._jsonKey.get(key) != s:
						self._jsonKey[key] = s
						self._jsonVal[key] = json.loads(s)
					out[key] = self._jsonVal[key]
		except Exception as e:
			self._errOnce('readstate', 'cannot read rig_state: %r' % e)
		return out

	# ------------------------------------------------------------------
	# 毎フレームの計算 (Script CHOP の onCook から呼ばれる)
	# ------------------------------------------------------------------
	def _target(self, i, motion=''):
		"""3D カメラ i の注視点。Target = focusop で Focus OP の中心が取れればそれ、そうでなければ Look At。
		   Fly-through は常に Look At"""
		o = None
		if motion != '3d_flythrough' and str(self._cp(i, 'target', 'lookat')) == 'focusop':
			o = self._cp(i, 'focusop', None)
		if o is not None:
			c = self._opCenter(o)
			if c is not None:
				return c
		return (float(self._cp(i, 'lookatx', 0.0)), float(self._cp(i, 'lookaty', 0.0)), float(self._cp(i, 'lookatz', 0.0)))

	@staticmethod
	def _xform(m, p):
		r = m * tdu.Position(p[0], p[1], p[2])
		return (float(r.x), float(r.y), float(r.z))

	def _opCenter(self, o):
		"""OP の中心 (ワールド座標)。SOP / POP / Geometry COMP。それ以外は None (Look At を使う)"""
		try:
			fam = o.family
			if fam in ('SOP', 'POP'):
				c = o.center
				p = (float(c[0]), float(c[1]), float(c[2]))
				m = getattr(o.parent(), 'worldTransform', None)
				return self._xform(m, p) if m is not None else p
			if fam == 'COMP':
				m = o.worldTransform
				inner = getattr(o, 'renderOP', None) or getattr(o, 'displayOP', None)
				if inner is not None and hasattr(inner, 'center'):
					c = inner.center
					return self._xform(m, (float(c[0]), float(c[1]), float(c[2])))
				return self._xform(m, (0.0, 0.0, 0.0))
		except Exception as e:
			self._warnOnce('focusexc:' + o.path, 'cannot get center of Focus OP %s (using Look At): %r' % (o.path, e))
			return None
		self._warnOnce('focusfam:' + o.path, 'Focus OP %s (%s) is not supported (SOP / POP / Geometry COMP only), using Look At' % (o.path, o.family))
		return None

	def _rateAmt(self, i, motion):
		"""今のモーションの Speed / Amount (MOTION_RATE)。無いモーションは (0, 0)"""
		spec = MOTION_RATE.get(motion)
		if spec is None:
			return 0.0, 0.0
		(rn, rd), am = spec
		rate = float(self._cp(i, rn, rd))
		amt = float(self._cp(i, am[0], am[1])) if am else 1.0
		return rate, amt

	def _phase(self, i, motion):
		"""今のモーションの Phase (度。MOTION_PHASE)。無いモーションは 0"""
		base = MOTION_PHASE.get(motion)
		return float(self._cp(i, base, 0.0)) if base else 0.0

	def _rollAngle(self, i):
		"""カメラ i に掛けるロールの角度 = Rotation Strength で積み上げた角度 + Rotation Offset (度)。
		   Reset Rotation は積み上げた分だけを 0 に戻す (Offset の角度は残る)"""
		return wrap180(self._rotAngle(i) + float(self._cp(i, 'rotoffset', 0.0)))

	def _effects(self):
		"""共通の FOV / Shake / DOF (Effects ページ)"""
		return dict(fov=float(self._val('Fxfov', 45.0)),
					shake=bool(self._val('Fxshake', False)),
					shakeAmt=float(self._val('Fxshakeamount', 0.5)),
					shakeSpeed=float(self._val('Fxshakespeed', 1.0)),
					dof=1.0 if self._val('Fxdof', False) else 0.0,
					aperture=float(self._val('Fxaperture', 0.5)))

	def _cam3dArgs(self, i, fx=None):
		"""3D カメラ i の solve3d の引数 (t 以外)"""
		motion = str(self._cp(i, 'motion', ''))
		rate, amt = self._rateAmt(i, motion)
		fx = fx or self._effects()
		return dict(motion=motion, rate=rate, amt=amt, phase=self._phase(i, motion),
					dist=float(self._cp(i, 'distance', 10.0)),
					fov=fx['fov'],
					rot=self._rollAngle(i),
					tgt=self._target(i, motion),
					staticPos=self._staticPos(i),
					shake=fx['shake'], shakeAmt=fx['shakeAmt'], shakeSpeed=fx['shakeSpeed'],
					axis=axisVec(self._cp(i, 'orbitaxis', 'y')),
					axisOffset=float(self._cp(i, 'axisoffset', 2.5)),
					theta=float(self._cp(i, 'theta', 0.0)),
					phi=float(self._cp(i, 'phi', 15.0)))

	def _staticPos(self, i):
		"""3D: Static の固定位置 (Position)。Position が無い古いブロックは None (基準の位置を使う)"""
		if self._camPar(i, 'positionx') is None:
			return None
		return (float(self._cp(i, 'positionx', 0.0)), float(self._cp(i, 'positiony', 0.0)), float(self._cp(i, 'positionz', 0.0)))

	def _rotAngle(self, i):
		if i < len(self._rotOut):
			return self._rotOut[i]
		return self._rotAcc[i] if i < len(self._rotAcc) else 0.0

	def ResetRotation(self, time=None, ease=None):
		"""Rotation Strength で足した角度を全カメラ 0 度へ戻し、インパクトで足した回転 (Spin) も 0 へ戻す (Rotreset)。
		   time 秒かけて ease で戻す (0 = すぐ)。
		   戻している間も Rotation Strength の回転は続く (0 から足し直した角度に、残りの角度を ease で減らして足す)"""
		if time is None:
			time = float(self._val('Rotresettime', 0.5))
		if ease is None:
			ease = str(self._val('Rotresetease', 'smooth'))
		self.ResetSpin(time, ease)
		n = self._camCount()
		cur = [self._rotAngle(i) for i in range(n)]
		self._rotAcc = [0.0] * n
		if time <= 0.0:
			self._rotReset = None
			self._rotOut = [0.0] * n
		else:
			self._rotReset = {'start': absTime.seconds, 'dur': float(time), 'ease': ease if ease in EASES else 'smooth',
							  'from': cur}
		self._log('reset rotation and impact spin (%d cameras, %.2f s)' % (n, max(time, 0.0)))

	def _stepRot(self, n, now):
		"""Rotation Strength の角度を一方向に積み上げる (角速度 = Strength x ROT_RATE_DEG 度/秒)"""
		dt = 0.0 if self._rotT is None else min(max(now - self._rotT, 0.0), ROT_DT_MAX)
		self._rotT = now
		acc = self._rotAcc[:n] + [0.0] * max(0, n - len(self._rotAcc))
		for i in range(n):
			try:
				acc[i] = wrap180(acc[i] + float(self._cp(i, 'rotstrength', 0.0)) * ROT_RATE_DEG * dt)
			except Exception:
				pass
		self._rotAcc = acc
		out = list(acc)
		rr = self._rotReset
		if rr is not None:
			x = (now - rr['start']) / rr['dur'] if rr['dur'] > 0 else 1.0
			if x >= 1.0:
				self._rotReset = None
			else:
				k = 1.0 - _ease(rr['ease'], max(0.0, x))
				fr = rr['from']
				out = [wrap180(acc[i] + (fr[i] if i < len(fr) else 0.0) * k) for i in range(n)]
		self._rotOut = out

	def _computeCam(self, i, now, fx=None):
		"""ブロック i の cams の 1 サンプル分 (CAM_CHANS の dict)。fx = 共通の Shake / DOF (_effects)"""
		if self.is3d:
			fx = fx or self._effects()
			kw = self._cam3dArgs(i, fx)
			pos, tg, fv, roll = solve3d(t=now, **kw)
			ortho = max(kw['dist'], 1e-6)
			focus = math.sqrt(sum((pos[k] - tg[k]) ** 2 for k in range(3)))
			aperture, dof = fx['aperture'], fx['dof']
		else:
			motion = str(self._cp(i, 'motion', ''))
			rate, amt = self._rateAmt(i, motion)
			x, y, w, rz = solve2d(motion, now, float(self._cp(i, 'distance', 2.0)), self._rollAngle(i), rate, amt,
								  self._phase(i, motion))
			pos, tg, fv, roll = [x, y, CAM2D_Z], [x, y, 0.0], 45.0, rz
			ortho = w
			focus = CAM2D_Z
			aperture, dof = 0.0, 0.0
		rx, ry, rzv = lookAngles(pos, tg, roll)
		return {'tx': pos[0], 'ty': pos[1], 'tz': pos[2], 'rx': rx, 'ry': ry, 'rz': rzv,
				'fov': fv, 'ortho': ortho, 'tgtx': tg[0], 'tgty': tg[1], 'tgtz': tg[2], 'roll': rzv,
				'focus': focus, 'aperture': aperture, 'dof': dof, 'valid': 1.0}

	def CookCams(self, scriptOp):
		"""Script CHOP「cams」: カメラ 1 台 = 1 サンプル"""
		now = absTime.seconds
		n = self._camCount()
		self._stepRot(n, now)
		fx = self._effects() if self.is3d else None
		rows = []
		for i in range(n):
			try:
				rows.append(self._computeCam(i, now, fx))
			except Exception as e:
				self._errOnce('cam%d' % i, 'camera %d failed to compute (further errors hidden): %r' % (i + 1, e))
				d = defaultOut()
				d.update(valid=0.0)
				rows.append(d)
		scriptOp.clear()
		size = max(1, n)
		scriptOp.numSamples = size
		dflt = defaultOut()
		for name in CAM_CHANS:
			ch = scriptOp.appendChan(name)
			for k in range(size):
				if k < n:
					ch[k] = rows[k][name]
				else:
					ch[k] = 0.0 if name == 'valid' else dflt.get(name, 0.0)

	def _camFromCams(self, cams, k):
		"""cams のカメラ k (1 始まり) の値。無い / valid でなければ None"""
		if cams is None or k < 1 or k > cams.numSamples:
			return None
		d = {}
		for name in CAM_CHANS:
			ch = cams[name]
			if ch is None:
				return None
			d[name] = float(ch[k - 1])
		if d['valid'] < 0.5:
			return None
		return d

	def _blendOut(self, now, cams, st=None):
		"""ブレンド後の出力 (インパクトを掛ける前)。cur のカメラが無ければ None"""
		if st is None:
			st = self._readState()
		to = self._camFromCams(cams, st['cur'])
		if to is None:
			return None
		x = blendProgress(st, now)
		if x < 1.0:
			frm = st['snap'] if st['snap'] else self._camFromCams(cams, st['prev'])
			if frm is not None:
				return finishOut(blendCams(frm, to, _ease(st['ease'], x)))
		return {k: to[k] for k in OUT_CHANS}

	def _outFor(self, now, cams):
		"""ブレンドしたあとにインパクトを掛ける"""
		o = self._blendOut(now, cams)
		if o is None:
			return defaultOut()
		env = self._impactEnv(now)
		spin = self._impactSpin(now)
		if env > 0.0 or spin != 0.0:
			k = impactZoom(float(self._val('Impzoom', 0.0)), env)
			o = impactOut3d(o, k, spin) if self.is3d else impactOut2d(o, k, spin)
		return o

	def CookOuts(self, scriptOp):
		"""Script CHOP「outs」: 1 サンプル (ブレンド + インパクト後)"""
		now = absTime.seconds
		self._tickEvents(now)
		try:
			row = self._outFor(now, self.ownerComp.op('cams'))
		except Exception as e:
			self._errOnce('outs', 'outs failed to compute (further errors hidden): %r' % e)
			row = defaultOut()
		scriptOp.clear()
		scriptOp.numSamples = 1
		for name in OUT_CHANS:
			scriptOp.appendChan(name)[0] = row[name]

	def CookState(self, scriptOp):
		"""Script CHOP「state」: out2 に出す状態 (1 サンプル)"""
		now = absTime.seconds
		self._tickEvents(now)
		st = self._readState()
		vals = {'cam': st['cur'] - 1, 'prev': st['prev'] - 1, 'blend': blendProgress(st, now),
				'group': st['group'], 'count': st['count'], 'impact': self._impactEnv(now)}
		try:
			vals.update(self._posInfo(now))
		except Exception as e:
			self._errOnce('posinfo', 'position / direction / speed failed to compute (further errors hidden): %r' % e)
			vals.update(tx=0.0, ty=0.0, tz=0.0, rx=0.0, ry=0.0, rz=0.0, theta=0.0, phi=0.0, speed=0.0)
		if self.is3d:
			try:
				vals['viewspeed'] = self._viewSpeed(now)
			except Exception as e:
				self._errOnce('viewspeed', 'viewspeed failed to compute (further errors hidden): %r' % e)
				vals['viewspeed'] = 0.0
		scriptOp.clear()
		scriptOp.numSamples = 1
		for base, name in zip(STATE_BASE + (('viewspeed',) if self.is3d else ()), stateChans(self.T)):
			scriptOp.appendChan(name)[0] = float(vals[base])

	def _posInfo(self, now):
		"""出力 (outs) のカメラの位置・回転・注視点から見た向き (theta / phi)・位置の速さ (前フレームとの差分。同じ時刻なら前回の値)"""
		outs = self.ownerComp.op('outs')
		if outs is None or outs.numSamples < 1:
			return dict(tx=0.0, ty=0.0, tz=0.0, rx=0.0, ry=0.0, rz=0.0, theta=0.0, phi=0.0, speed=self._lastSpeed)
		v = {k: float(outs[k][0]) for k in ('tx', 'ty', 'tz', 'rx', 'ry', 'rz', 'tgtx', 'tgty', 'tgtz')}
		pos = (v['tx'], v['ty'], v['tz'])
		theta, phi = viewAngles(pos, (v['tgtx'], v['tgty'], v['tgtz']))
		if self._prevPos is None:
			self._prevPos, self._prevPosT = pos, now
		else:
			dt = now - self._prevPosT
			if dt > 1e-9:
				self._lastSpeed = math.sqrt(sum((a - b) ** 2 for a, b in zip(pos, self._prevPos))) / dt
				self._prevPos, self._prevPosT = pos, now
		return dict(tx=pos[0], ty=pos[1], tz=pos[2], rx=wrap180(v['rx']), ry=wrap180(v['ry']), rz=wrap180(v['rz']),
					theta=theta, phi=phi, speed=self._lastSpeed)

	# ------------------------------------------------------------------
	# インパクト (状態は拡張のメモリ self.impact)
	# ------------------------------------------------------------------
	def StartImpact(self):
		"""インパクトを今から起こす。途中なら最初からやり直す (回転は途中までの分を確定してから足すので飛ばない)"""
		now = absTime.seconds
		im = self.impact
		im['base'] = self._impactSpin(now)
		dur = max(0.01, float(self._val('Impduration', 1.0)))
		mode = str(self._val('Impspindir', 'alternate'))
		if mode == 'cw':
			d = 1.0
		elif mode == 'ccw':
			d = -1.0
		elif mode == 'random':
			d = random.choice((1.0, -1.0))
		else:
			d = self._alt
			self._alt = -d
		im.update(start=now, dur=dur, dir=d, peak=not bool(self._val('Impswitchpeak', False)),
				  add=d * float(self._val('Impspin', 60.0)), attack=float(self._val('Impattack', 0.25)),
				  aease=str(self._val('Impattackease', 'smooth')), rease=str(self._val('Impreleaseease', 'expo_out')),
				  sease=str(self._val('Impspinease', 'smooth')), rdur=0.0)   # リセットの途中なら、その時点の回転から続ける

	def _impactX(self, now):
		im = self.impact
		if im['dur'] <= 0.0:
			return 1.0
		return (now - im['start']) / im['dur']

	def _impactEnv(self, now):
		x = self._impactX(now)
		if x <= 0.0 or x >= 1.0:
			return 0.0
		im = self.impact
		return impactEnv(x, im['attack'], im['aease'], im['rease'])

	def _spinBase(self, now):
		"""確定済みの回転 (度)。リセットの途中なら、開始時の回転から 0 へ戻る途中の値"""
		im = self.impact
		if im['rdur'] > 0.0:
			x = (now - im['rstart']) / im['rdur']
			if x < 1.0:
				return im['rfrom'] * (1.0 - _ease(im['rsease'], x))
			im['rdur'] = 0.0
			im['base'] = 0.0
		return im['base']

	def _impactSpin(self, now):
		im = self.impact
		base = self._spinBase(now)
		if im['dur'] <= 0.0:
			return wrap180(base)
		return wrap180(base + im['add'] * impactSpinProgress(self._impactX(now), im['attack'], im['sease']))

	def ResetSpin(self, time=None, ease=None):
		"""インパクトで足した回転を 0 (基準の角度) に戻す。time 秒かけて ease で戻る (0 ならすぐ)。
		   ResetRotation (Rotreset) から呼ばれる (専用のパラメータ Impreset / Impresettime / Impresetease は v1.07 で廃止)。
		   回転は wrap180 済みなので近い向きに戻る。インパクトのズームの途中ならズームはそのまま続ける"""
		now = absTime.seconds
		cur = self._impactSpin(now)
		if time is None:
			time = float(self._val('Rotresettime', 0.5))
		if ease is None:
			ease = str(self._val('Rotresetease', 'smooth'))
		im = self.impact
		im.update(base=0.0, add=0.0)          # 今のインパクトの回転の続きも止める
		if time <= 0.0 or abs(cur) < 1e-9:
			im['rdur'] = 0.0
		else:
			im.update(rstart=now, rdur=float(time), rfrom=cur, rsease=ease if ease in EASES else 'smooth')

	# ------------------------------------------------------------------
	# カメラの入れ替え (Sequence Cam のブロック 2 つを入れ替える)
	# ------------------------------------------------------------------
	def _swapBlocks(self, seqName, a, b):
		"""Sequence seqName のブロック a と b (0 始まり) を入れ替える (値・式・バインドごと)"""
		lo, hi = sorted((a, b))
		getattr(self.ownerComp.seq, seqName).reorderBlocks(hi, lo)

	def _applyCamOrder(self, order):
		"""Cam のブロックを order (新しい位置 k に元のブロック order[k]) の並びにする。
		   今のカメラ / 直前のカメラ / ショット時間 / Rotation Strength の角度は新しい番号に付け替える (出力は飛ばない)"""
		n = len(order)
		cur = list(range(n))
		for k in range(n):
			if cur[k] != order[k]:
				j = cur.index(order[k])
				self._swapBlocks(CAM_SEQ, k, j)
				cur[k], cur[j] = cur[j], cur[k]
		newPos = {old + 1: k + 1 for k, old in enumerate(order)}
		st = self.state
		st['cur'] = newPos.get(st['cur'], st['cur'])
		st['prev'] = newPos.get(st['prev'], st['prev'])
		self._fitActs(n, absTime.seconds)
		rot = self._rotAcc[:n] + [0.0] * max(0, n - len(self._rotAcc))
		rout = self._rotOut[:n] + [0.0] * max(0, n - len(self._rotOut))
		self._rotOut = [rout[o] for o in order]
		if self._rotReset is not None:
			fr = self._rotReset['from'][:n] + [0.0] * max(0, n - len(self._rotReset['from']))
			self._rotReset['from'] = [fr[o] for o in order]
		self.acts = [self.acts[o] for o in order]
		self.dirs = [self.dirs[o] for o in order]
		self._rotAcc = [rot[o] for o in order]
		self._camSig = None                    # カメラ COMP のコメント (名前) を次の同期で付け直す
		self._requestSync('cams')
		self._applyEnable()
		self._mirrorIndex()
		self._writeState()

	def SwapCams(self, a=None, b=None):
		"""Sequence Cam のブロック a と b (0 始まり) を入れ替える (省略時は Reordera / Reorderb)。
		   ブロックの値は TD の reorderBlocks でまるごと入れ替わる。今のカメラ / 直前のカメラ / ショット時間は
		   入れ替え後の番号に付け替えるので、出力は飛ばない"""
		n = self._camCount()
		try:
			a = int(self._val('Reordera', 0) if a is None else a)
			b = int(self._val('Reorderb', 1) if b is None else b)
		except Exception:
			self._log('Swap: no cameras')
			return
		if a == b or not (0 <= a < n and 0 <= b < n):
			self._log('Swap: cannot swap blocks %d and %d (cameras are 0-%d)' % (a, b, n - 1))
			return
		order = list(range(n))
		order[a], order[b] = order[b], order[a]
		try:
			self._applyCamOrder(order)
		except Exception as e:
			self._log('Swap failed:', repr(e))
			return
		self._log('swapped camera blocks %d and %d' % tuple(sorted((a, b))))

	def _groupOrder(self):
		"""カメラのブロックをグループの並び (Groups ページのブロック順) にまとめた並び。同じグループの中は今の順、
		   どのグループにも入っていないカメラ ((none) / 無い名前) は最後"""
		groups = self._unique(self.groupNames)
		rank = {g: k for k, g in enumerate(groups)}
		n = self._camCount()
		return sorted(range(n), key=lambda i: (rank.get(self._camGroup(i), len(groups)), i))

	def SortCamsByGroup(self):
		"""カメラのブロックをグループの並びにまとめる (Reordersort)"""
		order = self._groupOrder()
		if order == list(range(len(order))):
			self._log('Sort: cameras are already sorted by group')
			return False
		try:
			self._applyCamOrder(order)
		except Exception as e:
			self._log('Sort failed:', repr(e))
			return False
		self._log('sorted cameras by group')
		return True

	def SwapGroups(self, a=None, b=None):
		"""グループ a と b (名前。省略時は Reordergroupa / Reordergroupb) を入れ替える。
		   Groups ページのブロックの並びを入れ替え、カメラのブロックもグループの並びにまとめ直す
		   (グループ a のカメラのまとまりと b のまとまりが入れ替わる)。カメラの Group / Active Group は名前なので変わらない"""
		names = self._unique(self.groupNames)
		if len(names) < 2:
			self._log('Swap Groups: needs 2 or more groups')
			return
		a = str(self._val('Reordergroupa', '') if a is None else a)
		b = str(self._val('Reordergroupb', '') if b is None else b)
		if a == b or a not in self.groupNames or b not in self.groupNames:
			self._log('Swap Groups: cannot swap groups %r and %r' % (a, b))
			return
		ia, ib = self.groupNames.index(a), self.groupNames.index(b)
		try:
			self._swapBlocks(GRP_SEQ, ia, ib)
		except Exception as e:
			self._log('Swap Groups failed:', repr(e))
			return
		self.groupNames = self._readGroupNames()      # 名前は同じで並びだけ変わる (改名として扱わない)
		self._applyAllGroupMenus()
		self._requestSync('groups')
		self.SortCamsByGroup()
		self._writeState()
		self._log('swapped groups %s and %s' % (a, b))

	def _tickEvents(self, now):
		"""_frameEvents を 1 フレームに 1 回だけ実行する (outs と state の両方から呼ぶ)"""
		if not self._inited:
			return
		f = absTime.frame
		if f == self._eventFrame:
			return
		self._eventFrame = f
		try:
			self._frameEvents(now)
		except Exception as e:
			self._errOnce('events', 'per-frame event check failed (further errors hidden): %r' % e)

	def _frameEvents(self, now):
		"""Impswitchpeak: いちばん引いた瞬間に Update (ブレンド 0)。Update は次のフレームに回す"""
		im = self.impact
		if not im['peak'] and self._impactX(now) >= im['attack']:
			im['peak'] = True
			self._later('Update', 0.0)

	def _viewSpeed(self, now):
		"""3D の出力の視線の角速度 (度/秒)。前フレームとの差分"""
		outs = self.ownerComp.op('outs')
		if outs is None or outs.numSamples < 1:
			return self._lastView
		v = {k: float(outs[k][0]) for k in ('tx', 'ty', 'tz', 'tgtx', 'tgty', 'tgtz')}
		f = [v['tgtx'] - v['tx'], v['tgty'] - v['ty'], v['tgtz'] - v['tz']]
		n = math.sqrt(sum(c * c for c in f))
		if n < 1e-9:
			return self._lastView
		f = [c / n for c in f]
		if self._prevFwd is None:
			self._prevFwd, self._prevFwdT = f, now
			return 0.0
		dt = now - self._prevFwdT
		if dt <= 1e-9:
			return self._lastView
		dot = max(-1.0, min(1.0, sum(a * b for a, b in zip(f, self._prevFwd))))
		self._lastView = math.degrees(math.acos(dot)) / dt
		self._prevFwd, self._prevFwdT = f, now
		return self._lastView

	# ------------------------------------------------------------------
	# プリセットの JSON 書き出し / 読み込み (ページ Preset。apcmini_led と同じ形式)
	#   {"format": "camera_rig_preset", "version": 6, "dim": "3d",
	#    "cameras": [{基本名: 値, ...}, ...], "groups": ["Group1", ...],
	#    "switch": {par 名: 値}, "impact": {par 名: 値}, "effects": {par 名: 値} (3D)}
	#   Pulse・Swindex・モーションの見出し (hdr*) は含まない。version 5 以前のカメラは fixCamBlock で今の形に直し、
	#   effects が無ければカメラごとの Shake / DOF から作る (effectsFromCams)
	#   式 / バインドのパラメータは値の代わりに {"expr": "式"} / {"bind": "バインド先"} で書き、読み込みで式 / バインドに戻す。
	#   値で書かれた項目を読み込むと、そのパラメータは定数 (Constant) になる
	#   読み込みはファイルの内容での置き換え (ブロックの数もファイルに合わせる)。無い項目は変更しない。
	#   全部の検証が通ってからパラメータを書き換える。version 4 以前 (3D / 2D が 1 つの camera_rig) は同じ次元の部分を読む
	# ------------------------------------------------------------------
	def _jsonPath(self, path=None):
		if path is None:
			path = str(self._val('Jsonfile', '') or '')
		if not path:
			raise ValueError('JSON File is empty')
		if not os.path.isabs(path):
			path = os.path.join(project.folder, path)
		return path

	@staticmethod
	def _toJson(v):
		if hasattr(v, 'path'):
			return v.path
		if isinstance(v, (bool, int, float, str)):
			return v
		return str(v)

	def _dumpPar(self, p):
		"""式なら {"expr": 式}、バインドなら {"bind": バインド先}。定数は OP / 文字列系は p.val の文字列、それ以外は評価した値
		   (Export モード = CHOP から書き込まれている値は、評価した値を定数として書く)"""
		mode = p.mode
		if mode == ParMode.EXPRESSION and p.expr:
			return {'expr': p.expr}
		if mode == ParMode.BIND and p.bindExpr:
			return {'bind': p.bindExpr}
		if p.style in ('OP', 'COMP', 'TOP', 'CHOP', 'SOP', 'POP', 'DAT', 'MAT', 'Str', 'StrMenu', 'File', 'Folder', 'Python'):
			return self._toJson(p.val if p.val is not None else '')
		return self._toJson(p.eval())

	@staticmethod
	def _isPulse(p):
		return bool(getattr(p, 'isPulse', False)) or p.style == 'Pulse'

	def _dumpBlocks(self, seqName, n):
		"""Sequence seqName の n ブロックの値を [{基本名: 値}, ...] にする"""
		rx = re.compile(r'^%s(\d+)(.+)$' % seqName)
		blocks = [{} for _ in range(n)]
		for p in self.ownerComp.customPars:
			m = rx.match(p.name)
			if not m or self._isPulse(p) or m.group(2).startswith('hdr'):
				continue
			i = int(m.group(1))
			if i < n:
				blocks[i][m.group(2)] = self._dumpPar(p)
		return blocks

	def _dumpPage(self, pageName):
		out = {}
		for pg in self.ownerComp.customPages:
			if pg.name != pageName:
				continue
			for p in pg.pars:
				if self._isPulse(p) or p.style == 'Header' or p.name in PRESET_SKIP:
					continue
				out[p.name] = self._dumpPar(p)
		return out

	def ExportJson(self, path=None, confirm=False):
		"""プリセットを JSON に書き出す。confirm = True (Export JSON のボタン) なら、既にあるファイルは
		   上書きしてよいかダイアログで確かめる (Cancel なら書かずに None を返す)"""
		path = self._jsonPath(path)
		if confirm and os.path.exists(path) and not self._confirmOverwrite(path):
			self._log('export cancelled (file exists):', path)
			return None
		cams = self._dumpBlocks(CAM_SEQ, self._camCount())
		groups = [str(p.eval()) if p is not None else '' for p in
				  (self._groupLabelPar(i) for i in range(self._seqCount(GRP_SEQ)))]
		rows = ',\n'.join('    ' + json.dumps(row, ensure_ascii=False) for row in cams)
		text = ('{\n'
				'  "format": "%s",\n'
				'  "version": %d,\n'
				'  "dim": "%s",\n'
				'  "cameras": [\n%s\n  ],\n'
				'  "groups": %s,\n'
				'  "switch": %s,\n'
				'  "impact": %s,\n'
				'  "effects": %s\n'
				'}\n') % (PRESET_FORMAT, PRESET_VERSION, self.T, rows,
						  json.dumps(groups, ensure_ascii=False),
						  json.dumps(self._dumpPage(SWITCH_PAGE), ensure_ascii=False),
						  json.dumps(self._dumpPage(IMPACT_PAGE), ensure_ascii=False),
						  json.dumps(self._dumpPage(EFFECTS_PAGE), ensure_ascii=False))
		folder = os.path.dirname(path)
		if folder:
			os.makedirs(folder, exist_ok=True)
		with open(path, 'w', encoding='utf-8') as f:
			f.write(text)
		self._log('exported:', path)
		return 'JSON exported.\n\n%s' % path

	def _loadPar(self, p, v):
		"""パラメータ p に値 v を入れる。v = {"expr": 式} / {"bind": バインド先} なら式 / バインドにする。
		   値なら定数にする。入れられなければ False"""
		if self._isPulse(p):
			return False
		if isinstance(v, dict):
			try:
				if 'expr' in v:
					p.expr = str(v['expr'])
					p.mode = ParMode.EXPRESSION
					return True
				if 'bind' in v:
					p.bindExpr = str(v['bind'])
					p.mode = ParMode.BIND
					return True
			except Exception:
				pass
			return False
		try:
			if p.style in ('Menu', 'StrMenu'):
				if p.style == 'Menu' and str(v) not in list(p.menuNames):
					return False
				p.val = str(v)
			elif p.style == 'Toggle':
				p.val = bool(v)
			elif p.style == 'Int':
				p.val = int(v)
			elif p.style in ('Float', 'XYZ', 'RGBA', 'RGB', 'XY', 'WH', 'UV', 'UVW', 'XYZW'):
				p.val = float(v)
			else:
				p.val = '' if v is None else str(v)
			if p.mode != ParMode.CONSTANT:
				p.mode = ParMode.CONSTANT
			return True
		except Exception:
			return False

	def ReadPreset(self, path):
		"""ファイルを読み、version 5 の形 (cameras / groups / switch / impact) にして検証する。
		   戻り値: (data, 古い版から読み替えたなら元の version、そうでなければ None)"""
		with open(path, 'r', encoding='utf-8') as f:
			data = json.load(f)
		if not isinstance(data, dict):
			raise ValueError('preset must be a JSON object: %s' % path)
		ver = int(data.get('version', 0) or 0)
		if ver > PRESET_VERSION:
			raise ValueError('preset version %s is not supported (up to %d): %s' % (ver, PRESET_VERSION, path))
		old = None
		if ver < 3:
			data = presetFromV2(data)
			old = ver
		elif data.get('format') != PRESET_FORMAT:
			raise ValueError('"format" must be "%s": %s' % (PRESET_FORMAT, path))
		if ver < 5:
			data = presetFromV4(data, self.T)
			old = ver
		else:
			dim = data.get('dim')
			if dim != self.T:
				raise ValueError('this file is for %s (this module is %s): %s' % (dim, self.T.upper(), path))
		cams = data.get('cameras')
		if cams is not None and (not isinstance(cams, list) or any(not isinstance(b, dict) for b in cams)):
			raise ValueError('"cameras" must be an array of objects: %s' % path)
		g = data.get('groups')
		if g is not None and (not isinstance(g, list) or any(not isinstance(x, str) for x in g)):
			raise ValueError('"groups" must be an array of strings: %s' % path)
		if self.is3d and cams:
			fx = effectsFromCams(cams)
			eff = data.get('effects')
			if fx and eff is None:
				data['effects'] = fx
				old = ver if old is None else old
			elif isinstance(eff, dict) and 'Fxfov' not in eff and 'Fxfov' in fx:
				eff['Fxfov'] = fx['Fxfov']            # version 6: FOV はカメラごと -> 1 台目の FOV
				old = ver if old is None else old
		for key in ('switch', 'impact', 'effects'):
			v = data.get(key)
			if v is not None and not isinstance(v, dict):
				raise ValueError('"%s" must be an object: %s' % (key, path))
		return data, old

	def ImportJson(self, path=None, confirm=False):
		"""プリセットで今のパラメータを置き換える。confirm = True (Import JSON のボタン) なら、検証のあとに
		   置き換えてよいかダイアログで確かめる (Cancel なら何も変えずに None を返す)"""
		path = self._jsonPath(path)
		data, old = self.ReadPreset(path)     # 検証 (全部通ってから書き換える)
		if confirm and not self._confirmImport(path, data):
			self._log('import cancelled:', path)
			return None
		cams = data.get('cameras')
		groups = data.get('groups')
		# 1) ブロック数
		for seqName, blocks in ((CAM_SEQ, cams), (GRP_SEQ, groups)):
			if blocks is None:
				continue
			seq = getattr(self.ownerComp.seq, seqName, None)
			if seq is not None and int(seq.numBlocks) != len(blocks):
				seq.numBlocks = len(blocks)
		# 2) Group の名前 -> メニュー (カメラの値を入れる前に、メニューの項目を新しい名前にしておく)
		bad = 0
		if groups is not None:
			for i, name in enumerate(groups):
				p = self._groupLabelPar(i)
				if p is not None:
					bad += 0 if self._loadPar(p, name) else 1
			self.groupNames = self._readGroupNames()
		self._applyAllGroupMenus()
		# 3) カメラの値 (ファイルに無い項目は既定値にする。前の値が残らないように)
		for i, b in enumerate(cams or []):
			self._resetCamBlock(i)
			for key, v in fixCamBlock(self.T, b).items():
				p = self._par('%s%d%s' % (CAM_SEQ, i, key))
				if p is None:
					continue                      # 知らない名前 (廃止したパラメータ / 別の次元) は無視する
				bad += 0 if self._loadPar(p, v) else 1
		# 4) Switch / Impact / Effects
		for key in ('switch', 'impact', 'effects'):
			for pname, v in (data.get(key) or {}).items():
				if pname in PRESET_SKIP:
					continue
				p = self._par(pname)
				if p is not None:
					bad += 0 if self._loadPar(p, v) else 1
		# 5) 同期は次のフレーム
		self._applyEnable()
		if cams is not None:
			self._requestSync('cams')
		if groups is not None:
			self._requestSync('groups')
		note = '' if old is None else '\n\n(converted from a version %d file)' % old
		self._log('imported:', path, '(cameras %s / groups %s)%s' % (
			len(cams) if cams is not None else '-', len(groups) if groups is not None else '-',
			' (%d values could not be set)' % bad if bad else ''))
		return 'JSON imported.\n\n%s%s%s' % (
			path, note, '\n\nvalues not set: %d (see Textport)' % bad if bad else '')

	def _resetCamBlock(self, i):
		"""ブロック i のパラメータを既定値の定数にする (足したブロックに前の値が残らないように。Name / Group は除く)"""
		rx = re.compile(r'^%s%d(?!\d)(.+)$' % (CAM_SEQ, i))
		for p in self.ownerComp.customPars:
			m = rx.match(p.name)
			if not m or self._isPulse(p) or p.style == 'Header' or m.group(1) in ('name', 'group'):
				continue
			try:
				if p.mode != ParMode.CONSTANT:
					p.mode = ParMode.CONSTANT
				if p.val != p.default:
					p.val = p.default
			except Exception:
				pass

	def MergeJson(self, path=None):
		"""プリセットのカメラを今のカメラの後ろに足す (今のカメラ・Switch / Impact / Effects は変えない)。
		   グループは名前でまとめる: ファイルのグループのうち、今のグループに無い名前だけを後ろに足す。
		   カメラの Group がどちらのグループにも無い名前なら (none)。カメラ名の重複はそのまま (動作は番号で決まる)"""
		path = self._jsonPath(path)
		data, old = self.ReadPreset(path)     # 検証 (全部通ってから書き換える)
		cams = data.get('cameras') or []
		fileGroups = data.get('groups') or []
		if not cams and not fileGroups:
			raise ValueError('preset has no cameras or groups: %s' % path)
		bad = 0
		# 1) グループ (名前の和集合。今の並びのあとに、無い名前をファイルの順で足す)
		cur = self._readGroupNames()
		addGroups = [g for g in self._unique([str(x) for x in fileGroups]) if g.strip() and g not in cur]
		if addGroups:
			seq = getattr(self.ownerComp.seq, GRP_SEQ)
			base = int(seq.numBlocks)
			seq.numBlocks = base + len(addGroups)
			for k, name in enumerate(addGroups):
				p = self._groupLabelPar(base + k)
				if p is not None:
					bad += 0 if self._loadPar(p, name) else 1
		self.groupNames = self._readGroupNames()
		self._applyAllGroupMenus()
		# 2) カメラ (後ろに足す)
		n0 = self._camCount()
		if cams:
			getattr(self.ownerComp.seq, CAM_SEQ).numBlocks = n0 + len(cams)
		valid = set(self.groupNames)
		for k, b in enumerate(cams):
			i = n0 + k
			self._resetCamBlock(i)
			b = fixCamBlock(self.T, b)
			g = b.get('group', NONE)
			if not isinstance(g, dict) and str(g) not in valid:
				b['group'] = NONE
			for key, v in b.items():
				p = self._par('%s%d%s' % (CAM_SEQ, i, key))
				if p is None:
					continue                      # 知らない名前 (廃止したパラメータ / 別の次元) は無視する
				bad += 0 if self._loadPar(p, v) else 1
		# 3) 同期は次のフレーム
		self._applyEnable()
		self._requestSync('cams')
		self._requestSync('groups')
		note = '' if old is None else '\n\n(converted from a version %d file)' % old
		gtxt = ', '.join(addGroups) if addGroups else 'none'
		self._log('merged:', path, '(cameras +%d = %d / groups added: %s)%s' % (
			len(cams), n0 + len(cams), gtxt, ' (%d values could not be set)' % bad if bad else ''))
		return 'JSON merged.\n\n%s\n\ncameras added: %d (blocks %d-%d, total %d)\ngroups added: %s%s%s' % (
			path, len(cams), n0, n0 + len(cams) - 1, n0 + len(cams), gtxt, note,
			'\n\nvalues not set: %d (see Textport)' % bad if bad else '')

	# ------------------------------------------------------------------
	# レンダーの対象 (Render TOP の geometry / lights の式から呼ばれる)
	# ------------------------------------------------------------------
	def RenderOps(self, parName, default=''):
		"""パラメータ parName (Rendergeo / Renderlights) に書かれた OP を、絶対パス (空白区切り) にして返す。
		   書き方: 絶対パス / この COMP からの相対パス (../geo_out_3d) / この COMP と同じ階層の名前・パターン (*/geo_out_3d)。
		   空白区切りで複数可。何も見つからなければ default (この COMP の中の OP 名) を使う"""
		p = self._par(parName)
		raw = ''
		if p is not None:
			try:
				v = p.eval() if p.mode != ParMode.CONSTANT else p.val
			except Exception:
				v = p.val
			raw = v.path if hasattr(v, 'path') else str(v or '')
		base = self.ownerComp
		up = base.parent()
		out = []
		for tok in raw.split():
			found = base.ops(tok)
			if not found and up is not None and not tok.startswith('/'):
				found = up.ops(tok)
			if not found:
				self._warnOnce('renderop:%s:%s' % (parName, tok), '%s: %s not found (ignored)' % (parName, tok))
			for o in found:
				if o.path not in out:
					out.append(o.path)
		if not out and default:
			o = base.op(default)
			if o is not None:
				out.append(o.path)
		return ' '.join(out)

	# ------------------------------------------------------------------
	# 確認用 (3D)
	# ------------------------------------------------------------------
	def CheckRotation(self):
		"""出力カメラが outs の注視点の方を向いているか確認する (Textport に結果を出す)"""
		cam = self.ownerComp.op(self._outCamName())
		outs = self.ownerComp.op('outs')
		if cam is None or outs is None:
			self._log('%s or outs is missing' % self._outCamName())
			return
		try:
			m = cam.worldTransform
			p0 = m * tdu.Position(0, 0, 0)
			p1 = m * tdu.Position(0, 0, -1)
			p2 = m * tdu.Position(0, 1, 0)
			f = [float(p1.x - p0.x), float(p1.y - p0.y), float(p1.z - p0.z)]
			u = [float(p2.x - p0.x), float(p2.y - p0.y), float(p2.z - p0.z)]
			v = {k: float(outs[k][0]) for k in ('tx', 'ty', 'tz', 'tgtx', 'tgty', 'tgtz', 'roll')}
		except Exception as e:
			self._log('cannot run CheckRotation:', repr(e))
			return

		def norm(a):
			n = math.sqrt(sum(c * c for c in a)) or 1.0
			return [c / n for c in a]

		def dot(a, b):
			return sum(x * y for x, y in zip(a, b))

		f = norm(f)
		u = norm(u)
		ef = norm([v['tgtx'] - v['tx'], v['tgty'] - v['ty'], v['tgtz'] - v['tz']])
		self._log('rord = %s (ROT_ORDER = %s)' % (cam.par.rord.eval(), ROT_ORDER))
		print('  view dir: camera forward . target dir = %.4f (close to 1 = OK)' % dot(f, ef))
		if abs(v['roll']) < 0.01:
			eu = [0.0, 1.0, 0.0]
			d = dot(eu, ef)
			eu = norm([eu[k] - ef[k] * d for k in range(3)])
			print('  up (roll = 0): camera up . expected up = %.4f (close to 1 = OK)' % dot(u, eu))
		else:
			print('  up check skipped because roll is not 0 (roll = %.2f)' % v['roll'])
		if dot(f, ef) < 0.999:
			print('  direction is off: set ROT_ORDER in camrig_core.py to "yxz" and Re-Init Extensions')
